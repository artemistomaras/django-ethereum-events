from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.core.management import BaseCommand

from django_ethereum_events.models import Daemon

if TYPE_CHECKING:
    from django.core.management.base import CommandParser


class Command(BaseCommand):
    help = "Resets the internal ethereum block number counter."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "-b",
            "--block",
            nargs="?",
            const=0,
            type=int,
            action="store",
            dest="block",
            default=0,
            help="Block number to reset the counter to",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        block_number = options["block"]
        daemon = Daemon.get_solo()
        daemon.block_number = block_number
        daemon.last_error_block_number = 0
        daemon.save()

        self.stdout.write(
            self.style.SUCCESS(f"Internal block number counter reset to {block_number}.")
        )
