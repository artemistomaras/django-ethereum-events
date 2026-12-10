from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from celery import shared_task
from django.conf import settings
from django.core.cache import cache

from .event_listener import EventListener

if TYPE_CHECKING:
    from web3.providers import BaseProvider

LOCK_KEY: str = "_django_ethereum_events_cache_lock"
logger = logging.getLogger(__name__)


@contextmanager
def cache_lock(lock_id: str, timeout: int | None = None) -> Iterator[bool]:
    """Cache-based locking mechanism.

    Cache backends `memcached` and `redis` are recommended.
    """
    if timeout is None:
        timeout = getattr(settings, "ETHEREUM_EVENTS_LOCK_TIMEOUT", 300)
    token = uuid.uuid4().hex
    # cache.add fails if the key already exists
    acquired = cache.add(lock_id, token, timeout)
    try:
        yield acquired
    finally:
        if acquired and cache.get(lock_id) == token:
            cache.delete(lock_id)


@shared_task
def event_listener(rpc_provider: BaseProvider | None = None) -> None:
    """Celery task that traverses the blockchain looking for event logs.

    This task should be run periodically via celery beat to monitor for
    new blocks in the blockchain.

    Examples:
        CELERY_BEAT_SCHEDULE = {
            "ethereum_events": {
                "task": "django_ethereum_events.tasks.event_listener",
                "schedule": crontab(minute="*/2"),  # run every 2 minutes
            }
        }
    """
    with cache_lock(LOCK_KEY) as acquired:
        if acquired:
            listener = EventListener(rpc_provider=rpc_provider)
            try:
                listener.execute()
            except Exception:
                logger.exception("Exception while running event listener task")
                daemon = listener.daemon
                last_processed_block = daemon.block_number
                daemon.last_error_block_number = last_processed_block + 1
                daemon.save(update_fields=["last_error_block_number", "modified"])
        else:
            logger.info("Event listener is already running. Skipping execution.")
