from typing import Any

from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import MonitoredEvent
from .utils import refresh_cache_update_value


@receiver(post_save, sender=MonitoredEvent)
def monitored_event_created_or_updated(**kwargs: Any) -> None:
    refresh_cache_update_value(update_required=True)


@receiver(post_delete, sender=MonitoredEvent)
def monitored_event_deleted(**kwargs: Any) -> None:
    refresh_cache_update_value(update_required=True)
