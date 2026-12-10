from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from web3.types import EventData


class AbstractEventReceiver(ABC):
    """Abstract EventReceiver class.

    For every Event that is monitored, an Event handler that inherits
    this class must be created and the `save` method must be implemented.
    """

    @abstractmethod
    def save(self, decoded_event: EventData) -> Any:
        pass
