from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent

SECRET_KEY = "test-secret-key-not-for-production"  # noqa: S105

DEBUG = True

INSTALLED_APPS = (
    "django_ethereum_events",
    "solo",
)

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }
}

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CELERY_TASK_ALWAYS_EAGER = True

ETHEREUM_NODE_URI = "http://localhost:8545"
