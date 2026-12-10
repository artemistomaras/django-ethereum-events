import json

from django.test import SimpleTestCase
from hexbytes import HexBytes
from web3.datastructures import AttributeDict

from django_ethereum_events.tests.contracts.bank import BANK_ABI_RAW
from django_ethereum_events.utils import (
    HexJsonEncoder,
    event_topic_from_contract_abi,
    get_event_abi,
    to_0x_hex,
)

LOG_DEPOSIT_TOPIC = "0x1b851e1031ef35a238e6c67d0c7991162390df915f70eaf9098dbf0b175a6198"


class _PrefixedHexBytes(bytes):
    """Simulates a bytes subclass whose .hex() includes a 0x prefix."""

    def hex(self, *args, **kwargs):
        return f"0x{super().hex(*args, **kwargs).upper()}"


class To0xHexTestCase(SimpleTestCase):
    def test_hexbytes(self):
        self.assertEqual(to_0x_hex(HexBytes("0xAbCd01")), "0xabcd01")

    def test_bytes(self):
        self.assertEqual(to_0x_hex(b"\xde\xad\xbe\xef"), "0xdeadbeef")

    def test_bytearray(self):
        self.assertEqual(to_0x_hex(bytearray(b"\x01\xab\xff")), "0x01abff")

    def test_bytes_subclass_with_0x_hex_method(self):
        self.assertEqual(to_0x_hex(_PrefixedHexBytes(b"\xab\xcd")), "0xabcd")

    def test_lowercase_0x_string(self):
        self.assertEqual(to_0x_hex("0xdeadbeef"), "0xdeadbeef")

    def test_uppercase_0x_string(self):
        self.assertEqual(to_0x_hex("0XDEADBEEF"), "0xdeadbeef")

    def test_mixed_case_0x_string(self):
        self.assertEqual(to_0x_hex("0xDeAdBeEf"), "0xdeadbeef")

    def test_non_prefixed_hex_string(self):
        self.assertEqual(to_0x_hex("DeAdBeEf"), "0xdeadbeef")

    def test_invalid_type_raises_type_error(self):
        for invalid in (123, None, ["0x01"], {"hex": "0x01"}):
            with self.subTest(invalid=invalid), self.assertRaises(TypeError):
                to_0x_hex(invalid)


class EventAbiUtilsTestCase(SimpleTestCase):
    def setUp(self):
        self.bank_abi = json.loads(BANK_ABI_RAW)

    def test_get_event_abi_finds_event_and_skips_non_dict_and_non_event_entries(self):
        mixed_abi = [
            None,
            "not-a-dict",
            42,
            {"type": "function", "name": "LogDeposit", "inputs": []},
            {"type": "constructor", "inputs": []},
            *self.bank_abi,
        ]
        event_abi = get_event_abi(mixed_abi, "LogDeposit")
        self.assertEqual(event_abi["type"], "event")
        self.assertEqual(event_abi["name"], "LogDeposit")

    def test_get_event_abi_missing_raises_value_error(self):
        with self.assertRaises(ValueError):
            get_event_abi(self.bank_abi, "NonExistentEvent")

    def test_event_topic_from_contract_abi_with_list(self):
        topic = event_topic_from_contract_abi(self.bank_abi, "LogDeposit")
        self.assertEqual(topic, LOG_DEPOSIT_TOPIC)
        self.assertTrue(topic.startswith("0x"))
        self.assertEqual(topic, topic.lower())

    def test_event_topic_from_contract_abi_with_json_str(self):
        topic = event_topic_from_contract_abi(BANK_ABI_RAW, "LogDeposit")
        self.assertEqual(topic, LOG_DEPOSIT_TOPIC)

    def test_event_topic_from_contract_abi_missing_event_raises_value_error(self):
        with self.assertRaises(ValueError):
            event_topic_from_contract_abi(self.bank_abi, "DoesNotExist")


class HexJsonEncoderTestCase(SimpleTestCase):
    def test_encodes_hexbytes_bytes_bytearray_nested_attributedict_lists_and_tuples(self):
        payload = AttributeDict(
            {
                "hex_val": HexBytes("0xAbCd"),
                "raw_bytes": b"\x01\x02",
                "byte_arr": bytearray(b"\xff\xee"),
                "nested": AttributeDict(
                    {
                        "items_list": [HexBytes("0x10"), b"\x20"],
                        "items_tuple": (bytearray(b"\x30"), "plain", 7),
                    }
                ),
            }
        )

        encoded = json.dumps(payload, cls=HexJsonEncoder)
        decoded = json.loads(encoded)

        self.assertEqual(
            decoded,
            {
                "hex_val": "0xabcd",
                "raw_bytes": "0x0102",
                "byte_arr": "0xffee",
                "nested": {
                    "items_list": ["0x10", "0x20"],
                    "items_tuple": ["0x30", "plain", 7],
                },
            },
        )

    def test_non_serializable_object_raises_type_error(self):
        with self.assertRaises(TypeError):
            json.dumps({"bad": object()}, cls=HexJsonEncoder)
