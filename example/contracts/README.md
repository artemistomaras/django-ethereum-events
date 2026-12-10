# Example Echo Contract

This directory contains the example `Echo` Solidity smart contract (`contracts/Echo.sol`) and its pre-compiled build artifact (`build/Echo.json`) used by the Django example application.

The pre-compiled `build/Echo.json` artifact is checked into the repository, so you do not need a Solidity compiler unless you modify `contracts/Echo.sol`.

## Compiling `Echo.sol`

Run the commands below from the `example/contracts/` directory.

### Using `py-solc-x` (via `uv`)

```bash
uv run --no-project --with py-solc-x python -c '
import json
from pathlib import Path
import solcx

solcx.install_solc("0.8.28")
solcx.set_solc_version("0.8.28")
solc_version = str(solcx.get_solc_version(with_commit_hash=True))
source = Path("contracts/Echo.sol").read_text(encoding="utf-8")

compiled = solcx.compile_standard(
    {
        "language": "Solidity",
        "sources": {"Echo.sol": {"content": source}},
        "settings": {
            "optimizer": {"enabled": True, "runs": 200},
            "outputSelection": {"*": {"*": ["abi", "evm.bytecode.object"]}},
        },
    },
    solc_version="0.8.28",
)

contract_data = compiled["contracts"]["Echo.sol"]["Echo"]
artifact = {
    "contractName": "Echo",
    "abi": contract_data["abi"],
    "bytecode": "0x" + contract_data["evm"]["bytecode"]["object"],
    "compiler": {"name": "solc", "version": solc_version},
}
Path("build/Echo.json").write_text(json.dumps(artifact, indent=2) + "\n", encoding="utf-8")
'
```

### Using `solc` directly

If you have the Solidity compiler (`solc`) installed locally, you can inspect or compile the contract directly:

```bash
solc --optimize --optimize-runs 200 --combined-json abi,bin contracts/Echo.sol
```

## Deploying to a Local Node

1. Start a local Ethereum node such as Foundry's `anvil` (listens on `http://127.0.0.1:8545` by default):

```bash
anvil
```

2. Deploy `build/Echo.json` using `web3.py` (with `anvil`'s default unlocked account #0, `0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266`):

```bash
python3 -c '
import json
from pathlib import Path
from web3 import HTTPProvider, Web3

w3 = Web3(HTTPProvider("http://localhost:8545"))
artifact = json.loads(Path("build/Echo.json").read_text(encoding="utf-8"))
Echo = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
tx_hash = Echo.constructor().transact({"from": w3.eth.accounts[0]})
receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
print("Echo deployed at:", receipt.contractAddress)
'
```

On a fresh `anvil` instance, the first contract deployed by account #0 receives address `0x5FbDB2315678afecb367f032d93F642f64180aa3`, which matches the default `ECHO_CONTRACT_ADDRESS` in `example/settings.py`.
