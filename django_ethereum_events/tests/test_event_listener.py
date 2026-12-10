import json
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from eth_tester import EthereumTester, PyEVMBackend
from eth_utils import to_bytes, to_wei
from web3 import EthereumTesterProvider, Web3
from web3.exceptions import TransactionNotFound

from django_ethereum_events.chainevents import AbstractEventReceiver
from django_ethereum_events.event_listener import EventListener
from django_ethereum_events.exceptions import UnknownBlock
from django_ethereum_events.models import CACHE_UPDATE_KEY, Daemon, FailedEventLog, MonitoredEvent
from django_ethereum_events.tasks import event_listener
from django_ethereum_events.tests.contracts.bank import BANK_ABI_RAW, BANK_BYTECODE
from django_ethereum_events.tests.contracts.claim import CLAIM_ABI_RAW, CLAIM_BYTECODE
from django_ethereum_events.utils import to_0x_hex

# Keeps track of fired events
claim_events = []
bank_withdraw_events = []
bank_deposit_events = []


class ClaimEventReceiver(AbstractEventReceiver):
    def save(self, decoded_event):
        claim_events.append(decoded_event)


class BankWithdrawEventReceiver(AbstractEventReceiver):
    def save(self, decoded_event):
        bank_withdraw_events.append(decoded_event)


class BankDepositEventReceiver(AbstractEventReceiver):
    def save(self, decoded_event):
        bank_deposit_events.append(decoded_event)


class ErroneousBankDepositEventReceiver(AbstractEventReceiver):
    def save(self, decoded_event):
        raise ValueError


def patched_execute(*args, **kwargs):
    """Simulate an error raised by the web3 instance."""
    raise ValueError("Simulated RPC error")


class EventListenerTestCase(TestCase):
    def tearDown(self):
        super().tearDown()

        # Clear event receivers state and cache
        claim_events.clear()
        bank_deposit_events.clear()
        bank_withdraw_events.clear()
        cache.clear()

        # Reset to snapshot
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

        # Deploy the Claim test contract
        cls.claim_abi = json.loads(CLAIM_ABI_RAW)
        claim_bytecode = CLAIM_BYTECODE

        claim = cls.web3.eth.contract(abi=cls.claim_abi, bytecode=claim_bytecode)
        tx_hash = claim.constructor().transact()
        tx_receipt = cls.web3.eth.wait_for_transaction_receipt(tx_hash)
        cls.claim_address = tx_receipt.contractAddress
        cls.claim_contract = cls.web3.eth.contract(address=cls.claim_address, abi=cls.claim_abi)

        # Take a snapshot of this state so far
        cls.clean_state_snapshot = cls.eth_tester.take_snapshot()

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

    def _create_withdraw_event(self, event_receiver=None):
        if not event_receiver:
            event_receiver = (
                "django_ethereum_events.tests.test_event_listener.BankWithdrawEventReceiver"
            )

        return MonitoredEvent.objects.register_event(
            event_name="LogWithdraw",
            contract_address=self.bank_address,
            contract_abi=self.bank_abi,
            event_receiver=event_receiver,
        )

    def _create_claim_event(self, event_receiver=None):
        if not event_receiver:
            event_receiver = "django_ethereum_events.tests.test_event_listener.ClaimEventReceiver"

        return MonitoredEvent.objects.register_event(
            event_name="ClaimSet",
            contract_address=self.claim_address,
            contract_abi=self.claim_abi,
            event_receiver=event_receiver,
        )

    def test_pending_blocks_fetched(self):
        last_block_processed = 0
        blocks_to_mine = 5
        current = self.web3.eth.block_number
        listener = EventListener(rpc_provider=self.provider)

        self.assertEqual(
            listener.get_pending_blocks(),
            list(range(last_block_processed + 1, current + 1)),
        )
        listener.execute()
        last_block_processed = current

        # Mine some blocks
        self.eth_tester.mine_blocks(num_blocks=blocks_to_mine)
        current = self.web3.eth.block_number

        self.assertEqual(
            listener.get_pending_blocks(),
            list(range(last_block_processed + 1, current + 1)),
        )
        listener.execute()

        # All blocks processed, verify once more
        self.assertEqual(listener.get_pending_blocks(), [])

    def test_monitor_contract_single_event_once(self):
        """Test the monitoring of a single event fired only once."""
        deposit_value = to_wei(1, "ether")
        self._create_deposit_event()
        listener = EventListener(rpc_provider=self.provider)

        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )

        listener.execute()

        self.assertEqual(len(bank_deposit_events), 1, "Deposit event listener fired")
        self.assertEqual(
            bank_deposit_events[0].args.amount,
            deposit_value,
            "Argument fetched correctly",
        )

    def test_monitor_contract_single_event_twice_same_interval(self):
        """Test monitoring of a single event fired twice before execute was called."""
        deposit_value = to_wei(1, "ether")
        self._create_deposit_event()
        listener = EventListener(rpc_provider=self.provider)

        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )
        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": 2 * deposit_value}
        )

        listener.execute()

        self.assertEqual(len(bank_deposit_events), 2, "Deposit event listener fired twice")
        self.assertEqual(
            bank_deposit_events[1].args.amount,
            2 * deposit_value,
            "Argument fetched correctly the second time",
        )

    def test_monitor_contract_single_event_twice_different_interval(self):
        """Test monitoring of a single event fired across two execute intervals."""
        deposit_value = to_wei(1, "ether")
        self._create_deposit_event()
        listener = EventListener(rpc_provider=self.provider)

        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )
        listener.execute()

        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": 2 * deposit_value}
        )
        listener.execute()

        self.assertEqual(len(bank_deposit_events), 2, "Deposit second event fetched")
        self.assertEqual(
            bank_deposit_events[1].args.amount,
            2 * deposit_value,
            "Argument fetched correctly",
        )

    def test_monitor_contract_multiple_events(self):
        """Test the monitoring of multiple events in the same smart contract."""
        deposit_value = to_wei(1, "ether")
        withdraw_value = deposit_value
        self._create_deposit_event()
        self._create_withdraw_event()

        listener = EventListener(rpc_provider=self.provider)

        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )
        self.bank_contract.functions.withdraw(withdraw_value).transact(
            {"from": self.web3.eth.accounts[0]}
        )

        listener.execute()

        self.assertEqual(len(bank_deposit_events), 1, "Deposit event fired")
        self.assertEqual(len(bank_withdraw_events), 1, "Withdraw event fired")

    def test_monitor_multiple_contracts_multiple_events(self):
        """Test the monitoring of multiple events in multiple smart contracts."""
        deposit_value = to_wei(1, "ether")
        withdraw_value = deposit_value
        key = "hello"
        value = "world"
        self._create_deposit_event()
        self._create_withdraw_event()
        self._create_claim_event()

        listener = EventListener(rpc_provider=self.provider)

        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )
        self.bank_contract.functions.withdraw(withdraw_value).transact(
            {"from": self.web3.eth.accounts[0]}
        )
        self.claim_contract.functions.setClaim(
            to_bytes(text=key).ljust(32, b"\x00"),
            to_bytes(text=value).ljust(32, b"\x00"),
        ).transact({"from": self.web3.eth.accounts[0]})

        listener.execute()

        self.assertEqual(len(bank_deposit_events), 1, "Deposit event fired")
        self.assertEqual(len(bank_withdraw_events), 1, "Withdraw event fired")
        self.assertEqual(len(claim_events), 1, "Claim event fired")

    def test_monitor_event_monitored_from_value(self):
        """Test added events are tracked from the next block ready to be processed."""
        current = self.web3.eth.block_number
        deposit_value = to_wei(1, "ether")

        listener = EventListener(rpc_provider=self.provider)
        listener.execute()

        event = self._create_deposit_event()

        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )

        # Use a new EventListener instance to test monitored_from backfill directly
        listener = EventListener(rpc_provider=self.provider)
        listener.execute()
        event.refresh_from_db()

        self.assertEqual(len(bank_deposit_events), 1, "Deposit event listener fired")
        self.assertEqual(event.monitored_from, current + 1)

    def test_monitor_event_listener_state_update_event_added(self):
        """Test newly created event is picked up via cache invalidation signal."""
        current = self.web3.eth.block_number
        deposit_value = to_wei(1, "ether")

        listener = EventListener(rpc_provider=self.provider)
        listener.execute()

        event = self._create_deposit_event()

        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )

        listener.execute()
        event.refresh_from_db()

        self.assertEqual(len(bank_deposit_events), 1, "Deposit event listener fired")
        self.assertEqual(event.monitored_from, current + 1)

    def test_erroneous_event_receiver_impl(self):
        self._create_deposit_event(
            event_receiver=(
                "django_ethereum_events.tests.test_event_listener.ErroneousBankDepositEventReceiver"
            )
        )

        deposit_value = to_wei(1, "ether")

        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )

        listener = EventListener(rpc_provider=self.provider)
        listener.execute()

        failed_events = FailedEventLog.objects.all()
        self.assertEqual(
            listener.daemon.block_number,
            self.web3.eth.block_number,
            "Exception did not cause listener to stop",
        )
        self.assertEqual(failed_events.count(), 1, "Failed event log created")
        failed_event = failed_events.first()
        self.assertTrue(failed_event.transaction_hash.startswith("0x"))
        self.assertEqual(len(failed_event.transaction_hash), 66)
        self.assertTrue(failed_event.block_hash.startswith("0x"))
        self.assertEqual(len(failed_event.block_hash), 66)
        stored_args = json.loads(failed_event.args)
        self.assertEqual(
            stored_args["amount"],
            deposit_value,
            "Failed event log saved correct arguments",
        )

    def test_event_listener_task(self):
        """Test that the event listener task is working as intended."""
        deposit_value = to_wei(1, "ether")
        self._create_deposit_event()

        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )

        current = self.web3.eth.block_number
        event_listener(rpc_provider=self.provider)

        daemon = Daemon.get_solo()
        self.assertEqual(daemon.block_number, current, "Task ran successfully")
        self.assertEqual(daemon.last_error_block_number, 0, "No errors during task execution")
        self.assertEqual(len(bank_deposit_events), 1, "Deposit event listener fired")

    def test_event_listener_task_exception_raised(self):
        """Test daemon.last_error_block_number is updated on unhandled task error."""
        current = self.web3.eth.block_number
        event_listener(rpc_provider=self.provider)
        daemon = Daemon.get_solo()

        self.assertEqual(daemon.block_number, current, "Task ran successfully")
        self.assertEqual(daemon.last_error_block_number, 0, "No errors during task execution")

        deposit_value = to_wei(1, "ether")
        self._create_deposit_event()

        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )

        with patch.object(EventListener, "execute", patched_execute):
            event_listener(rpc_provider=self.provider)

        daemon.refresh_from_db()
        self.assertEqual(daemon.block_number, current, "Erroneous block was not processed")
        self.assertEqual(daemon.last_error_block_number, current + 1, "Error block was updated")

    def test_default_batch_size_is_1000(self):
        """Default ETHEREUM_LOGS_BATCH_SIZE caps a single batch to 1000 blocks."""
        listener = EventListener(rpc_provider=self.provider)
        with patch.object(listener, "_get_head_block", return_value=2500):
            self.assertEqual(listener._get_block_range(), (1, 1000))

    def test_batched_get_logs_excludes_cross_contract_topic_collisions(self):
        """Batched get_logs uses one RPC call and filters out unmonitored (address, topic) pairs."""
        # Deploy a second Bank contract with identical event topics.
        bank2_tx = (
            self.web3.eth.contract(abi=self.bank_abi, bytecode=BANK_BYTECODE)
            .constructor()
            .transact()
        )
        bank2_address = self.web3.eth.wait_for_transaction_receipt(bank2_tx).contractAddress
        bank2_contract = self.web3.eth.contract(address=bank2_address, abi=self.bank_abi)

        # Monitor LogDeposit on bank1 and LogWithdraw on bank2 (NOT LogDeposit on bank2).
        self._create_deposit_event()
        MonitoredEvent.objects.register_event(
            event_name="LogWithdraw",
            contract_address=bank2_address,
            contract_abi=self.bank_abi,
            event_receiver=(
                "django_ethereum_events.tests.test_event_listener.BankWithdrawEventReceiver"
            ),
        )

        deposit_value = to_wei(1, "ether")
        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )
        # Emit LogDeposit (unmonitored on bank2) and LogWithdraw (monitored on bank2).
        bank2_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": 2 * deposit_value}
        )
        bank2_contract.functions.withdraw(deposit_value).transact(
            {"from": self.web3.eth.accounts[0]}
        )

        listener = EventListener(rpc_provider=self.provider)
        original_get_logs = listener.web3.eth.get_logs
        calls = []

        def spy_get_logs(filter_params):
            calls.append(filter_params)
            return original_get_logs(filter_params)

        with patch.object(listener.web3.eth, "get_logs", side_effect=spy_get_logs):
            listener.execute()

        self.assertEqual(len(calls), 1, "Expected a single batched eth_getLogs call")
        self.assertEqual(len(bank_deposit_events), 1, "Cross-contract LogDeposit must be ignored")
        self.assertEqual(bank_deposit_events[0].args.amount, deposit_value)
        self.assertEqual(len(bank_withdraw_events), 1)
        self.assertEqual(bank_withdraw_events[0].args.amount, deposit_value)

    def test_get_logs_adaptive_range_halving_recovers_on_rpc_limit_error(self):
        """When eth_getLogs fails on a wide range, the listener halves and recovers."""
        self._create_deposit_event()
        listener = EventListener(rpc_provider=self.provider)
        listener.execute()

        deposit_value = to_wei(1, "ether")
        for multiplier in (1, 2, 3):
            self.bank_contract.functions.deposit().transact(
                {"from": self.web3.eth.accounts[0], "value": multiplier * deposit_value}
            )
            self.eth_tester.mine_blocks(num_blocks=1)

        original_get_logs = listener.web3.eth.get_logs
        seen_ranges = []

        def limited_get_logs(filter_params):
            sub_start = filter_params["fromBlock"]
            sub_end = filter_params["toBlock"]
            seen_ranges.append((sub_start, sub_end))
            if sub_end - sub_start + 1 > 2:
                raise ValueError("query returned more than 10000 results")
            return original_get_logs(filter_params)

        with (
            patch.object(listener.web3.eth, "get_logs", side_effect=limited_get_logs),
            self.assertLogs("django_ethereum_events.event_listener", level="WARNING") as cm,
        ):
            listener.execute()

        self.assertTrue(any("splitting into" in msg for msg in cm.output))
        self.assertGreater(len(seen_ranges), 1)
        self.assertEqual(
            [event.args.amount for event in bank_deposit_events],
            [deposit_value, 2 * deposit_value, 3 * deposit_value],
        )
        listener.daemon.refresh_from_db()
        self.assertEqual(listener.daemon.block_number, self.web3.eth.block_number)

    def test_get_logs_single_block_failure_reraises_and_preserves_prior_subrange_progress(self):
        """A single-block get_logs failure re-raises immediately while keeping earlier progress."""
        self._create_deposit_event()
        listener = EventListener(rpc_provider=self.provider)
        listener.execute()
        base_block = listener.daemon.block_number

        deposit_value = to_wei(1, "ether")
        # Deposit in base_block + 1
        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )
        # Mine 2 empty blocks, then deposit in base_block + 4
        self.eth_tester.mine_blocks(num_blocks=2)
        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": 2 * deposit_value}
        )
        failing_block = base_block + 4

        original_get_logs = listener.web3.eth.get_logs

        def failing_on_block_get_logs(filter_params):
            if filter_params["fromBlock"] <= failing_block <= filter_params["toBlock"]:
                raise RuntimeError("transient node error on block")
            return original_get_logs(filter_params)

        with (
            patch.object(listener.web3.eth, "get_logs", side_effect=failing_on_block_get_logs),
            self.assertRaisesRegex(RuntimeError, "transient node error on block"),
        ):
            listener.execute()

        # Blocks before failing_block were already checkpointed and delivered once.
        listener.daemon.refresh_from_db()
        self.assertEqual(listener.daemon.block_number, failing_block - 1)
        self.assertEqual([e.args.amount for e in bank_deposit_events], [deposit_value])

        # Once the node recovers, only the remaining block is processed (no duplicate delivery).
        listener.execute()
        listener.daemon.refresh_from_db()
        self.assertEqual(listener.daemon.block_number, self.web3.eth.block_number)
        self.assertEqual(
            [e.args.amount for e in bank_deposit_events],
            [deposit_value, 2 * deposit_value],
        )

    def test_get_logs_single_pending_block_failure_does_not_split(self):
        """When start == end, a get_logs error re-raises immediately after one attempt."""
        self._create_deposit_event()
        listener = EventListener(rpc_provider=self.provider)
        listener.execute()

        self.eth_tester.mine_blocks(num_blocks=1)
        with (
            patch.object(
                listener.web3.eth, "get_logs", side_effect=RuntimeError("rpc down")
            ) as mock_get_logs,
            self.assertRaisesRegex(RuntimeError, "rpc down"),
        ):
            listener.execute()

        self.assertEqual(mock_get_logs.call_count, 1)

    def test_get_logs_per_block_checkpointing_prevents_redelivery_on_mid_batch_crash(self):
        """A crash on block k+1 leaves block k checkpointed so it is not re-delivered."""
        self._create_deposit_event()
        listener = EventListener(rpc_provider=self.provider)
        listener.execute()

        deposit_value = to_wei(1, "ether")
        tx1 = self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )
        block1 = self.web3.eth.wait_for_transaction_receipt(tx1).blockNumber
        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": 2 * deposit_value}
        )

        original_save_events = listener.save_events
        call_count = 0

        def fail_on_second_block(decoded_logs):
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise RuntimeError("simulated DB failure")
            return original_save_events(decoded_logs)

        with (
            patch.object(listener, "save_events", side_effect=fail_on_second_block),
            self.assertRaisesRegex(RuntimeError, "simulated DB failure"),
        ):
            listener.execute()

        listener.daemon.refresh_from_db()
        self.assertEqual(listener.daemon.block_number, block1)
        self.assertEqual([e.args.amount for e in bank_deposit_events], [deposit_value])

        # Re-running resumes after block1 without duplicating the first event.
        listener.execute()
        listener.daemon.refresh_from_db()
        self.assertEqual(listener.daemon.block_number, self.web3.eth.block_number)
        self.assertEqual(
            [e.args.amount for e in bank_deposit_events],
            [deposit_value, 2 * deposit_value],
        )

    @override_settings(ETHEREUM_LOGS_MODE="blocks")
    def test_blocks_mode_skips_transaction_not_found_with_warning(self):
        """In blocks mode, TransactionNotFound logs a warning and continues to remaining txs."""
        self._create_deposit_event()
        listener = EventListener(rpc_provider=self.provider)
        listener.execute()

        deposit_value = to_wei(1, "ether")
        tx_hash = self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )
        receipt = self.web3.eth.wait_for_transaction_receipt(tx_hash)
        target_block = receipt.blockNumber
        missing_tx = b"\xab" * 32

        real_block = dict(self.web3.eth.get_block(target_block))
        real_block["transactions"] = [missing_tx, tx_hash]
        original_get_receipt = listener.web3.eth.get_transaction_receipt

        def fake_get_receipt(tx):
            if tx == missing_tx:
                raise TransactionNotFound(f"Transaction with hash: {tx.hex()} not found.")
            return original_get_receipt(tx)

        with (
            patch.object(listener.web3.eth, "get_block", return_value=real_block),
            patch.object(
                listener.web3.eth, "get_transaction_receipt", side_effect=fake_get_receipt
            ),
            self.assertLogs("django_ethereum_events.event_listener", level="WARNING") as cm,
        ):
            listener.execute()

        self.assertTrue(
            any("0x" + "ab" * 32 in msg and str(target_block) in msg for msg in cm.output)
        )
        self.assertEqual(len(bank_deposit_events), 1)
        self.assertEqual(bank_deposit_events[0].args.amount, deposit_value)
        listener.daemon.refresh_from_db()
        self.assertEqual(listener.daemon.block_number, target_block)

    def test_blocks_mode_end_to_end_multiple_contracts_and_events(self):
        """Test ETHEREUM_LOGS_MODE='blocks' fallback mode end-to-end."""
        deposit_value = to_wei(1, "ether")
        self._create_deposit_event()
        self._create_withdraw_event()
        self._create_claim_event()

        listener = EventListener(rpc_provider=self.provider)
        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )
        self.bank_contract.functions.withdraw(deposit_value).transact(
            {"from": self.web3.eth.accounts[0]}
        )
        self.claim_contract.functions.setClaim(
            to_bytes(text="hello").ljust(32, b"\x00"),
            to_bytes(text="world").ljust(32, b"\x00"),
        ).transact({"from": self.web3.eth.accounts[0]})

        with (
            override_settings(ETHEREUM_LOGS_MODE="blocks"),
            patch.object(listener.web3.eth, "get_logs") as mock_get_logs,
        ):
            listener.execute()

        mock_get_logs.assert_not_called()
        self.assertEqual(len(bank_deposit_events), 1)
        self.assertEqual(len(bank_withdraw_events), 1)
        self.assertEqual(len(claim_events), 1)
        self.assertEqual(listener.daemon.block_number, self.web3.eth.block_number)

    def test_invalid_logs_mode_raises_value_error(self):
        listener = EventListener(rpc_provider=self.provider)
        with (
            override_settings(ETHEREUM_LOGS_MODE="invalid_mode"),
            self.assertRaises(ValueError),
        ):
            listener.execute()

    def test_batch_size_pagination_exact_boundaries_get_logs_and_blocks(self):
        """Batch size N scans [start, start + N - 1] = N blocks, never N + 1."""
        for mode in ("get_logs", "blocks"):
            with self.subTest(mode=mode):
                self.eth_tester.revert_to_snapshot(self.clean_state_snapshot)
                Daemon.objects.all().delete()
                MonitoredEvent.objects.all().delete()
                bank_deposit_events.clear()
                cache.clear()

                deposit_value = to_wei(1, "ether")
                self._create_deposit_event()
                listener = EventListener(rpc_provider=self.provider)
                # Catch up past deployment blocks
                listener.execute()
                base_block = listener.daemon.block_number

                # Emit 7 deposits across 7 consecutive blocks
                for i in range(1, 8):
                    self.bank_contract.functions.deposit().transact(
                        {"from": self.web3.eth.accounts[0], "value": i * deposit_value}
                    )

                with override_settings(ETHEREUM_LOGS_MODE=mode, ETHEREUM_LOGS_BATCH_SIZE=3):
                    # Batch 1: [base+1, base+3] -> exactly 3 blocks
                    self.assertEqual(
                        listener.get_pending_blocks(),
                        [base_block + 1, base_block + 2, base_block + 3],
                    )
                    with patch.object(
                        listener.web3.eth, "get_logs", wraps=listener.web3.eth.get_logs
                    ) as spy_get_logs:
                        listener.execute()
                        if mode == "get_logs":
                            spy_get_logs.assert_called_once()
                            filter_params = spy_get_logs.call_args.args[0]
                            self.assertEqual(filter_params["fromBlock"], base_block + 1)
                            self.assertEqual(filter_params["toBlock"], base_block + 3)

                    self.assertEqual(listener.daemon.block_number, base_block + 3)
                    self.assertEqual(len(bank_deposit_events), 3)

                    # Batch 2: [base+4, base+6] -> exactly 3 blocks
                    self.assertEqual(
                        listener.get_pending_blocks(),
                        [base_block + 4, base_block + 5, base_block + 6],
                    )
                    listener.execute()
                    self.assertEqual(listener.daemon.block_number, base_block + 6)
                    self.assertEqual(len(bank_deposit_events), 6)

                    # Batch 3: [base+7] -> remaining 1 block
                    self.assertEqual(listener.get_pending_blocks(), [base_block + 7])
                    listener.execute()
                    self.assertEqual(listener.daemon.block_number, base_block + 7)
                    self.assertEqual(len(bank_deposit_events), 7)

                    # No duplicates or missing events
                    amounts = [e.args.amount for e in bank_deposit_events]
                    self.assertEqual(amounts, [i * deposit_value for i in range(1, 8)])

                    # Caught up: no-op execute
                    self.assertEqual(listener.get_pending_blocks(), [])
                    listener.execute()
                    self.assertEqual(len(bank_deposit_events), 7)

    def test_invalid_batch_size_raises_value_error(self):
        listener = EventListener(rpc_provider=self.provider)
        for bad_size in (0, -5):
            with (
                self.subTest(batch_size=bad_size),
                override_settings(ETHEREUM_LOGS_BATCH_SIZE=bad_size),
                self.assertRaises(ValueError),
            ):
                listener.get_pending_blocks()

    def test_stay_behind_blocks_head_lag(self):
        """Listener stays behind tip by configured blocks and advances once mined."""
        deposit_value = to_wei(1, "ether")
        self._create_deposit_event()
        listener = EventListener(rpc_provider=self.provider)
        listener.execute()

        # Emit deposit in block B
        self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )
        deposit_block = self.web3.eth.block_number

        with override_settings(ETHEREUM_LOGS_STAY_BEHIND_BLOCKS=2):
            # Tip is B, target head is B - 2 -> deposit in block B not processed yet
            listener.execute()
            self.assertEqual(len(bank_deposit_events), 0)
            self.assertEqual(listener.daemon.block_number, deposit_block - 1)

            # Mine 1 block (tip is B + 1, target head is B - 1) -> still not processed
            self.eth_tester.mine_blocks(num_blocks=1)
            listener.execute()
            self.assertEqual(len(bank_deposit_events), 0)
            self.assertEqual(listener.daemon.block_number, deposit_block - 1)

            # Mine 1 more block (tip is B + 2, target head is B) -> now processed
            self.eth_tester.mine_blocks(num_blocks=1)
            listener.execute()
            self.assertEqual(len(bank_deposit_events), 1)
            self.assertEqual(listener.daemon.block_number, deposit_block)

    def test_stay_behind_blocks_clamps_to_zero_and_rejects_negative(self):
        listener = EventListener(rpc_provider=self.provider)

        with override_settings(ETHEREUM_LOGS_STAY_BEHIND_BLOCKS=9999):
            self.assertEqual(listener.get_pending_blocks(), [])

        with (
            override_settings(ETHEREUM_LOGS_STAY_BEHIND_BLOCKS=-1),
            self.assertRaises(ValueError),
        ):
            listener.get_pending_blocks()

    def test_finality_tag_supported_and_invalid_values(self):
        """ETHEREUM_LOGS_FINALITY_TAG queries web3.eth.get_block(tag) and rejects bad tags."""
        listener = EventListener(rpc_provider=self.provider)

        for tag in ("finalized", "safe", "latest"):
            with (
                self.subTest(tag=tag),
                override_settings(ETHEREUM_LOGS_FINALITY_TAG=tag),
                patch.object(
                    listener.web3.eth, "get_block", return_value={"number": 5}
                ) as mock_get_block,
            ):
                self.assertEqual(listener.get_pending_blocks(), [1, 2, 3, 4, 5])
                mock_get_block.assert_called_once_with(tag)

        # Combined with stay_behind_blocks
        with (
            override_settings(
                ETHEREUM_LOGS_FINALITY_TAG="finalized", ETHEREUM_LOGS_STAY_BEHIND_BLOCKS=2
            ),
            patch.object(listener.web3.eth, "get_block", return_value={"number": 5}),
        ):
            self.assertEqual(listener.get_pending_blocks(), [1, 2, 3])

        for bad_tag in ("pending", "earliest", "bogus"):
            with (
                self.subTest(bad_tag=bad_tag),
                override_settings(ETHEREUM_LOGS_FINALITY_TAG=bad_tag),
                self.assertRaises(ValueError),
            ):
                listener.get_pending_blocks()

    def test_logs_with_removed_flag_ignored_in_get_logs_and_blocks_modes(self):
        """Defensive filtering ignores input logs marked removed=True (not chain reorg handling)."""
        deposit_value = to_wei(1, "ether")
        self._create_deposit_event()
        listener = EventListener(rpc_provider=self.provider)
        listener.execute()

        tx_hash = self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )
        receipt = self.web3.eth.wait_for_transaction_receipt(tx_hash)
        real_log = receipt["logs"][0]
        removed_log = dict(real_log)
        removed_log["removed"] = True

        # get_logs mode: a removed=True log alone delivers 0 events
        with (
            override_settings(ETHEREUM_LOGS_MODE="get_logs"),
            patch.object(listener.web3.eth, "get_logs", return_value=[removed_log]),
        ):
            listener.execute()
        self.assertEqual(len(bank_deposit_events), 0)
        self.assertEqual(listener.daemon.block_number, receipt["blockNumber"])

        # get_logs mode: removed=True entry alongside a non-removed log delivers only the real log
        listener.update_block_number(receipt["blockNumber"] - 1)
        with (
            override_settings(ETHEREUM_LOGS_MODE="get_logs"),
            patch.object(listener.web3.eth, "get_logs", return_value=[removed_log, real_log]),
        ):
            listener.execute()
        self.assertEqual(len(bank_deposit_events), 1)

        # blocks mode: a removed=True log alone delivers 0 events
        bank_deposit_events.clear()
        listener.update_block_number(receipt["blockNumber"] - 1)
        fake_receipt = dict(receipt)
        fake_receipt["logs"] = [removed_log]
        with (
            override_settings(ETHEREUM_LOGS_MODE="blocks"),
            patch.object(listener.web3.eth, "get_transaction_receipt", return_value=fake_receipt),
        ):
            listener.execute()
        self.assertEqual(len(bank_deposit_events), 0)
        self.assertEqual(listener.daemon.block_number, receipt["blockNumber"])

        # blocks mode: removed=True entry alongside a non-removed log delivers only the real log
        listener.update_block_number(receipt["blockNumber"] - 1)
        fake_receipt["logs"] = [removed_log, real_log]
        with (
            override_settings(ETHEREUM_LOGS_MODE="blocks"),
            patch.object(listener.web3.eth, "get_transaction_receipt", return_value=fake_receipt),
        ):
            listener.execute()
        self.assertEqual(len(bank_deposit_events), 1)

    def test_anonymous_events_without_topics_skipped_in_both_modes(self):
        """Anonymous logs (topics=[]) are skipped without IndexError in get_logs and blocks."""
        deposit_value = to_wei(1, "ether")
        self._create_deposit_event()
        listener = EventListener(rpc_provider=self.provider)
        listener.execute()

        tx_hash = self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )
        receipt = self.web3.eth.wait_for_transaction_receipt(tx_hash)
        real_log = receipt["logs"][0]
        anon_log = dict(real_log)
        anon_log["topics"] = []

        # get_logs mode
        with (
            override_settings(ETHEREUM_LOGS_MODE="get_logs"),
            patch.object(listener.web3.eth, "get_logs", return_value=[anon_log, real_log]),
        ):
            listener.execute()
        self.assertEqual(len(bank_deposit_events), 1)

        # blocks mode
        bank_deposit_events.clear()
        listener.update_block_number(receipt["blockNumber"] - 1)
        fake_receipt = dict(receipt)
        fake_receipt["logs"] = [anon_log, real_log]
        with (
            override_settings(ETHEREUM_LOGS_MODE="blocks"),
            patch.object(listener.web3.eth, "get_transaction_receipt", return_value=fake_receipt),
        ):
            listener.execute()
        self.assertEqual(len(bank_deposit_events), 1)

    def test_empty_monitored_events_still_advances_block_number_in_both_modes(self):
        for mode in ("get_logs", "blocks"):
            with self.subTest(mode=mode):
                self.eth_tester.revert_to_snapshot(self.clean_state_snapshot)
                Daemon.objects.all().delete()
                MonitoredEvent.objects.all().delete()
                cache.clear()

                self.eth_tester.mine_blocks(num_blocks=3)
                head = self.web3.eth.block_number

                listener = EventListener(rpc_provider=self.provider)
                with override_settings(ETHEREUM_LOGS_MODE=mode):
                    listener.execute()

                self.assertEqual(listener.daemon.block_number, head)

    def test_cache_invalidation_post_save_post_delete_and_no_backfill_loop_both_modes(self):
        """post_save & post_delete signals refresh decoder in both modes without backfill loops."""
        deposit_value = to_wei(1, "ether")

        for mode in ("get_logs", "blocks"):
            with self.subTest(mode=mode):
                self.eth_tester.revert_to_snapshot(self.clean_state_snapshot)
                Daemon.objects.all().delete()
                MonitoredEvent.objects.all().delete()
                bank_deposit_events.clear()
                bank_withdraw_events.clear()
                cache.clear()

                listener = EventListener(rpc_provider=self.provider)
                with override_settings(ETHEREUM_LOGS_MODE=mode):
                    listener.execute()
                    base_block = listener.daemon.block_number

                    # 1. post_save (create) triggers cache invalidation
                    event = self._create_deposit_event()
                    self.assertTrue(cache.get(CACHE_UPDATE_KEY))

                    self.bank_contract.functions.deposit().transact(
                        {"from": self.web3.eth.accounts[0], "value": deposit_value}
                    )
                    with patch.object(
                        listener.decoder,
                        "refresh_state",
                        wraps=listener.decoder.refresh_state,
                    ) as spy_refresh:
                        listener.execute()
                        self.assertEqual(spy_refresh.call_count, 1)

                    event.refresh_from_db()
                    self.assertEqual(event.monitored_from, base_block + 1)
                    self.assertEqual(len(bank_deposit_events), 1)
                    # monitored_from backfill must NOT re-set CACHE_UPDATE_KEY
                    self.assertFalse(cache.get(CACHE_UPDATE_KEY))

                    # 2. Subsequent execute with new blocks must NOT trigger refresh_state again
                    self.bank_contract.functions.deposit().transact(
                        {"from": self.web3.eth.accounts[0], "value": deposit_value}
                    )
                    with patch.object(
                        listener.decoder,
                        "refresh_state",
                        wraps=listener.decoder.refresh_state,
                    ) as spy_refresh:
                        listener.execute()
                        spy_refresh.assert_not_called()
                    self.assertEqual(len(bank_deposit_events), 2)

                    # 3. post_save (update) switches receiver
                    event.event_receiver = (
                        "django_ethereum_events.tests.test_event_listener.BankWithdrawEventReceiver"
                    )
                    event.save()
                    self.assertTrue(cache.get(CACHE_UPDATE_KEY))

                    self.bank_contract.functions.deposit().transact(
                        {"from": self.web3.eth.accounts[0], "value": deposit_value}
                    )
                    listener.execute()
                    self.assertEqual(len(bank_deposit_events), 2)
                    self.assertEqual(len(bank_withdraw_events), 1)

                    # 4. post_delete removes event from decoder
                    event.delete()
                    self.assertTrue(cache.get(CACHE_UPDATE_KEY))

                    self.bank_contract.functions.deposit().transact(
                        {"from": self.web3.eth.accounts[0], "value": deposit_value}
                    )
                    listener.execute()
                    self.assertEqual(len(bank_deposit_events), 2)
                    self.assertEqual(len(bank_withdraw_events), 1)
                    self.assertFalse(cache.get(CACHE_UPDATE_KEY))

    def test_get_block_logs_raises_unknown_block_for_missing_or_hashless_block(self):
        """get_block_logs raises UnknownBlock when get_block returns None or a hashless block."""
        listener = EventListener(rpc_provider=self.provider)

        with (
            patch.object(listener.web3.eth, "get_block", return_value=None),
            self.assertRaises(UnknownBlock),
        ):
            listener.get_block_logs(999)

        with (
            patch.object(listener.web3.eth, "get_block", return_value={"transactions": []}),
            self.assertRaises(UnknownBlock),
        ):
            listener.get_block_logs(999)

    def test_failed_event_log_serializes_bytes_and_hexbytes_args(self):
        """FailedEventLog stores 66-char 0x hashes and JSON-encoded bytes/HexBytes args."""
        self._create_claim_event(
            event_receiver=(
                "django_ethereum_events.tests.test_event_listener.ErroneousBankDepositEventReceiver"
            )
        )
        key_bytes = to_bytes(text="hello").ljust(32, b"\x00")
        value_bytes = to_bytes(text="world").ljust(32, b"\x00")

        self.claim_contract.functions.setClaim(key_bytes, value_bytes).transact(
            {"from": self.web3.eth.accounts[0]}
        )

        listener = EventListener(rpc_provider=self.provider)
        listener.execute()

        self.assertEqual(FailedEventLog.objects.count(), 1)
        failed = FailedEventLog.objects.first()
        self.assertEqual(failed.event, "ClaimSet")
        self.assertTrue(failed.transaction_hash.startswith("0x"))
        self.assertEqual(len(failed.transaction_hash), 66)
        self.assertTrue(failed.block_hash.startswith("0x"))
        self.assertEqual(len(failed.block_hash), 66)
        self.assertEqual(failed.address, Web3.to_checksum_address(self.claim_address))

        stored_args = json.loads(failed.args)
        self.assertEqual(stored_args["key"], to_0x_hex(key_bytes))
        self.assertEqual(stored_args["value"], to_0x_hex(value_bytes))
        self.assertEqual(
            Web3.to_checksum_address(stored_args["owner"]),
            Web3.to_checksum_address(self.web3.eth.accounts[0]),
        )

    def test_get_logs_mode_sorts_logs_by_block_number_and_log_index(self):
        """Batched logs sort by (blockNumber, logIndex), group per block, and checkpoint once."""
        self._create_deposit_event()
        self._create_withdraw_event()
        listener = EventListener(rpc_provider=self.provider)
        listener.execute()

        deposit_value = to_wei(2, "ether")
        tx1 = self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": deposit_value}
        )
        tx2 = self.bank_contract.functions.withdraw(to_wei(1, "ether")).transact(
            {"from": self.web3.eth.accounts[0]}
        )
        tx3 = self.bank_contract.functions.deposit().transact(
            {"from": self.web3.eth.accounts[0], "value": to_wei(3, "ether")}
        )
        r1 = self.web3.eth.wait_for_transaction_receipt(tx1)
        r2 = self.web3.eth.wait_for_transaction_receipt(tx2)
        r3 = self.web3.eth.wait_for_transaction_receipt(tx3)

        block_first = r1["blockNumber"]
        block_last = r3["blockNumber"]

        log_b1_idx0 = dict(r1["logs"][0])
        log_b1_idx0["blockNumber"] = block_first
        log_b1_idx0["logIndex"] = 0

        log_b1_idx2 = dict(r2["logs"][0])
        log_b1_idx2["blockNumber"] = block_first
        log_b1_idx2["logIndex"] = 2

        log_b3_idx0 = dict(r3["logs"][0])
        log_b3_idx0["blockNumber"] = block_last
        log_b3_idx0["logIndex"] = 0

        saved_batches = []
        checkpoints = []
        original_save_events = listener.save_events
        original_update_block_number = listener.update_block_number

        def record_save(decoded_logs):
            saved_batches.append(
                [(log["blockNumber"], log["logIndex"], log["event"]) for _, log in decoded_logs]
            )
            return original_save_events(decoded_logs)

        def record_checkpoint(block_number):
            checkpoints.append(block_number)
            return original_update_block_number(block_number)

        # Return later block first AND same-block logs with reversed logIndex (2 before 0)
        with (
            patch.object(
                listener.web3.eth,
                "get_logs",
                return_value=[log_b3_idx0, log_b1_idx2, log_b1_idx0],
            ) as mock_get_logs,
            patch.object(listener, "save_events", side_effect=record_save),
            patch.object(listener, "update_block_number", side_effect=record_checkpoint),
        ):
            listener.execute()

        mock_get_logs.assert_called_once()
        self.assertEqual(
            saved_batches,
            [
                [
                    (block_first, 0, "LogDeposit"),
                    (block_first, 2, "LogWithdraw"),
                ],
                [
                    (block_last, 0, "LogDeposit"),
                ],
            ],
        )
        self.assertEqual(checkpoints, [block_first, block_last])
        self.assertEqual(
            [e.args.amount for e in bank_deposit_events],
            [deposit_value, to_wei(3, "ether")],
        )
        self.assertEqual([e.args.amount for e in bank_withdraw_events], [to_wei(1, "ether")])
        listener.daemon.refresh_from_db()
        self.assertEqual(listener.daemon.block_number, block_last)
