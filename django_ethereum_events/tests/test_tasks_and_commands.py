from io import StringIO
from unittest.mock import patch

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings

from django_ethereum_events.event_listener import EventListener
from django_ethereum_events.models import Daemon
from django_ethereum_events.tasks import LOCK_KEY, cache_lock, event_listener


class CacheLockTestCase(TestCase):
    def tearDown(self):
        super().tearDown()
        cache.clear()

    def test_acquire_and_release(self):
        lock_id = "test_lock_acquire_release"
        with cache_lock(lock_id, timeout=60) as acquired:
            self.assertTrue(acquired)
            self.assertIsNotNone(cache.get(lock_id))

        self.assertIsNone(cache.get(lock_id))

    def test_release_happens_on_exception(self):
        lock_id = "test_lock_exception"
        with self.assertRaises(RuntimeError), cache_lock(lock_id, timeout=60) as acquired:
            self.assertTrue(acquired)
            raise RuntimeError("boom")

        self.assertIsNone(cache.get(lock_id))

    def test_contention_skips_and_preserves_existing_lock(self):
        lock_id = "test_lock_contention"
        with cache_lock(lock_id, timeout=60) as outer_acquired:
            self.assertTrue(outer_acquired)
            outer_token = cache.get(lock_id)

            with cache_lock(lock_id, timeout=60) as inner_acquired:
                self.assertFalse(inner_acquired)

            # Inner exit must not delete outer lock
            self.assertEqual(cache.get(lock_id), outer_token)

        self.assertIsNone(cache.get(lock_id))

    def test_owner_checked_release_does_not_delete_new_owners_lock(self):
        lock_id = "test_lock_owner_check"
        with cache_lock(lock_id, timeout=60) as acquired:
            self.assertTrue(acquired)
            # Simulate lock expiry and another worker acquiring the same key
            cache.set(lock_id, "other-worker-token", timeout=60)

        # Exiting the original lock context must NOT delete the new owner's lock
        self.assertEqual(cache.get(lock_id), "other-worker-token")

    def test_default_timeout_reads_setting(self):
        lock_id = "test_lock_setting_timeout"
        with (
            override_settings(ETHEREUM_EVENTS_LOCK_TIMEOUT=123),
            patch("django_ethereum_events.tasks.cache.add", wraps=cache.add) as mock_add,
        ):
            with cache_lock(lock_id) as acquired:
                self.assertTrue(acquired)

        self.assertEqual(mock_add.call_args.args[2], 123)


class EventListenerTaskTestCase(TestCase):
    def tearDown(self):
        super().tearDown()
        cache.clear()

    def test_task_skips_when_lock_is_held(self):
        cache.set(LOCK_KEY, "already-held-token", timeout=60)

        with patch("django_ethereum_events.tasks.EventListener") as mock_listener_cls:
            event_listener()

        mock_listener_cls.assert_not_called()
        self.assertEqual(cache.get(LOCK_KEY), "already-held-token")

    def test_task_exception_uses_update_fields_without_clobbering_block_number(self):
        daemon = Daemon.get_solo()
        daemon.block_number = 10
        daemon.save()

        def failing_execute(listener_self):
            # Simulate a concurrent update to Daemon.block_number in the DB
            Daemon.objects.filter(pk=listener_self.daemon.pk).update(block_number=99)
            raise RuntimeError("Simulated RPC failure")

        def fake_init(listener_self, rpc_provider=None):
            listener_self.daemon = Daemon.get_solo()

        with (
            patch.object(EventListener, "__init__", fake_init),
            patch.object(EventListener, "execute", failing_execute),
        ):
            event_listener()

        daemon.refresh_from_db()
        # Concurrent block_number update must be preserved because save uses update_fields
        self.assertEqual(daemon.block_number, 99)
        self.assertEqual(daemon.last_error_block_number, 11)


class ResetBlockDaemonCommandTestCase(TestCase):
    def setUp(self):
        super().setUp()
        daemon = Daemon.get_solo()
        daemon.block_number = 500
        daemon.last_error_block_number = 501
        daemon.save()

    def test_reset_default_zero(self):
        stdout = StringIO()
        call_command("reset_block_daemon", stdout=stdout)

        daemon = Daemon.get_solo()
        self.assertEqual(daemon.block_number, 0)
        self.assertEqual(daemon.last_error_block_number, 0)
        self.assertIn("reset to 0", stdout.getvalue())

    def test_reset_short_flag_with_explicit_block(self):
        stdout = StringIO()
        call_command("reset_block_daemon", "-b", "42", stdout=stdout)

        daemon = Daemon.get_solo()
        self.assertEqual(daemon.block_number, 42)
        self.assertEqual(daemon.last_error_block_number, 0)
        self.assertIn("reset to 42", stdout.getvalue())

    def test_reset_long_flag_with_explicit_block(self):
        stdout = StringIO()
        call_command("reset_block_daemon", "--block", "42", stdout=stdout)

        daemon = Daemon.get_solo()
        self.assertEqual(daemon.block_number, 42)
        self.assertEqual(daemon.last_error_block_number, 0)
        self.assertIn("reset to 42", stdout.getvalue())

    def test_reset_short_flag_without_value_defaults_to_zero(self):
        stdout = StringIO()
        call_command("reset_block_daemon", "-b", stdout=stdout)

        daemon = Daemon.get_solo()
        self.assertEqual(daemon.block_number, 0)
        self.assertEqual(daemon.last_error_block_number, 0)
        self.assertIn("reset to 0", stdout.getvalue())
