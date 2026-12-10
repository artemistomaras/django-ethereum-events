# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [5.0.0]

### Breaking Changes

- Dropped Python < 3.11 support. Requires Python 3.11–3.14.
- Dropped Django < 5.2 support. Requires Django 5.2 LTS, 6.0, or 6.1.
- Updated minimum dependency versions: `web3>=7.0,<9`, `eth-utils>=5.0`, `hexbytes>=1.0`, `celery>=5.5`, `django-solo>=2.6`.
- Replaced `ETHEREUM_LOGS_FILTER_AVAILABLE` with `ETHEREUM_LOGS_MODE` (`"get_logs"` default, or `"blocks"`). The default log retrieval mode is now stateless batched `eth_getLogs` (with automatic range halving down to 1 block on RPC errors) instead of iterating through every block and transaction receipt.
- `ETHEREUM_LOGS_BATCH_SIZE` (default `1000`, lowered from `10000`) now raises `ValueError` if `< 1` and scans `N` blocks (`[start, start + N - 1]`) per batch instead of `N + 1`.
- Removed `django_ethereum_events.utils.Singleton` and stopped using it as a metaclass on `Web3Service`; each `Web3Service(rpc_provider=...)` call builds a fresh `Web3` instance and injects `web3.middleware.ExtraDataToPOAMiddleware` (replacing removed `geth_poa_middleware`) when `ETHEREUM_GETH_POA = True`.
- Removed `default_app_config` from `django_ethereum_events/__init__.py` (Django 5.2+ auto-discovers `EthereumEventsConfig`).
- Standardized topics and hashes (`MonitoredEvent.topic`, `FailedEventLog.transaction_hash`, `FailedEventLog.block_hash`, `event_topic_from_contract_abi`, and `HexJsonEncoder`) to lowercase `0x`-prefixed hex strings for compatibility with `hexbytes>=1.0`.
- Replaced `MonitoredEvent.Meta.unique_together` with `UniqueConstraint(fields=["topic", "contract_address"], name="unique_monitored_event_topic_contract")` (migration `0006`).
- `AbstractEventReceiver` now inherits directly from `abc.ABC` (removed `six` dependency).
- Removed legacy `setup.py`, `MANIFEST.in`, `runtests.py`, `tox.ini`, `.travis.yml`, `.flake8`, `.coveragerc`, and `django_ethereum_events/settings/dev.py`.

### Added

- `django_ethereum_events.__version__` package version attribute.
- `ETHEREUM_LOGS_MODE` setting supporting `"get_logs"` (default) and `"blocks"`. `"get_logs"` uses a single batched `eth_getLogs` call per sub-range, automatically splits (halves) ranges down to 1 block if the RPC provider rejects a range while preserving checkpointed progress as sub-ranges complete, and checkpoints `Daemon.block_number` after each block's receivers finish and at sub-range boundaries.
- `ETHEREUM_LOGS_FINALITY_TAG` setting (`"finalized"`, `"safe"`, `"latest"`, or `None`) for finality-aware head block resolution.
- `ETHEREUM_LOGS_STAY_BEHIND_BLOCKS` setting (default `0`) to stay behind the chain head for reorg protection.
- `ETHEREUM_EVENTS_LOCK_TIMEOUT` setting (default `300` seconds) for the Celery task cache lock TTL.
- `django_ethereum_events.utils.to_0x_hex()` helper for consistent `0x`-prefixed hex normalization across `hexbytes` 1.x/2.x, `bytes`, `bytearray`, and `str`.
- `MonitoredEventEditForm` to validate edits to existing `MonitoredEvent` records in Django admin.
- Migration `0006_alter_monitoredevent_unique_together_and_more`.
- PEP 621/735 `pyproject.toml` packaging with Hatchling, Ruff, pytest, and GitHub Actions CI and PyPI OIDC release workflows.

### Changed

- Switched `Decoder` from private `web3._utils.events.get_event_data` to the public `web3.py` contract event API (`contract.events[event_name]().process_log(log)`).
- Migrated `EventListener` to `web3.py` snake_case APIs (`block_number`, `get_block`, `get_transaction_receipt`, `get_logs`, `to_checksum_address`).
- Pinned `EthereumEventsConfig.default_auto_field = "django.db.models.AutoField"` to avoid spurious migrations in projects using `BigAutoField`.
- Converted `README.rst` to `README.md`, added `CHANGELOG.md`, and updated `CONTRIBUTING.md`.

### Fixed

- Fixed off-by-one error in `EventListener._get_block_range()` where `ETHEREUM_LOGS_BATCH_SIZE` processed `step + 1` blocks per batch.
- Fixed Celery `cache_lock` race condition by storing a per-invocation UUID token and verifying ownership before deleting the lock key.
- Fixed `Decoder.refresh_state()` signal feedback loop by updating `monitored_from` via `QuerySet.update()` instead of `Model.save()`.
- Fixed stale `MonitoredEvent.event_abi_parsed` caching when `event_abi` is modified on an instance.
- Guarded against empty `topics` lists in `Decoder` and `EventListener`, and skipped log entries marked `removed=True` in `EventListener`.
- Fixed `"blocks"` mode to catch `web3.exceptions.TransactionNotFound` on `get_transaction_receipt()`, log a warning, and skip the transaction (resolving #20 in both `"get_logs"` and `"blocks"` modes).
- Fixed `"get_logs"` mode to call `check_for_state_updates()` when `MonitoredEvent` records change (previously skipped in filter mode).
- Fixed `FailedEventLog` to store `0x`-prefixed `transaction_hash` and `block_hash` and checksummed `address`.
- Fixed `reset_block_daemon` argument parsing by adding `const=0` so running `reset_block_daemon -b` / `--block` without a value resets to `0` instead of raising an error with `None`.
- Fixed documentation typos (`MonitoredEvent.objects.register_event`, `AbstractEventReceiver`, `from celery.schedules import crontab`, `CELERY_BEAT_SCHEDULE`, `INSTALLED_APPS` syntax).

### Migrating from v4.x to v5.0

1. **Upgrade runtime and dependencies:** Upgrade to Python 3.11+ and Django 5.2+, along with `web3>=7.0,<9`, `celery>=5.5`, and `django-solo>=2.6`.
2. **Replace `ETHEREUM_LOGS_FILTER_AVAILABLE` with `ETHEREUM_LOGS_MODE`:**
   - **Upgrading from v4's default `"blocks"` mode:** The default mode changed from `"blocks"` to `"get_logs"` in v5.0.0. Make sure `ETHEREUM_LOGS_BATCH_SIZE` (default `1000`) fits your RPC provider's `eth_getLogs` block-range and response-size limits (ranges are automatically halved down to 1 block on RPC errors, but setting a fitting batch size avoids unnecessary retries). If you want to keep per-block transaction receipt scanning, set `ETHEREUM_LOGS_MODE = "blocks"`.
   - If you previously set `ETHEREUM_LOGS_FILTER_AVAILABLE = True`, remove it — stateless `"get_logs"` mode is now the default.
3. **Review batching and finality settings:** `ETHEREUM_LOGS_BATCH_SIZE` (default `1000`, lowered from `10000`) now raises `ValueError` if `< 1` and scans `N` blocks (`[start, start + N - 1]`) instead of `N + 1`. Stateless `eth_getLogs` and block polling do not rewind past `Daemon.block_number` after a reorg; configure `ETHEREUM_LOGS_FINALITY_TAG = "finalized"` (or `"safe"`) on Ethereum PoS nodes, or `ETHEREUM_LOGS_STAY_BEHIND_BLOCKS` (for example `12`) on PoA/L2 chains, if your chain can reorganize recent blocks.
4. **Update Celery Beat settings:** If you still use Celery 3/4 setting names, migrate `CELERYBEAT_SCHEDULE` to `CELERY_BEAT_SCHEDULE` and `from celery.beat import crontab` to `from celery.schedules import crontab`.
5. **Check custom `Web3Service` and `HexBytes` usage:** `django_ethereum_events.utils.Singleton` was removed and `Web3Service` is no longer a singleton (each `Web3Service()` call creates a fresh `Web3` instance). With `web3.py` v7+ and `hexbytes>=1.0`, `HexBytes.hex()` no longer includes a `0x` prefix — use `.to_0x_hex()` or `django_ethereum_events.utils.to_0x_hex()` when converting hashes or topics to strings, and `HexJsonEncoder` when JSON-serializing `decoded_event`. Existing `MonitoredEvent.topic` rows without a `0x` prefix are normalized automatically at runtime by `Decoder`.
6. **Run migrations:** Execute `python manage.py migrate django_ethereum_events` to apply `0006_alter_monitoredevent_unique_together_and_more`.
7. **Verify your production cache backend and lock timeout:** Ensure Django's default cache uses a shared backend (Redis or Memcached) rather than `LocMemCache` so the `event_listener` lock and decoder state refresh work across Celery workers, and set `ETHEREUM_EVENTS_LOCK_TIMEOUT` (default `300` seconds, not renewed mid-run) above your worst-case batch runtime.

## [4.2.0] - 2022-04-01

### Added

- Added `ETHEREUM_LOGS_FILTER_AVAILABLE` option to fetch logs via RPC filters instead of iterating through all blocks and transactions.

### Changed

- Refactored `Decoder` to store monitored events keyed by `(address, topic)` instead of separate lists, preventing mismatched address/topic pairs.
- Replaced deprecated `ugettext_lazy` with `gettext_lazy`.

### Fixed

- Removed address lowercasing and fixed topic filtering in `Decoder` and `EventListener`.

## [4.1.1] - 2021-11-02

### Fixed

- Updated `cache_lock` in `tasks.py` to release the lock only when it was acquired in the current context.

## [4.1.0] - 2020-07-02

### Fixed

- Fixed PoA middleware injection in `Web3Service`.

## [4.0.0] - 2020-02-06

### Added

- Added `web3.py` v5 and Django 3.x support.
- Added the `example/` Django application.

### Fixed

- Fixed `get_event_data` usage in `Decoder` for `web3.py` v5.
- Fixed `six` import compatibility for Django 3.x in `AbstractEventReceiver`.
