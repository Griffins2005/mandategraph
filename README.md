# MandateGraph

Verifiable authority, budget conservation, and execution provenance for recursive delegation. The reference model, the Concordium contract, the API, and the graph are described in `docs/`.

- [Protocol](docs/protocol.md)
- [Architecture](docs/architecture.md)
- [Threat model](docs/threat-model.md)
- [Testnet deployment](docs/deployment.md)
- [Demo path](docs/demo.md)

The Python reference model needs Python 3.10 or newer and has no third-party dependencies.

```sh
python3 -m unittest discover -s tests -v
python3 demo.py
```

The Concordium contract is in `contracts/mandate`. Root budgets are the CCD sent at creation. A child mandate reserves part of its parent and does not increase the contract balance. Tests run against the Wasm module:

```sh
cd contracts/mandate
cargo concordium test --out mandate.wasm.v1
```

Testnet deployment uses the public node `grpc.testnet.concordium.com:20000`. Import a wallet export, then run the proof from `contracts/mandate`:

```sh
concordium-client config account import <file.export> --name owner
./deploy.sh owner
./settle.sh owner
./refund.sh owner
```

The execution graph reads that contract through the local client:

```sh
cd frontend
npm install
npm run dev
```

The backend re-reads the same contract, checks the settlement evidence, and refuses a new payment once a mandate is closed:

```sh
cd backend
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/uvicorn app.main:app --port 8000
```

## Invariants
For every node, spent + allocated <= budget. Each child consumes its entire budget from its parent exactly once; descendants spend within that allocation, not an additional root budget. Child scope and expiry cannot exceed the parent's. All ancestors must remain active. Only the holder can delegate or request settlement; delegation must be enabled. Receipt IDs are unique within this ledger. Amounts are integer microCCD (1 CCD = 1,000,000 microCCD).

## Limitations / threat model
The Python module is an in-memory single-process reference model. Actor strings and evaluator strings there are trusted test fixtures, not authentication. It does not transfer funds or persist state.

The Rust contract authenticates the sender account, holds real CCD, and rolls state back when a call rejects. It still does not check CIS-8004 registry tokens. Agents are an allowlist the instance owner maintains. Settlement is authorized because the configured evaluator account is the sender, not because a separate signature was checked. Evidence is stored as a 32-byte hash and is not recomputed. Rejected calls are not logged. Testnet contract 13175,0 is closed and holds 0 CCD. The deployment record is in `docs/deployment.md`.

## Phase 2: Concordium contract acceptance criteria
- Fund each root with actual testnet CCD; authenticate sender using chain context.
- Store mandate parent, holder, scope bitmask, budget, allocated, spent, expiry and revocation.
- Validate ancestry with a bounded maximum depth; use checked integer arithmetic.
- Implement atomic delegation and payout, signed or sender-authenticated evaluator approvals bound to exact mandate, amount, operation, evidence and nonce.
- Resolve cancellation/refund and already-earned payment rights explicitly; prevent reentrancy and replay; test failed transfers and rollback.
- Bind agent registry token ownership and authorized execution account; define behavior on transfers and revocation. Verify identity claims separately when required.
- Emit events for successful transitions; keep rejected attempts in a separate authenticated off-chain observability log.
- Deploy to testnet, record contract address and successful transaction hashes; verify through explorer.
- Add API and React Flow dashboard only after contract invariants pass.

Official docs: https://docs.concordium.com/en/mainnet/docs/smart-contracts/guides/quick-start.html and https://docs.concordium.com/en/mainnet/technical-reference/agent-registry/index.html . Do not use mainnet addresses on testnet.
