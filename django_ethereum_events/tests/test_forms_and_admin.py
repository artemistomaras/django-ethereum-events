import json

from django.conf import settings
from django.contrib.admin.sites import AdminSite
from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings
from web3 import Web3

from django_ethereum_events.chainevents import AbstractEventReceiver
from django_ethereum_events.forms import MonitoredEventEditForm, MonitoredEventForm
from django_ethereum_events.models import Daemon, FailedEventLog, MonitoredEvent
from django_ethereum_events.tests.contracts.bank import BANK_ABI_RAW
from django_ethereum_events.utils import event_topic_from_contract_abi, get_event_abi

VALID_RECEIVER = "django_ethereum_events.tests.test_event_listener.BankDepositEventReceiver"
ALT_RECEIVER = "django_ethereum_events.tests.test_event_listener.BankWithdrawEventReceiver"
CONTRACT_ADDRESS = "0xc305c901078781C232A2a521C2aF7980f8385ee9"
ALT_CONTRACT_ADDRESS = "0xDD474B80D5EC7F0CF986eD7FBEe2a7b4Cdc73153"


class IncompleteEventReceiver(AbstractEventReceiver):
    """Subclass that does not implement abstract `save` method."""


class NotAReceiver:
    def save(self, decoded_event):
        pass


class MonitoredEventFormTestCase(TestCase):
    def setUp(self):
        super().setUp()
        self.bank_abi = json.loads(BANK_ABI_RAW)
        self.deposit_abi = get_event_abi(self.bank_abi, "LogDeposit")
        self.deposit_topic = event_topic_from_contract_abi(self.bank_abi, "LogDeposit")

    def tearDown(self):
        super().tearDown()
        cache.clear()

    def _valid_form_data(self, **overrides):
        data = {
            "name": "LogDeposit",
            "contract_address": CONTRACT_ADDRESS,
            "contract_abi": self.bank_abi,
            "event_receiver": VALID_RECEIVER,
        }
        data.update(overrides)
        return data

    def test_valid_creation_with_list_abi(self):
        form = MonitoredEventForm(self._valid_form_data())
        self.assertTrue(form.is_valid(), form.errors)

        event = form.save()
        self.assertIsNotNone(event.pk)
        self.assertEqual(event.name, "LogDeposit")
        self.assertEqual(event.contract_address, Web3.to_checksum_address(CONTRACT_ADDRESS))
        self.assertEqual(event.topic, self.deposit_topic)
        self.assertEqual(json.loads(event.event_abi), self.deposit_abi)

    def test_valid_creation_with_json_string_abi_and_lowercase_address(self):
        form = MonitoredEventForm(
            self._valid_form_data(
                contract_abi=BANK_ABI_RAW,
                contract_address=CONTRACT_ADDRESS.lower(),
            )
        )
        self.assertTrue(form.is_valid(), form.errors)

        event = form.save()
        self.assertEqual(event.contract_address, Web3.to_checksum_address(CONTRACT_ADDRESS))
        self.assertEqual(event.topic, self.deposit_topic)

    def test_save_commit_false_does_not_persist_to_db(self):
        form = MonitoredEventForm(self._valid_form_data())
        self.assertTrue(form.is_valid(), form.errors)

        event = form.save(commit=False)
        self.assertIsNone(event.pk)
        self.assertEqual(event.topic, self.deposit_topic)
        self.assertEqual(json.loads(event.event_abi), self.deposit_abi)
        self.assertEqual(MonitoredEvent.objects.count(), 0)

    def test_invalid_hex_address(self):
        form = MonitoredEventForm(self._valid_form_data(contract_address="0x" + "g" * 40))
        self.assertFalse(form.is_valid())
        self.assertIn("contract_address", form.errors)

    def test_invalid_abi_type_not_str_or_list(self):
        form = MonitoredEventForm(self._valid_form_data(contract_abi=12345))
        self.assertFalse(form.is_valid())
        self.assertIn("contract_abi", form.errors)

    def test_invalid_json_abi(self):
        form = MonitoredEventForm(self._valid_form_data(contract_abi="{not-valid-json"))
        self.assertFalse(form.is_valid())
        self.assertIn("contract_abi", form.errors)

    def test_non_list_json_abi_and_non_dict_entries(self):
        for bad_abi in ("{}", "123", '"hello"', "[1, 2, 3]"):
            with self.subTest(bad_abi=bad_abi):
                form = MonitoredEventForm(self._valid_form_data(contract_abi=bad_abi))
                self.assertFalse(form.is_valid())
                self.assertIn("contract_abi", form.errors)

    def test_event_name_not_in_abi(self):
        form = MonitoredEventForm(self._valid_form_data(name="MissingEvent"))
        self.assertFalse(form.is_valid())
        self.assertIn("__all__", form.errors)

    def test_malformed_event_abi_definition(self):
        bad_event_abi = [{"type": "event", "name": "LogDeposit", "inputs": [{"name": "owner"}]}]
        form = MonitoredEventForm(self._valid_form_data(contract_abi=bad_event_abi))
        self.assertFalse(form.is_valid())
        self.assertIn("__all__", form.errors)

    def test_unimportable_event_receiver(self):
        form = MonitoredEventForm(
            self._valid_form_data(event_receiver="nonexistent.module.DoesNotExist")
        )
        self.assertFalse(form.is_valid())
        self.assertIn("event_receiver", form.errors)

    def test_non_class_event_receiver(self):
        form = MonitoredEventForm(
            self._valid_form_data(event_receiver="django_ethereum_events.utils.to_0x_hex")
        )
        self.assertFalse(form.is_valid())
        self.assertIn("event_receiver", form.errors)

    def test_non_abstract_event_receiver_class(self):
        form = MonitoredEventForm(
            self._valid_form_data(
                event_receiver="django_ethereum_events.tests.test_forms_and_admin.NotAReceiver"
            )
        )
        self.assertFalse(form.is_valid())
        self.assertIn("event_receiver", form.errors)

    def test_abstract_event_receiver_itself_and_incomplete_subclass_rejected(self):
        for receiver in (
            "django_ethereum_events.chainevents.AbstractEventReceiver",
            "django_ethereum_events.tests.test_forms_and_admin.IncompleteEventReceiver",
        ):
            with self.subTest(receiver=receiver):
                form = MonitoredEventForm(self._valid_form_data(event_receiver=receiver))
                self.assertFalse(form.is_valid())
                self.assertIn("event_receiver", form.errors)

    def test_duplicate_topic_and_contract_address_returns_validation_error(self):
        MonitoredEvent.objects.register_event(
            event_name="LogDeposit",
            contract_address=CONTRACT_ADDRESS,
            contract_abi=self.bank_abi,
            event_receiver=VALID_RECEIVER,
        )

        # Duplicate even with lowercase input address
        form = MonitoredEventForm(self._valid_form_data(contract_address=CONTRACT_ADDRESS.lower()))
        self.assertFalse(form.is_valid())
        self.assertIn("__all__", form.errors)

    def test_updating_same_instance_excludes_self_from_duplicate_check(self):
        existing = MonitoredEvent.objects.register_event(
            event_name="LogDeposit",
            contract_address=CONTRACT_ADDRESS,
            contract_abi=self.bank_abi,
            event_receiver=VALID_RECEIVER,
        )

        form = MonitoredEventForm(
            self._valid_form_data(event_receiver=ALT_RECEIVER),
            instance=existing,
        )
        self.assertTrue(form.is_valid(), form.errors)
        updated = form.save()
        self.assertEqual(updated.pk, existing.pk)
        self.assertEqual(updated.event_receiver, ALT_RECEIVER)

    def test_register_event_raises_value_error_on_invalid_arguments(self):
        with self.assertRaises(ValueError):
            MonitoredEvent.objects.register_event(
                event_name="LogDeposit",
                contract_address="not-an-address",
                contract_abi=self.bank_abi,
                event_receiver=VALID_RECEIVER,
            )


class MonitoredEventEditFormTestCase(TestCase):
    def setUp(self):
        super().setUp()
        self.bank_abi = json.loads(BANK_ABI_RAW)
        self.event = MonitoredEvent.objects.register_event(
            event_name="LogDeposit",
            contract_address=CONTRACT_ADDRESS,
            contract_abi=self.bank_abi,
            event_receiver=VALID_RECEIVER,
        )

    def tearDown(self):
        super().tearDown()
        cache.clear()

    def _edit_data(self, **overrides):
        data = {
            "name": self.event.name,
            "contract_address": self.event.contract_address,
            "event_abi": self.event.event_abi,
            "topic": self.event.topic,
            "event_receiver": self.event.event_receiver,
            "monitored_from": 10,
        }
        data.update(overrides)
        return data

    def test_valid_edit_and_uppercase_topic_normalized_to_lowercase(self):
        uppercase_topic = f"0X{self.event.topic[2:].upper()}"
        form = MonitoredEventEditForm(
            self._edit_data(
                contract_address=CONTRACT_ADDRESS.lower(),
                topic=uppercase_topic,
                event_receiver=ALT_RECEIVER,
                monitored_from=25,
            ),
            instance=self.event,
        )
        self.assertTrue(form.is_valid(), form.errors)

        saved = form.save()
        self.assertEqual(saved.topic, self.event.topic.lower())
        self.assertEqual(saved.contract_address, Web3.to_checksum_address(CONTRACT_ADDRESS))
        self.assertEqual(saved.event_receiver, ALT_RECEIVER)
        self.assertEqual(saved.monitored_from, 25)

    def test_rejects_invalid_contract_address(self):
        form = MonitoredEventEditForm(
            self._edit_data(contract_address="0x" + "z" * 40),
            instance=self.event,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("contract_address", form.errors)

    def test_rejects_invalid_event_receiver(self):
        for bad_receiver in (
            "no.such.module.Receiver",
            "django_ethereum_events.chainevents.AbstractEventReceiver",
            "django_ethereum_events.tests.test_forms_and_admin.NotAReceiver",
        ):
            with self.subTest(bad_receiver=bad_receiver):
                form = MonitoredEventEditForm(
                    self._edit_data(event_receiver=bad_receiver),
                    instance=self.event,
                )
                self.assertFalse(form.is_valid())
                self.assertIn("event_receiver", form.errors)

    def test_rejects_invalid_event_abi_json_or_non_event(self):
        for bad_abi in (
            "{not-json",
            "[]",
            json.dumps({"type": "function", "name": "LogDeposit", "inputs": []}),
        ):
            with self.subTest(bad_abi=bad_abi):
                form = MonitoredEventEditForm(
                    self._edit_data(event_abi=bad_abi),
                    instance=self.event,
                )
                self.assertFalse(form.is_valid())
                self.assertIn("event_abi", form.errors)

    def test_rejects_malformed_event_abi_definition(self):
        bad_abi = json.dumps({"type": "event", "name": "LogDeposit", "inputs": [{"name": "x"}]})
        form = MonitoredEventEditForm(self._edit_data(event_abi=bad_abi), instance=self.event)
        self.assertFalse(form.is_valid())
        self.assertIn("__all__", form.errors)

    def test_rejects_event_abi_name_mismatch(self):
        withdraw_abi = json.dumps(get_event_abi(self.bank_abi, "LogWithdraw"))
        withdraw_topic = event_topic_from_contract_abi(self.bank_abi, "LogWithdraw")
        form = MonitoredEventEditForm(
            self._edit_data(name="LogDeposit", event_abi=withdraw_abi, topic=withdraw_topic),
            instance=self.event,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("__all__", form.errors)

    def test_rejects_invalid_topic_format_and_length(self):
        for bad_topic in ("0x" + "z" * 64, "a" * 66):
            with self.subTest(bad_topic=bad_topic):
                form = MonitoredEventEditForm(
                    self._edit_data(topic=bad_topic),
                    instance=self.event,
                )
                self.assertFalse(form.is_valid())
                self.assertIn("topic", form.errors)

    def test_rejects_mismatched_topic(self):
        withdraw_topic = event_topic_from_contract_abi(self.bank_abi, "LogWithdraw")
        form = MonitoredEventEditForm(
            self._edit_data(topic=withdraw_topic),
            instance=self.event,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("__all__", form.errors)

    def test_rejects_duplicate_topic_and_contract_address(self):
        other_event = MonitoredEvent.objects.register_event(
            event_name="LogDeposit",
            contract_address=ALT_CONTRACT_ADDRESS,
            contract_abi=self.bank_abi,
            event_receiver=VALID_RECEIVER,
        )

        # Attempting to move other_event onto self.event's (topic, contract_address)
        form = MonitoredEventEditForm(
            self._edit_data(
                contract_address=self.event.contract_address.lower(),
                topic=f"0X{self.event.topic[2:].upper()}",
            ),
            instance=other_event,
        )
        self.assertFalse(form.is_valid())
        self.assertTrue(form.non_field_errors())


class MonitoredEventAdminAndModelsTestCase(TestCase):
    def setUp(self):
        super().setUp()
        self.bank_abi = json.loads(BANK_ABI_RAW)
        self.event = MonitoredEvent.objects.register_event(
            event_name="LogDeposit",
            contract_address=CONTRACT_ADDRESS,
            contract_abi=self.bank_abi,
            event_receiver=VALID_RECEIVER,
        )

    def tearDown(self):
        super().tearDown()
        cache.clear()

    def test_admin_get_form_add_vs_change_and_registrations(self):
        admin_apps = tuple(
            dict.fromkeys(
                (
                    *settings.INSTALLED_APPS,
                    "django.contrib.admin",
                    "django.contrib.auth",
                    "django.contrib.contenttypes",
                )
            )
        )
        with override_settings(INSTALLED_APPS=admin_apps):
            from django.contrib import admin

            from django_ethereum_events.admin import FailedEventLogAdmin, MonitoredEventAdmin

            model_admin = MonitoredEventAdmin(MonitoredEvent, AdminSite())
            request = RequestFactory().get("/")

            add_form_cls = model_admin.get_form(request, obj=None)
            change_form_cls = model_admin.get_form(request, obj=self.event)

            self.assertTrue(issubclass(add_form_cls, MonitoredEventForm))
            self.assertFalse(issubclass(add_form_cls, MonitoredEventEditForm))
            self.assertIn("contract_abi", add_form_cls.base_fields)

            self.assertTrue(issubclass(change_form_cls, MonitoredEventEditForm))
            self.assertFalse(issubclass(change_form_cls, MonitoredEventForm))
            self.assertIn("event_abi", change_form_cls.base_fields)
            self.assertIn("topic", change_form_cls.base_fields)

            self.assertIn(Daemon, admin.site._registry)
            self.assertIsInstance(admin.site._registry[MonitoredEvent], MonitoredEventAdmin)
            self.assertIsInstance(admin.site._registry[FailedEventLog], FailedEventLogAdmin)

    def test_monitored_event_abi_parsed_caches_and_invalidates_on_change(self):
        first_parsed = self.event.event_abi_parsed
        second_parsed = self.event.event_abi_parsed
        self.assertIs(first_parsed, second_parsed)
        self.assertEqual(first_parsed["name"], "LogDeposit")

        withdraw_abi = get_event_abi(self.bank_abi, "LogWithdraw")
        self.event.event_abi = json.dumps(withdraw_abi)

        reparsed = self.event.event_abi_parsed
        self.assertIsNot(reparsed, first_parsed)
        self.assertEqual(reparsed["name"], "LogWithdraw")

    def test_model_str_representations(self):
        self.assertEqual(str(self.event), f"LogDeposit at {self.event.contract_address}")

        failed_log = FailedEventLog.objects.create(
            event="LogDeposit",
            transaction_hash="0x" + "a" * 64,
            transaction_index=0,
            block_hash="0x" + "b" * 64,
            block_number=1,
            log_index=0,
            address=self.event.contract_address,
            args="{}",
            monitored_event=self.event,
        )
        self.assertEqual(str(failed_log), "LogDeposit")
