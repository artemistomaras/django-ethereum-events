from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, cast

from django.core.cache import cache
from eth_utils import event_abi_to_log_topic
from hexbytes import HexBytes

if TYPE_CHECKING:
    from eth_typing import ABIEvent, HexStr


def to_0x_hex(value: bytes | bytearray | str) -> HexStr:
    """Normalize HexBytes, bytes, bytearray, or hex str to a lowercase 0x-prefixed hex string.

    Works consistently across hexbytes 1.x and 2.x (where `.hex()` omits the `0x` prefix).
    """
    if isinstance(value, (bytes, bytearray)):
        hex_str = value.hex()
        if hex_str.startswith(("0x", "0X")):
            hex_str = hex_str[2:]
        return cast("HexStr", f"0x{hex_str.lower()}")
    if isinstance(value, str):
        hex_str = value[2:] if value.startswith(("0x", "0X")) else value
        return cast("HexStr", f"0x{hex_str.lower()}")
    raise TypeError(f"Expected HexBytes, bytes, bytearray, or str, got {type(value).__name__}")


def get_event_abi(abi: Sequence[Mapping[str, Any]], event_name: str) -> ABIEvent:
    """Extract the event ABI entry from the given contract ABI.

    Args:
        abi (list): the contract ABI
        event_name (str): the event name

    Returns:
        dict: the event-specific ABI entry
    """
    for entry in abi:
        if (
            isinstance(entry, dict)
            and entry.get("type") == "event"
            and entry.get("name") == event_name
        ):
            return cast("ABIEvent", entry)
    raise ValueError(f"Event `{event_name}` not found in the contract abi")


def event_topic_from_contract_abi(
    abi: str | Sequence[Mapping[str, Any]], event_name: str
) -> HexStr:
    """Return the 0x-prefixed event topic from the contract ABI.

    Args:
        abi (str | list): contract ABI
        event_name (str): the desired event name

    Returns:
        str: the 0x-prefixed event topic hex string
    """
    parsed_abi: Sequence[Mapping[str, Any]] = json.loads(abi) if isinstance(abi, str) else abi

    event_abi = get_event_abi(parsed_abi, event_name)
    event_topic = event_abi_to_log_topic(event_abi)
    return to_0x_hex(event_topic)


def refresh_cache_update_value(update_required: bool = False) -> None:
    from .models import CACHE_UPDATE_KEY

    cache.set(CACHE_UPDATE_KEY, update_required)


class HexJsonEncoder(json.JSONEncoder):
    """JSONEncoder that serializes decoded event logs containing HexBytes, bytes, and mappings."""

    def default(self, o: Any) -> Any:
        if isinstance(o, (HexBytes, bytes, bytearray)):
            return to_0x_hex(o)
        if isinstance(o, Mapping):
            return dict(o)
        return super().default(o)
