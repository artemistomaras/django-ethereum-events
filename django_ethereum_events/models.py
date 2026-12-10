from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, cast

from django.core.validators import MinLengthValidator
from django.db import models
from django.utils.translation import gettext_lazy as _
from solo.models import SingletonModel

if TYPE_CHECKING:
    from eth_typing import ABIEvent

CACHE_UPDATE_KEY: str = "_django_ethereum_events_update_required"


class Daemon(SingletonModel):
    """Model responsible for storing blockchain related information."""

    block_number = models.IntegerField(default=0, help_text=_("Last block processed"))
    last_error_block_number = models.IntegerField(default=0)
    created = models.DateTimeField(auto_now_add=True)
    modified = models.DateTimeField(auto_now=True)


class EventManager(models.Manager["MonitoredEvent"]):
    """Model manager for MonitoredEvent model."""

    @staticmethod
    def register_event(
        event_name: str,
        contract_address: str,
        contract_abi: str | Sequence[Mapping[str, Any]],
        event_receiver: str,
    ) -> MonitoredEvent:
        """Helper function that creates a new MonitoredEvent.

        Args:
            event_name (str): the name of the Event that is being emitted
            contract_address (str): the address of the contract emitting the event (hexstring)
            contract_abi (str | list): the contract abi either as `str` or `list`
            event_receiver (str): dotted path to an AbstractEventReceiver subclass

        Returns:
            The created MonitoredEvent object

        Raises:
            ValueError: if any of the above fields are malformed.
        """
        from .forms import MonitoredEventForm

        form = MonitoredEventForm(
            {
                "name": event_name,
                "contract_address": contract_address,
                "event_receiver": event_receiver,
                "contract_abi": contract_abi,
            }
        )

        if form.is_valid():
            return form.save()

        raise ValueError(f"The following arguments are invalid \n{form.errors.as_text()}")


class MonitoredEvent(models.Model):
    """Holds the events that are currently monitored on the blockchain."""

    name = models.CharField(max_length=256)
    contract_address = models.CharField(max_length=42, validators=[MinLengthValidator(42)])
    event_abi = models.TextField()
    topic = models.CharField(max_length=66, validators=[MinLengthValidator(66)])
    event_receiver = models.CharField(max_length=256)
    monitored_from = models.IntegerField(
        blank=True,
        null=True,
        help_text=_("Block number in which monitoring for this event started"),
    )

    objects = EventManager()

    _event_abi_raw: str | None
    _event_abi_parsed: ABIEvent

    class Meta:
        verbose_name = _("Monitored Event")
        verbose_name_plural = _("Monitored Events")
        constraints = [
            models.UniqueConstraint(
                fields=["topic", "contract_address"],
                name="unique_monitored_event_topic_contract",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} at {self.contract_address}"

    @property
    def event_abi_parsed(self) -> ABIEvent:
        if getattr(self, "_event_abi_raw", None) != self.event_abi:
            self._event_abi_parsed = cast("ABIEvent", json.loads(self.event_abi))
            self._event_abi_raw = self.event_abi
        return self._event_abi_parsed


class FailedEventLog(models.Model):
    """Stores event logs that raised an exception inside the client's event_receiver method.

    When a decoded log passed into the client's implementation of `AbstractEventReceiver`
    raises an exception, the `EventListener` is not halted. Instead, the event log that caused
    the unhandled exception is stored in this model, along with all the information for the user
    to replay the invocation of the custom `event_receiver` implementation.
    """

    event = models.CharField(max_length=256)
    transaction_hash = models.CharField(max_length=66, validators=[MinLengthValidator(66)])
    transaction_index = models.IntegerField()
    block_hash = models.CharField(max_length=66, validators=[MinLengthValidator(66)])
    block_number = models.IntegerField()
    log_index = models.IntegerField()
    address = models.CharField(max_length=42, validators=[MinLengthValidator(42)])
    args = models.TextField(default="{}")
    monitored_event = models.ForeignKey(
        MonitoredEvent, related_name="failed_events", on_delete=models.CASCADE
    )
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Failed to process Event")
        verbose_name_plural = _("Failed to process Events")

    def __str__(self) -> str:
        return self.event
