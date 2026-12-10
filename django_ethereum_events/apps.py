from django.apps import AppConfig


class EthereumEventsConfig(AppConfig):
    default_auto_field = "django.db.models.AutoField"
    name = "django_ethereum_events"

    def ready(self) -> None:
        super().ready()

        import django_ethereum_events.signals  # noqa: F401
