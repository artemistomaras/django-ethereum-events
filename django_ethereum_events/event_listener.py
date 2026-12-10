from __future__ import annotations

import itertools
import json
import logging
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Literal, cast

from django.conf import settings
from django.core.cache import cache
from django.utils.module_loading import import_string
from web3 import Web3
from web3.exceptions import TransactionNotFound

from .decoder import DecodedLog, Decoder
from .exceptions import UnknownBlock
from .models import CACHE_UPDATE_KEY, Daemon, FailedEventLog
from .utils import HexJsonEncoder, refresh_cache_update_value, to_0x_hex
from .web3_service import Web3Service

if TYPE_CHECKING:
    from eth_typing import ChecksumAddress, HexStr
    from web3.providers import BaseProvider
    from web3.types import FilterParams, LogReceipt

    from .chainevents import AbstractEventReceiver

    FinalityTag = Literal["finalized", "safe", "latest"]

logger = logging.getLogger(__name__)

VALID_LOGS_MODES: set[str] = {"get_logs", "blocks"}
VALID_FINALITY_TAGS: set[str] = {"finalized", "safe", "latest"}


class EventListener:
    """Event Listener class."""

    daemon: Daemon
    web3: Web3
    decoder: Decoder

    def __init__(self, rpc_provider: BaseProvider | None = None) -> None:
        self.daemon = Daemon.get_solo()
        self.web3 = Web3Service(rpc_provider=rpc_provider).web3
        self.decoder = Decoder(block_number=self.daemon.block_number + 1, web3=self.web3)

    def _get_head_block(self) -> int:
        finality_tag: str | None = getattr(settings, "ETHEREUM_LOGS_FINALITY_TAG", None)
        if finality_tag is not None:
            if finality_tag not in VALID_FINALITY_TAGS:
                raise ValueError(
                    f"Invalid ETHEREUM_LOGS_FINALITY_TAG: {finality_tag!r}. "
                    f"Expected one of {sorted(VALID_FINALITY_TAGS)} or None."
                )
            head: int = self.web3.eth.get_block(cast("FinalityTag", finality_tag))["number"]
        else:
            head = self.web3.eth.block_number

        stay_behind: int = getattr(settings, "ETHEREUM_LOGS_STAY_BEHIND_BLOCKS", 0)
        if stay_behind < 0:
            raise ValueError("ETHEREUM_LOGS_STAY_BEHIND_BLOCKS must be >= 0.")

        return max(0, head - stay_behind)

    def _get_block_range(self) -> tuple[int, int] | tuple[None, None]:
        current = self._get_head_block()
        step: int = getattr(settings, "ETHEREUM_LOGS_BATCH_SIZE", 1000)
        if step < 1:
            raise ValueError("ETHEREUM_LOGS_BATCH_SIZE must be >= 1.")

        if self.daemon.block_number < current:
            start = self.daemon.block_number + 1
            return start, min(current, start + step - 1)

        return None, None

    def get_pending_blocks(self) -> list[int]:
        """Retrieve the blocks that have not been processed.

        Returns:
            list[int]: the unprocessed block numbers in the current batch.
        """
        start, end = self._get_block_range()
        if start is None or end is None:
            return []
        return list(range(start, end + 1))

    def update_block_number(self, block_number: int) -> None:
        """Update the internal block_number counter."""
        self.daemon.block_number = block_number
        self.daemon.save()

    def get_block_logs(self, block_number: int) -> list[LogReceipt]:
        """Retrieve the relevant log entries from the given block.

        Args:
            block_number (int): the block number of the block to process.

        Returns:
            list: the list of relevant log entries.
        """
        block = self.web3.eth.get_block(block_number)
        relevant_logs: list[LogReceipt] = []
        if block and block.get("hash"):
            for tx in block["transactions"]:
                tx_hash = tx["hash"] if isinstance(tx, Mapping) else tx
                try:
                    receipt = self.web3.eth.get_transaction_receipt(tx_hash)
                except TransactionNotFound:
                    logger.warning(
                        "Transaction receipt not found for tx %s in block %s; skipping.",
                        to_0x_hex(tx_hash),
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

    def save_events(self, decoded_logs: Iterable[DecodedLog]) -> None:
        """Fire the appropriate event receivers for every given log.

        Args:
            decoded_logs (list): list of ((address, topic), decoded_log) tuples.
        """
        for (address, topic), decoded_log in decoded_logs:
            monitored_event = self.decoder.monitored_events[(address, topic)]
            event_receiver = monitored_event.event_receiver

            try:
                event_receiver_cls: type[AbstractEventReceiver] = import_string(event_receiver)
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

    def check_for_state_updates(self, block_number: int) -> None:
        """Refresh decoder state if a MonitoredEvent was added, updated, or deleted.

        Args:
            block_number (int): current working block
        """
        update_required = cache.get(CACHE_UPDATE_KEY, False)
        if update_required:
            self.decoder.refresh_state(block_number=block_number)
            refresh_cache_update_value(update_required=False)

    def execute(self) -> None:
        """Program loop, dispatches to the configured log retrieval mode."""
        mode: str = getattr(settings, "ETHEREUM_LOGS_MODE", "get_logs")
        if mode == "get_logs":
            self._execute_using_get_logs()
        elif mode == "blocks":
            self._execute_iterating_all_blocks()
        else:
            raise ValueError(
                f"Invalid ETHEREUM_LOGS_MODE: {mode!r}. Expected one of {sorted(VALID_LOGS_MODES)}."
            )

    def _fetch_logs_for_range(
        self,
        sub_start: int,
        sub_end: int,
        addresses: list[ChecksumAddress],
        topics: list[HexStr],
    ) -> list[LogReceipt]:
        """Fetch raw logs for a block range using a single batched `eth_getLogs` call."""
        filter_params: FilterParams = {
            "fromBlock": sub_start,
            "toBlock": sub_end,
            "address": addresses,
            "topics": [topics],
        }
        return self.web3.eth.get_logs(filter_params)

    def _process_sub_range_logs(self, logs: Iterable[LogReceipt], sub_end: int) -> None:
        """Filter, sort, decode, save, and checkpoint logs for a completed sub-range."""
        relevant_logs: list[LogReceipt] = []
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

    def _execute_using_get_logs(self) -> None:
        """Use stateless `eth_getLogs` calls with adaptive range halving."""
        start, end = self._get_block_range()
        if start is None or end is None:
            return

        self.check_for_state_updates(start)
        if not self.decoder.monitored_events:
            self.update_block_number(end)
            return

        addresses = sorted({address for address, _ in self.decoder.monitored_events})
        topics = sorted({topic for _, topic in self.decoder.monitored_events})

        pending_ranges: list[tuple[int, int]] = [(start, end)]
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

    def _execute_iterating_all_blocks(self) -> None:
        """Execute by iterating through all pending blocks and their transaction receipts."""
        pending_blocks = self.get_pending_blocks()
        for block in pending_blocks:
            self.check_for_state_updates(block)
            logs = self.get_block_logs(block)
            decoded_logs = self.decoder.decode_logs(logs)
            self.save_events(decoded_logs)
            self.update_block_number(block)
