from django.core.management import BaseCommand

from django_ethereum_events.tasks import event_listener


class Command(BaseCommand):
    help = "Run the Ethereum event listener task once."

    def handle(self, *args, **options):
        self.stdout.write("Running listener...")
        event_listener()
        self.stdout.write("Listener terminated...")
