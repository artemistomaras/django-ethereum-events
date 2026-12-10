from django.conf import settings
from django.core.management import BaseCommand
from web3 import HTTPProvider, Web3

from example.management.commands.register_events import load_echo_artifact


class Command(BaseCommand):
    help = "Send an echo transaction to the deployed Echo contract."

    def add_arguments(self, parser):
        parser.add_argument(
            "--address",
            default=None,
            help=(
                "Deployed Echo contract address "
                "(defaults to settings.ECHO_CONTRACT_ADDRESS)."
            ),
        )
        parser.add_argument(
            "--sender",
            default=None,
            help=(
                "Sender wallet address "
                "(defaults to settings.WALLET_ADDRESS)."
            ),
        )
        parser.add_argument(
            "--message",
            default="hello",
            help='Message string to emit in LogEcho (default: "hello").',
        )

    def handle(self, *args, **options):
        contract_address = Web3.to_checksum_address(
            options["address"] or settings.ECHO_CONTRACT_ADDRESS
        )
        sender_address = Web3.to_checksum_address(
            options["sender"] or settings.WALLET_ADDRESS
        )
        message = options["message"]

        echo_abi = load_echo_artifact()["abi"]
        web3 = Web3(HTTPProvider(settings.ETHEREUM_NODE_URI))
        echo_contract = web3.eth.contract(address=contract_address, abi=echo_abi)

        txn_hash = echo_contract.functions.echo(message).transact(
            {"from": sender_address}
        )
        self.stdout.write(f"Received txn_hash={txn_hash.to_0x_hex()} ...")
        self.stdout.write("Waiting for transaction receipt...")
        txn_receipt = web3.eth.wait_for_transaction_receipt(txn_hash)
        self.stdout.write(f"Received transaction receipt: {txn_receipt}")
