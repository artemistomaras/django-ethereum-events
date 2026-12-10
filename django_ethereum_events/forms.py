from __future__ import annotations

import inspect
import json
from typing import TYPE_CHECKING, Any, cast

from django import forms
from django.forms import widgets
from django.utils.module_loading import import_string
from django.utils.translation import gettext_lazy as _
from eth_utils import event_abi_to_log_topic, is_hex, is_hex_address
from web3 import Web3

from .chainevents import AbstractEventReceiver
from .models import MonitoredEvent
from .utils import get_event_abi, to_0x_hex

if TYPE_CHECKING:
    from eth_typing import ABIEvent, ChecksumAddress, HexStr

    _MonitoredEventModelForm = forms.ModelForm[MonitoredEvent]
else:
    _MonitoredEventModelForm = forms.ModelForm


def _validate_contract_address(contract_address: str) -> ChecksumAddress:
    if not is_hex_address(contract_address):
        raise forms.ValidationError(
            _("Contract address %(address)s is not a valid hex address")
            % {"address": contract_address}
        )
    return Web3.to_checksum_address(contract_address)


def _validate_event_receiver(event_receiver: str) -> str:
    try:
        event_handler_cls = import_string(event_receiver)
    except ImportError as exc:
        raise forms.ValidationError(
            _("Cannot import module %(module)s") % {"module": event_receiver}
        ) from exc

    if (
        not inspect.isclass(event_handler_cls)
        or not issubclass(event_handler_cls, AbstractEventReceiver)
        or inspect.isabstract(event_handler_cls)
    ):
        raise forms.ValidationError(
            _("%(receiver)s is not a valid subclass of AbstractEventReceiver")
            % {"receiver": event_receiver}
        )

    return event_receiver


class MonitoredEventForm(_MonitoredEventModelForm):
    name = forms.CharField(max_length=256)
    contract_address = forms.CharField(max_length=42, min_length=42)
    contract_abi = forms.Field(widget=widgets.Textarea)
    event_receiver = forms.CharField(max_length=256)

    _event_abi: ABIEvent
    _topic: HexStr

    class Meta:
        model = MonitoredEvent
        fields = ("name", "contract_address", "event_receiver")

    def clean_contract_address(self) -> ChecksumAddress:
        return _validate_contract_address(self.cleaned_data["contract_address"])

    def clean_contract_abi(self) -> list[dict[str, Any]]:
        contract_abi: Any = self.cleaned_data["contract_abi"]
        is_str = isinstance(contract_abi, str)
        is_list = isinstance(contract_abi, list)

        if not (is_str or is_list):
            raise forms.ValidationError(_("Contract abi must be either `str` or `list`"))

        if is_str:
            try:
                contract_abi = json.loads(contract_abi)
            except (ValueError, TypeError) as exc:
                raise forms.ValidationError(_("Invalid contract abi")) from exc

        if not isinstance(contract_abi, list) or not all(
            isinstance(entry, dict) for entry in contract_abi
        ):
            raise forms.ValidationError(_("Contract abi must be a JSON list of ABI objects"))

        return contract_abi

    def clean_event_receiver(self) -> str:
        return _validate_event_receiver(self.cleaned_data["event_receiver"])

    def clean(self) -> dict[str, Any] | None:
        cleaned_data = super().clean()
        if cleaned_data is None:
            return None

        name = cleaned_data.get("name")
        abi = cleaned_data.get("contract_abi")
        contract_address = cleaned_data.get("contract_address")

        if not name or abi is None:
            return cleaned_data

        try:
            self._event_abi = get_event_abi(abi, name)
        except ValueError as exc:
            raise forms.ValidationError(
                _("Event %(name)s cannot be found in the given contract ABI") % {"name": name}
            ) from exc

        try:
            self._topic = to_0x_hex(event_abi_to_log_topic(self._event_abi))
        except (KeyError, TypeError, ValueError) as exc:
            raise forms.ValidationError(_("Invalid event ABI definition")) from exc

        if contract_address:
            qs = MonitoredEvent.objects.filter(
                topic=self._topic,
                contract_address=contract_address,
            )
            if self.instance.pk is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise forms.ValidationError(
                    _("A MonitoredEvent with this topic and contract address already exists.")
                )

        return cleaned_data

    def save(self, commit: bool = True) -> MonitoredEvent:
        event = super().save(commit=False)

        event.topic = self._topic
        event.event_abi = json.dumps(self._event_abi)
        if commit:
            event.save()

        return event


class MonitoredEventEditForm(_MonitoredEventModelForm):
    """Validation form for editing existing MonitoredEvent records in Django admin."""

    _parsed_event_abi: ABIEvent | None

    class Meta:
        model = MonitoredEvent
        fields = (
            "name",
            "contract_address",
            "event_abi",
            "topic",
            "event_receiver",
            "monitored_from",
        )

    def clean_contract_address(self) -> ChecksumAddress:
        return _validate_contract_address(self.cleaned_data["contract_address"])

    def clean_event_receiver(self) -> str:
        return _validate_event_receiver(self.cleaned_data["event_receiver"])

    def clean_event_abi(self) -> str:
        raw_abi: str = self.cleaned_data["event_abi"]
        try:
            parsed = json.loads(raw_abi)
        except (ValueError, TypeError) as exc:
            raise forms.ValidationError(_("Invalid event ABI JSON")) from exc

        if not isinstance(parsed, dict) or parsed.get("type") != "event":
            raise forms.ValidationError(
                _("Event ABI must be a JSON object with type equal to 'event'")
            )

        self._parsed_event_abi = cast("ABIEvent", parsed)
        return raw_abi

    def clean_topic(self) -> HexStr:
        topic: str = self.cleaned_data["topic"]
        if not is_hex(topic):
            raise forms.ValidationError(_("Topic must be a valid hex string"))
        normalized = to_0x_hex(topic)
        if len(normalized) != 66:
            raise forms.ValidationError(_("Topic must be a 32-byte 0x-prefixed hex string"))
        return normalized

    def clean(self) -> dict[str, Any] | None:
        cleaned_data = super().clean()
        if cleaned_data is None:
            return None

        name = cleaned_data.get("name")
        topic = cleaned_data.get("topic")
        parsed_abi: ABIEvent | None = getattr(self, "_parsed_event_abi", None)

        if parsed_abi is not None:
            if name and parsed_abi.get("name") != name:
                raise forms.ValidationError(
                    _("Event ABI name '%(abi_name)s' does not match event name '%(name)s'")
                    % {"abi_name": parsed_abi.get("name"), "name": name}
                )
            try:
                expected_topic = to_0x_hex(event_abi_to_log_topic(parsed_abi))
            except (KeyError, TypeError, ValueError) as exc:
                raise forms.ValidationError(_("Invalid event ABI definition")) from exc

            if topic and topic != expected_topic:
                raise forms.ValidationError(
                    _("Topic %(topic)s does not match event ABI topic %(expected)s")
                    % {"topic": topic, "expected": expected_topic}
                )

        return cleaned_data
