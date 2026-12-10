import itertools
import json
import logging

from django.conf import settings
from django.core.cache import cache
from django.utils.module_loading import import_string
from web3 import Web3
from web3.exceptions import TransactionNotFound

from .decoder import Decoder
from .exceptions import UnknownBlock
from .models import CACHE_UPDATE_KEY, Daemon, FailedEventLog
from .utils import HexJsonEncoder, refresh_cache_update_value, to_0x_hex
from .web3_service import Web3Service

logger = logging.getLogger(__name__)

VALID_LOGS_MODES = {"get_logs", "blocks"}
VALID_FINALITY_TAGS = {"finalized", "safe", "latest"}


class EventListener:
    """Event Listener class."""

    def __init__(self, rpc_provider=None):
        self.daemon = Daemon.get_solo()
        self.web3 = Web3Service(rpc_provider=rpc_provider).web3
        self.decoder = Decoder(block_number=self.daemon.block_number + 1, web3=self.web3)

    def _get_head_block(self):
        finality_tag = getattr(settings, "ETHEREUM_LOGS_FINALITY_TAG", None)
        if finality_tag is not None:
            if finality_tag not in VALID_FINALITY_TAGS:
                raise ValueError(
                    f"Invalid ETHEREUM_LOGS_FINALITY_TAG: {finality_tag!r}. "
                    f"Expected one of {sorted(VALID_FINALITY_TAGS)} or None."
                )
            head = self.web3.eth.get_block(finality_tag)["number"]
        else:
            head = self.web3.eth.block_number

        stay_behind = getattr(settings, "ETHEREUM_LOGS_STAY_BEHIND_BLOCKS", 0)
        if stay_behind < 0:
            raise ValueError("ETHEREUM_LOGS_STAY_BEHIND_BLOCKS must be >= 0.")

        return max(0, head - stay_behind)

    def _get_block_range(self):
        current = self._get_head_block()
        step = getattr(settings, "ETHEREUM_LOGS_BATCH_SIZE", 1000)
        if step < 1:
            raise ValueError("ETHEREUM_LOGS_BATCH_SIZE must be >= 1.")

        if self.daemon.block_number < current:
            start = self.daemon.block_number + 1
            return start, min(current, start + step - 1)

        return None, None

    def get_pending_blocks(self):
        """Retrieve the blocks that have not been processed.

        Returns:
            list[int]: the unprocessed block numbers in the current batch.
        """
        start, end = self._get_block_range()
        if start is None:
            return []
        return list(range(start, end + 1))

    def update_block_number(self, block_number):
        """Update the internal block_number counter."""
        self.daemon.block_number = block_number
        self.daemon.save()

    def get_block_logs(self, block_number):
        """Retrieve the relevant log entries from the given block.

        Args:
            block_number (int): the block number of the block to process.

        Returns:
            list: the list of relevant log entries.
        """
        block = self.web3.eth.get_block(block_number)
        relevant_logs = []
        if block and block.get("hash"):
            for tx in block["transactions"]:
                try:
                    receipt = self.web3.eth.get_transaction_receipt(tx)
                except TransactionNotFound:
                    logger.warning(
                        "Transaction receipt not found for tx %s in block %s; skipping.",
                        to_0x_hex(tx),
                        block_number,
                    )
                    continue

                for log in receipt.get("logs", []):
                    if log.get("removed", False) or not log.get("topics"):
                        continue
                    address = Web3.to_checksum_address(log["address"])
                    topic = to_0x_hex(log["topics"][0])
                    if (address, topic) in self.decoder.monitored_events:
                        relevant_logs.append(log)
            return relevant_logs
        raise UnknownBlock

    def save_events(self, decoded_logs):
        """Fire the appropriate event receivers for every given log.

        Args:
            decoded_logs (list): list of ((address, topic), decoded_log) tuples.
        """
        for (address, topic), decoded_log in decoded_logs:
            monitored_event = self.decoder.monitored_events[(address, topic)]
            event_receiver = monitored_event.event_receiver

            try:
                event_receiver_cls = import_string(event_receiver)
                event_receiver_cls().save(decoded_event=decoded_log)
            except Exception:
                # Save the event information that caused the exception
                failed_event = FailedEventLog.objects.create(
                    event=decoded_log["event"],
                    transaction_hash=to_0x_hex(decoded_log["transactionHash"]),
                    transaction_index=decoded_log["transactionIndex"],
                    block_hash=to_0x_hex(decoded_log["blockHash"]),
                    block_number=decoded_log["blockNumber"],
                    log_index=decoded_log["logIndex"],
                    address=Web3.to_checksum_address(decoded_log["address"]),
                    args=json.dumps(decoded_log["args"], cls=HexJsonEncoder),
                    monitored_event=monitored_event,
                )

                logger.error(
                    "Exception while calling %s. FailedEventLog entry with id %s created.",
                    event_receiver,
                    failed_event.pk,
                    exc_info=True,
                )

    def check_for_state_updates(self, block_number):
        """Refresh decoder state if a MonitoredEvent was added, updated, or deleted.

        Args:
            block_number (int): current working block
        """
        update_required = cache.get(CACHE_UPDATE_KEY, False)
        if update_required:
            self.decoder.refresh_state(block_number=block_number)
            refresh_cache_update_value(update_required=False)

    def execute(self):
        """Program loop, dispatches to the configured log retrieval mode."""
        mode = getattr(settings, "ETHEREUM_LOGS_MODE", "get_logs")
        if mode == "get_logs":
            self._execute_using_get_logs()
        elif mode == "blocks":
            self._execute_iterating_all_blocks()
        else:
            raise ValueError(
                f"Invalid ETHEREUM_LOGS_MODE: {mode!r}. Expected one of {sorted(VALID_LOGS_MODES)}."
            )

    def _fetch_logs_for_range(self, sub_start, sub_end, addresses, topics):
        """Fetch raw logs for a block range using a single batched `eth_getLogs` call."""
        return self.web3.eth.get_logs(
            {
                "fromBlock": sub_start,
                "toBlock": sub_end,
                "address": addresses,
                "topics": [topics],
            }
        )

    def _process_sub_range_logs(self, logs, sub_end):
        """Filter, sort, decode, save, and checkpoint logs for a completed sub-range."""
        relevant_logs = []
        for log in logs:
            if log.get("removed", False) or not log.get("topics"):
                continue
            address = Web3.to_checksum_address(log["address"])
            topic = to_0x_hex(log["topics"][0])
            if (address, topic) in self.decoder.monitored_events:
                relevant_logs.append(log)

        relevant_logs.sort(key=lambda log: (log["blockNumber"], log["logIndex"]))

        for block_number, block_logs in itertools.groupby(
            relevant_logs, key=lambda log: log["blockNumber"]
        ):
            decoded_logs = self.decoder.decode_logs(list(block_logs))
            self.save_events(decoded_logs)
            self.update_block_number(block_number)

        if self.daemon.block_number < sub_end:
            self.update_block_number(sub_end)

    def _execute_using_get_logs(self):
        """Use stateless `eth_getLogs` calls with adaptive range halving."""
        start, end = self._get_block_range()
        if start is None:
            return

        self.check_for_state_updates(start)
        if not self.decoder.monitored_events:
            self.update_block_number(end)
            return

        addresses = sorted({address for address, _ in self.decoder.monitored_events})
        topics = sorted({topic for _, topic in self.decoder.monitored_events})

        pending_ranges = [(start, end)]
        while pending_ranges:
            sub_start, sub_end = pending_ranges.pop()
            try:
                logs = self._fetch_logs_for_range(sub_start, sub_end, addresses, topics)
            except Exception:
                if sub_start >= sub_end:
                    raise
                mid = (sub_start + sub_end) // 2
                logger.warning(
                    "eth_getLogs failed for block range [%s, %s]; "
                    "splitting into [%s, %s] and [%s, %s].",
                    sub_start,
                    sub_end,
                    sub_start,
                    mid,
                    mid + 1,
                    sub_end,
                    exc_info=True,
                )
                pending_ranges.append((mid + 1, sub_end))
                pending_ranges.append((sub_start, mid))
                continue

            self._process_sub_range_logs(logs, sub_end)

    def _execute_iterating_all_blocks(self):
        """Execute by iterating through all pending blocks and their transaction receipts."""
        pending_blocks = self.get_pending_blocks()
        for block in pending_blocks:
            self.check_for_state_updates(block)
            logs = self.get_block_logs(block)
            decoded_logs = self.decoder.decode_logs(logs)
            self.save_events(decoded_logs)
            self.update_block_number(block)
