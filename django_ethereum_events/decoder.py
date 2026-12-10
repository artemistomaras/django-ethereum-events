import logging

from web3 import Web3
from web3.datastructures import AttributeDict

from django_ethereum_events.models import MonitoredEvent
from django_ethereum_events.utils import to_0x_hex

logger = logging.getLogger(__name__)


class Decoder:
    """Event log decoder.

    Attributes:
        monitored_events (dict): mapping of (checksum_address, 0x_topic) -> MonitoredEvent
    """

    def __init__(self, block_number, web3=None):
        self.web3 = web3 if web3 is not None else Web3()
        self.monitored_events = {}
        self._event_decoders = {}
        self.refresh_state(block_number)

    def refresh_state(self, block_number):
        """Fetch monitored events from the database and update decoder state.

        Args:
            block_number (int): next block to process
        """
        self.monitored_events = {}
        self._event_decoders = {}

        for monitored_event in MonitoredEvent.objects.all():
            address = Web3.to_checksum_address(monitored_event.contract_address)
            topic = to_0x_hex(monitored_event.topic)
            key = (address, topic)
            self.monitored_events[key] = monitored_event

            contract = self.web3.eth.contract(abi=[monitored_event.event_abi_parsed])
            self._event_decoders[key] = contract.events[monitored_event.name]()

            if monitored_event.monitored_from is None:
                MonitoredEvent.objects.filter(pk=monitored_event.pk).update(
                    monitored_from=block_number
                )
                monitored_event.monitored_from = block_number

    def decode_log(self, log):
        """Decode a retrieved relevant log using the public web3 contract event API.

        Args:
            log (Mapping): the event log to decode

        Returns:
            tuple | None: ((address, log_topic), decoded_log) or None if unmonitored
        """
        topics = log.get("topics")
        if not topics:
            return None

        log_topic = to_0x_hex(topics[0])
        address = Web3.to_checksum_address(log["address"])
        key = (address, log_topic)
        event_decoder = self._event_decoders.get(key)
        if event_decoder is None:
            return None

        decoded_log = event_decoder.process_log(log)
        if not isinstance(decoded_log, AttributeDict):
            decoded_log = AttributeDict.recursive(decoded_log)
        return key, decoded_log

    def decode_logs(self, logs):
        """Decode the given logs.

        Args:
            logs (list): the targeted logs to decode

        Returns:
            list: the decoded logs
        """
        ret = []
        for log in logs:
            decoded = self.decode_log(log)
            if decoded is not None:
                ret.append(decoded)
        return ret
