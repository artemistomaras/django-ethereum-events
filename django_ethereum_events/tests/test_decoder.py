import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from eth_tester import EthereumTester, PyEVMBackend
from eth_utils import to_wei
from hexbytes import HexBytes
from web3 import EthereumTesterProvider, Web3
from web3.datastructures import AttributeDict

from django_ethereum_events.decoder import Decoder
from django_ethereum_events.models import CACHE_UPDATE_KEY, MonitoredEvent
from django_ethereum_events.tests.contracts.bank import BANK_ABI_RAW, BANK_BYTECODE
from django_ethereum_events.utils import event_topic_from_contract_abi, get_event_abi


class DecoderTestCase(TestCase):
    events_log_file = Path(__file__).resolve().parent / "deposit_event_log.json"

    def setUp(self):
        super().setUp()
        self.logs = deepcopy(self.base_logs)

    def tearDown(self):
        super().tearDown()
        cache.clear()
        self.eth_tester.revert_to_snapshot(self.clean_state_snapshot)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        cls.eth_tester = EthereumTester(backend=PyEVMBackend())
        cls.provider = EthereumTesterProvider(cls.eth_tester)
        cls.web3 = Web3(cls.provider)

        # Deploy the Bank test contract
        cls.bank_abi = json.loads(BANK_ABI_RAW)
        bank_bytecode = BANK_BYTECODE

        bank = cls.web3.eth.contract(abi=cls.bank_abi, bytecode=bank_bytecode)
        tx_hash = bank.constructor().transact()
        tx_receipt = cls.web3.eth.wait_for_transaction_receipt(tx_hash)
        cls.bank_address = tx_receipt.contractAddress
        cls.bank_contract = cls.web3.eth.contract(address=cls.bank_address, abi=cls.bank_abi)

        # Take a snapshot of this state so far
        cls.clean_state_snapshot = cls.eth_tester.take_snapshot()

        # Log contains a LogDeposit event with the following arguments
        # owner: 0x82A978B3f5962A5b0957d9ee9eEf472EE55B42F1
        # amount: 1 ether
        with cls.events_log_file.open() as log_file:
            test_logs = json.load(log_file)

        cls.base_logs = cls._process_logs(test_logs)

    @staticmethod
    def _process_logs(test_logs):
        logs = deepcopy(test_logs)
        for index, log in enumerate(test_logs):
            for z, topic in enumerate(log["topics"]):
                logs[index]["topics"][z] = HexBytes(topic)

            logs[index]["transactionHash"] = HexBytes(log["transactionHash"])
            logs[index]["blockHash"] = HexBytes(log["blockHash"])
            logs[index]["data"] = HexBytes(log["data"])
        return logs

    def _create_deposit_event(self, event_receiver=None):
        if not event_receiver:
            event_receiver = (
                "django_ethereum_events.tests.test_event_listener.BankDepositEventReceiver"
            )

        return MonitoredEvent.objects.register_event(
            event_name="LogDeposit",
            contract_address=self.bank_address,
            contract_abi=self.bank_abi,
            event_receiver=event_receiver,
        )

    def test_monitored_event_fetched_from_backend(self):
        """Test that the decoder is in sync with the backend."""
        self._create_deposit_event()
        decoder = Decoder(block_number=0)

        self.assertEqual(len(decoder.monitored_events), 1, "LogDeposit is being monitored")

    def test_monitored_event_removed_from_backend(self):
        """Test the functionality of the refresh_state method."""
        self._create_deposit_event()
        decoder = Decoder(block_number=0)

        self.assertEqual(len(decoder.monitored_events), 1, "LogDeposit is being monitored")

        MonitoredEvent.objects.all().delete()
        decoder.refresh_state(block_number=1)

        self.assertEqual(len(decoder.monitored_events), 0, "No events to monitor")

    def test_decode_logs_different_address(self):
        """Verify that logs from unmonitored addresses are ignored."""
        self._create_deposit_event()
        decoder = Decoder(block_number=0)

        self.logs[0]["address"] = "0xDD474B80D5EC7F0CF986eD7FBEe2a7b4Cdc73153"
        decoded_logs = decoder.decode_logs(self.logs)
        self.assertEqual(decoded_logs, [])

    def test_decode_logs(self):
        self._create_deposit_event()
        decoder = Decoder(block_number=0)

        self.logs[0]["address"] = self.bank_address
        decoded_logs = decoder.decode_logs(self.logs)

        self.assertEqual(len(decoded_logs), 1, "Log decoded")
        self.assertEqual(
            decoded_logs[0][1].args.amount,
            to_wei(1, "ether"),
            "Log `amount` parameter is correct",
        )
        self.assertEqual(
            decoded_logs[0][1].args.owner,
            "0x82A978B3f5962A5b0957d9ee9eEf472EE55B42F1",
            "Log `owner` parameter is correct",
        )

    def test_decode_log_skips_anonymous_events_without_topics(self):
        """Anonymous logs (empty, None, or missing topics) are safely skipped."""
        self._create_deposit_event()
        decoder = Decoder(block_number=0)

        for topics_variant in ([], None, "missing"):
            with self.subTest(topics=topics_variant):
                anon_log = deepcopy(self.logs[0])
                anon_log["address"] = self.bank_address
                if topics_variant == "missing":
                    anon_log.pop("topics")
                else:
                    anon_log["topics"] = topics_variant

                self.assertIsNone(decoder.decode_log(anon_log))
                self.assertEqual(decoder.decode_logs([anon_log]), [])

    def test_decode_log_normalizes_lowercase_address_and_uppercase_db_topic(self):
        """Mixed/lowercase addresses and uppercase DB topics match and decode cleanly."""
        deposit_abi = get_event_abi(self.bank_abi, "LogDeposit")
        deposit_topic = event_topic_from_contract_abi(self.bank_abi, "LogDeposit")

        # Store non-normalized casing directly in the DB
        MonitoredEvent.objects.create(
            name="LogDeposit",
            contract_address=self.bank_address.lower(),
            event_abi=json.dumps(deposit_abi),
            topic=f"0X{deposit_topic[2:].upper()}",
            event_receiver="django_ethereum_events.tests.test_event_listener.BankDepositEventReceiver",
        )

        decoder = Decoder(block_number=0)
        self.logs[0]["address"] = self.bank_address.lower()
        decoded = decoder.decode_log(self.logs[0])

        self.assertIsNotNone(decoded)
        (address, topic), decoded_log = decoded
        self.assertEqual(address, Web3.to_checksum_address(self.bank_address))
        self.assertEqual(topic, deposit_topic)
        self.assertEqual(decoded_log.args.amount, to_wei(1, "ether"))

    def test_cached_event_decoder_reused_without_recreating_contract(self):
        """web3.eth.contract is called during refresh_state, not on every decode_log."""
        self._create_deposit_event()
        web3 = Web3()

        with patch.object(web3.eth, "contract", wraps=web3.eth.contract) as mock_contract:
            decoder = Decoder(block_number=0, web3=web3)
            self.assertEqual(mock_contract.call_count, 1)

            self.logs[0]["address"] = self.bank_address
            first = decoder.decode_log(self.logs[0])
            second = decoder.decode_log(self.logs[0])
            batch = decoder.decode_logs([self.logs[0], self.logs[0]])

            self.assertIsNotNone(first)
            self.assertIsNotNone(second)
            self.assertEqual(len(batch), 2)
            # Contract factory was never re-invoked during decoding
            self.assertEqual(mock_contract.call_count, 1)

    def test_decode_log_wraps_plain_dict_into_attribute_dict(self):
        """If process_log returns a plain dict, Decoder wraps it into AttributeDict."""
        self._create_deposit_event()
        decoder = Decoder(block_number=0)
        self.logs[0]["address"] = self.bank_address

        key = next(iter(decoder._event_decoders))
        plain_payload = {
            "event": "LogDeposit",
            "args": {"owner": "0x82A978B3f5962A5b0957d9ee9eEf472EE55B42F1", "amount": 42},
        }
        with patch.object(decoder._event_decoders[key], "process_log", return_value=plain_payload):
            _, decoded_log = decoder.decode_log(self.logs[0])

        self.assertIsInstance(decoded_log, AttributeDict)
        self.assertIsInstance(decoded_log.args, AttributeDict)
        self.assertEqual(decoded_log.args.amount, 42)

    def test_monitored_from_backfill_does_not_set_cache_invalidation_flag(self):
        """Backfilling monitored_from uses QuerySet.update() and avoids firing post_save."""
        event = self._create_deposit_event()
        self.assertIsNone(event.monitored_from)
        cache.set(CACHE_UPDATE_KEY, False)

        Decoder(block_number=7)

        event.refresh_from_db()
        self.assertEqual(event.monitored_from, 7)
        self.assertFalse(cache.get(CACHE_UPDATE_KEY))
