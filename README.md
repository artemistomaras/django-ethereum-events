# django-ethereum-events

Ethereum smart contract event log monitoring for Django.

[![CI](https://github.com/artemistomaras/django-ethereum-events/actions/workflows/ci.yml/badge.svg)](https://github.com/artemistomaras/django-ethereum-events/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/django-ethereum-events.svg)](https://pypi.org/project/django-ethereum-events/)
[![Python versions](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://pypi.org/project/django-ethereum-events/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/artemistomaras/django-ethereum-events/blob/master/LICENSE)

## Overview

`django-ethereum-events` monitors an Ethereum-compatible blockchain for smart contract event logs, decodes matching logs using `web3.py`, and dispatches them to Django event receiver classes via a periodic Celery task.

Originally inspired by [gnosis/django-eth-events](https://github.com/gnosis/django-eth-events).

## Compatibility

| Dependency | Supported versions |
| --- | --- |
| Python | 3.11, 3.12, 3.13, 3.14 |
| Django | 5.2 LTS, 6.0, 6.1 |
| `web3.py` | 7.x, 8.x (`>=7.0,<9`) |
| Celery | `>=5.5` |
| `django-solo` | `>=2.6` |

## Installation

Install with `pip` or `uv`:

```bash
pip install django-ethereum-events
```

```bash
uv add django-ethereum-events
```

Add `"solo"` and `"django_ethereum_events"` to `INSTALLED_APPS`:

```python
INSTALLED_APPS = [
    # ...
    "solo",
    "django_ethereum_events",
]
```

Run database migrations:

```bash
python manage.py migrate django_ethereum_events
```

## Configuration

All library settings are read from Django `settings`:

| Setting | Default | Description |
| --- | --- | --- |
| `ETHEREUM_NODE_URI` | *(required)* | HTTP(S) JSON-RPC endpoint URL for the Ethereum node (for example, `"http://localhost:8545"`). Used when no custom `rpc_provider` is passed to `Web3Service` or `EventListener`. |
| `ETHEREUM_NODE_TIMEOUT` | `10` | HTTP request timeout in seconds passed to `web3.HTTPProvider`. |
| `ETHEREUM_GETH_POA` | `False` | When `True`, injects `web3.middleware.ExtraDataToPOAMiddleware` at layer `0` for Proof-of-Authority (Clique) networks. |
| `ETHEREUM_LOGS_MODE` | `"get_logs"` | Log retrieval strategy. `"get_logs"` fetches logs with a single batched `eth_getLogs` call per sub-range and automatically splits (halves) ranges down to 1 block if the RPC provider rejects a range, preserving checkpointed progress as sub-ranges complete. `"blocks"` iterates over every pending block and fetches transaction receipts. |
| `ETHEREUM_LOGS_BATCH_SIZE` | `1000` | Maximum number of blocks processed per `EventListener.execute()` call. Must be `>= 1`. In `"get_logs"` mode, set this to fit your RPC provider's `eth_getLogs` block-range and response-size limits. |
| `ETHEREUM_LOGS_FINALITY_TAG` | `None` | Optional block tag used to resolve the chain head (`"finalized"`, `"safe"`, or `"latest"`). When `None`, uses `web3.eth.block_number` (`latest`). |
| `ETHEREUM_LOGS_STAY_BEHIND_BLOCKS` | `0` | Number of blocks to trail behind the resolved head block (`max(0, head - stay_behind)`). Must be `>= 0`. |
| `ETHEREUM_EVENTS_LOCK_TIMEOUT` | `300` | Cache lock expiration time in seconds for the `django_ethereum_events.tasks.event_listener` Celery task. Not renewed mid-run; must exceed worst-case batch runtime. |

> **Upgrading from v4.x (`"blocks"` mode):** The default `ETHEREUM_LOGS_MODE` changed from `"blocks"` to `"get_logs"` in v5.0.0. Before upgrading, verify that `ETHEREUM_LOGS_BATCH_SIZE` (default `1000`) fits your RPC provider's `eth_getLogs` limits (oversized ranges are automatically halved down to 1 block on failure, but starting within your provider's limit avoids wasted retries). To keep v4's per-block transaction receipt scanning, set `ETHEREUM_LOGS_MODE = "blocks"`.

## Usage

### 1. Configure Django settings

```python
ETHEREUM_NODE_URI = "http://localhost:8545"

# Optional settings (shown with defaults)
ETHEREUM_NODE_TIMEOUT = 10
ETHEREUM_LOGS_MODE = "get_logs"  # or "blocks"
ETHEREUM_LOGS_BATCH_SIZE = 1000
ETHEREUM_LOGS_FINALITY_TAG = None  # "finalized", "safe", "latest", or None
ETHEREUM_LOGS_STAY_BEHIND_BLOCKS = 0
ETHEREUM_GETH_POA = False
ETHEREUM_EVENTS_LOCK_TIMEOUT = 300
```

### 2. Implement an event receiver

Subclass `AbstractEventReceiver` and implement `save(self, decoded_event)`:

```python
from django_ethereum_events.chainevents import AbstractEventReceiver


class CustomEventReceiver(AbstractEventReceiver):
    def save(self, decoded_event):
        # decoded_event is a web3 AttributeDict returned by
        # contract.events[event_name]().process_log(log)
        event_args = decoded_event["args"]
        tx_hash = decoded_event["transactionHash"]
        # ... handle event ...
```

### 3. Register a monitored event

Register events programmatically with `MonitoredEvent.objects.register_event()` or through Django admin:

```python
from django_ethereum_events.models import MonitoredEvent

contract_abi = """
[
    ...
]
"""  # JSON string or Python list of ABI dicts

MonitoredEvent.objects.register_event(
    event_name="MyEvent",
    contract_address="0x10f683d9acc908cA6b7A34726271229B846b0292",
    contract_abi=contract_abi,
    event_receiver="myapp.event_receivers.CustomEventReceiver",
)
```

### 4. Schedule the Celery task

Run `django_ethereum_events.tasks.event_listener` periodically with Celery Beat:

```python
from celery.schedules import crontab

CELERY_BEAT_SCHEDULE = {
    "ethereum_events": {
        "task": "django_ethereum_events.tasks.event_listener",
        "schedule": crontab(minute="*/1"),
    }
}
```

## Reorgs & Finality

By default, the head ceiling is the chain's `latest` block (`ETHEREUM_LOGS_FINALITY_TAG = None`, `ETHEREUM_LOGS_STAY_BEHIND_BLOCKS = 0`). This matches v4 behavior so local development nodes, `eth-tester`, PoA networks, and L2 chains work out of the box.

Stateless `eth_getLogs` and block polling do **not** rewind past `Daemon.block_number` after a chain reorganization. Reorg safety comes from keeping the head ceiling behind finalized or sufficiently confirmed blocks:

- **Ethereum PoS nodes:** set `ETHEREUM_LOGS_FINALITY_TAG = "finalized"` (or `"safe"`).
- **PoA, L2, or chains without finality tags:** set `ETHEREUM_LOGS_STAY_BEHIND_BLOCKS = 12` (or an appropriate confirmation depth for your network).

## Delivery Semantics & Locking

- **At-least-once delivery:** Event receivers may be called more than once for the same log if a worker crashes before `Daemon.block_number` is saved, if the cache lock expires mid-run, or if `Daemon.block_number` is reset. Make receivers idempotent — for example, deduplicate on `(transactionHash, logIndex)`.
- **Per-block checkpointing:** In `"get_logs"` mode, `EventListener` checkpoints `Daemon.block_number` after each block's receivers finish and at sub-range boundaries, minimizing redelivery on crash or mid-batch failure. `"blocks"` mode also updates `Daemon.block_number` after each block finishes.
- **Lock timeout and shared cache backend:** `event_listener` acquires a lock in Django's default cache (`django.core.cache.cache`) using a per-invocation UUID token so concurrent Celery workers do not process the same blocks, and Django signals use the same cache to notify the decoder when `MonitoredEvent` records change. `ETHEREUM_EVENTS_LOCK_TIMEOUT` (default `300` seconds) is **not** renewed mid-run and must exceed your worst-case batch runtime. In production, configure a shared cache backend such as Redis or Memcached — do **not** use `LocMemCache`, which is process-local and cannot coordinate locks or decoder updates across multiple workers.

## Event receivers and error handling

Event receivers run synchronously inside the `event_listener` task. If processing an event involves slow I/O or external calls, serialize `decoded_event` with `HexJsonEncoder` and hand it off to another Celery task:

```python
import json

from django_ethereum_events.chainevents import AbstractEventReceiver
from django_ethereum_events.utils import HexJsonEncoder


class CustomEventReceiver(AbstractEventReceiver):
    def save(self, decoded_event):
        payload = json.dumps(decoded_event, cls=HexJsonEncoder)
        my_custom_task.delay(payload)
```

If an unhandled exception is raised inside `save()`, `EventListener` logs the traceback, creates a `django_ethereum_events.models.FailedEventLog` record containing the event details and JSON-serialized `args`, and continues processing remaining events. `FailedEventLog` entries are not retried automatically; replay them from application code or inspect them in Django admin.

## Management commands and Django admin

Progress is tracked by the singleton `django_ethereum_events.models.Daemon` model (`block_number` and `last_error_block_number`).

To reset the last processed block number (and clear `last_error_block_number` to `0`), run:

```bash
python manage.py reset_block_daemon
python manage.py reset_block_daemon --block 12345
python manage.py reset_block_daemon -b 12345
```

When reset to `0` (the default), the next `event_listener` run starts from block `1`.

The Django admin registers:

- **`Daemon`** (singleton): view or edit the last processed block and last error block.
- **`MonitoredEvent`**: add or edit monitored contract events with validation for checksum addresses, event ABI JSON, 32-byte `0x`-prefixed topics, and `AbstractEventReceiver` subclasses.
- **`FailedEventLog`**: inspect events whose receiver raised an exception.

## Example project and changelog

- See [CHANGELOG.md](https://github.com/artemistomaras/django-ethereum-events/blob/master/CHANGELOG.md) for release notes and the **v4.x to v5.0 migration guide**.
- See [example/](https://github.com/artemistomaras/django-ethereum-events/tree/master/example) for a sample Django application with a Solidity contract and management commands.
- See [CONTRIBUTING.md](https://github.com/artemistomaras/django-ethereum-events/blob/master/CONTRIBUTING.md) for local development and pull request instructions.
