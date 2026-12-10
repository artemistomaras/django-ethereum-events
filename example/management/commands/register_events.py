import json
from pathlib import Path

from django.conf import settings
from django.core.management import BaseCommand
from web3 import Web3

from django_ethereum_events.chainevents import AbstractEventReceiver
from django_ethereum_events.models import MonitoredEvent

ECHO_ARTIFACT_PATH = (
    Path(__file__).resolve().parents[2] / "contracts" / "build" / "Echo.json"
)
RECEIVER = "example.management.commands.register_events.TestReceiver"


def load_echo_artifact():
    with ECHO_ARTIFACT_PATH.open(encoding="utf-8") as artifact_file:
        return json.load(artifact_file)


class TestReceiver(AbstractEventReceiver):
    def save(self, decoded_event):
        print(f"Received event: {decoded_event}")


class Command(BaseCommand):
    help = "Register the Echo contract LogEcho event for monitoring."

    def add_arguments(self, parser):
        parser.add_argument(
            "--address",
            default=None,
            help=(
                "Deployed Echo contract address "
                "(defaults to settings.ECHO_CONTRACT_ADDRESS)."
            ),
        )

    def handle(self, *args, **options):
        raw_address = options["address"] or settings.ECHO_CONTRACT_ADDRESS
        contract_address = Web3.to_checksum_address(raw_address)
        echo_abi = load_echo_artifact()["abi"]

        monitored_events = MonitoredEvent.objects.all()
        default_events = [
            ("LogEcho", contract_address, echo_abi, RECEIVER),
        ]

        for event_name, address, abi, receiver in default_events:
            if not monitored_events.filter(
                name=event_name, contract_address__iexact=address
            ).exists():
                self.stdout.write(
                    f"Creating monitor for event {event_name} at {address}"
                )
                MonitoredEvent.objects.register_event(
                    event_name, address, abi, receiver
                )

        self.stdout.write(self.style.SUCCESS("Events are up to date"))
