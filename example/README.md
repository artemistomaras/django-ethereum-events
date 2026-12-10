# Example Django Application

This directory contains a minimal Django project demonstrating `django-ethereum-events` with the `Echo` smart contract in `contracts/`.

## Local Usage

1. Start a local Ethereum JSON-RPC node in one terminal (for example, Foundry's `anvil` or `geth --dev --http`):

```bash
anvil
```

2. Install the package in editable mode from the repository root:

```bash
pip install -e .
```

3. Deploy the pre-compiled `Echo` contract (`example/contracts/build/Echo.json`) to the local node:

```bash
python3 -c '
import json
from pathlib import Path
from web3 import HTTPProvider, Web3

w3 = Web3(HTTPProvider("http://localhost:8545"))
artifact = json.loads(Path("example/contracts/build/Echo.json").read_text(encoding="utf-8"))
Echo = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
tx_hash = Echo.constructor().transact({"from": w3.eth.accounts[0]})
receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
print("Echo deployed at:", receipt.contractAddress)
'
```

On a fresh `anvil` instance, account #0 (`0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266`) deploys its first contract to `0x5FbDB2315678afecb367f032d93F642f64180aa3`, which matches the defaults in `example/settings.py`. If your node uses different addresses, pass `--address` / `--sender` to the commands below or set `ECHO_CONTRACT_ADDRESS` and `WALLET_ADDRESS`.

4. Apply Django migrations:

```bash
python3 example/manage.py migrate
```

5. Register the `LogEcho` smart contract event:

```bash
python3 example/manage.py register_events
```

6. Send an `echo` transaction:

```bash
python3 example/manage.py send_echo --message "hello"
```

7. Run the event listener and confirm that `LogEcho` is captured:

```bash
python3 example/manage.py run_listener
```

To reset the local daemon block cursor and failed event logs during development:

```bash
python3 example/manage.py clean_state
```

See [contracts/README.md](contracts/README.md) for instructions on recompiling `Echo.sol` if you modify the contract.
