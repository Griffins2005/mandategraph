# MandateGraph

Verifiable authority, budget conservation, and execution provenance for recursive delegation on Concordium.

## Documentation

- [Formal specification (v2)](docs/spec.md)
- [Independent Security Audit & Formal Verification Report](docs/audit.md)
- [End-to-End Correspondence, Reliability & Execution Validation](docs/execution-validation.md)
- [Protocol](docs/protocol.md)
- [Architecture](docs/architecture.md)
- [Threat model](docs/threat-model.md)
- [Testnet deployment (v1 snapshot)](docs/deployment.md)
- [Demo path](docs/demo.md)

## Smart contract (`contracts/mandate`)

The v2 Rust contract enforces:
- **Exact accounting:** separate `settled`, `refunded`, and `allocated` fields plus global `getTotals()` so `contract_balance == total_funded - total_settled - total_refunded` holds after every mutation.
- **Anti-griefing bounds:** `MAX_DEPTH = 8`, `MAX_CHILDREN_PER_MANDATE = 32`, `MAX_OPEN_DESCENDANTS_PER_ROOT = 128`, `MIN_MANDATE_BUDGET = 1_000` microCCD, and `MAX_CLAIM_GRACE_MS = 86_400_000` (24h).
- **Concordium account alias canonicalization:** allowlist entries and actor/evaluator checks canonicalize Concordium's $2^{24}$ account aliases (`get_alias(0)` / `is_alias`), paired with full Base58Check validation off-chain.
- **Two-phase revocation:** `revoke` halts new delegation immediately while honoring a bounded `claim_grace_ms` settlement window so issuers cannot front-run revocation against earned work.
- **Cryptographic settlement vouchers:** per-mandate evaluators can sign domain- and network-separated 132-byte `SettlementVoucher` payloads off-chain (`network_id` + `contract` + `mandate_id` + ...); mandate holders submit `settleWithVoucher` and pay their own gas, verified natively on-chain via `host.check_account_signature`.
- **Self-describing events & views:** embedded `event = "Event"` schema plus `getMandate`, `isAgent`, `isReceiptUsed`, and `getTotals`.

- **23 Wasm invariant/exploit/NRG/golden-voucher/event-replay tests**, the **160-trace stateful differential Wasm fuzzer**, the **448,401-state bounded exhaustive BFS model checker** (`audit/model_check.py`), and **8/8 security mutation testing** (`audit/mutate_contract.py`):

```sh
cd contracts/mandate
cargo clippy --all-targets -- -D warnings
cargo concordium test --out mandate.wasm.v1
cd ../..
python3 audit/model_check.py
python3 audit/mutate_contract.py
```

## Raw gRPC v2 event indexer & verifier (`indexer/`)

`mandate-indexer` connects directly to Concordium's gRPC v2 endpoint via `concordium-rust-sdk` (no `concordium-client` subprocess, no `schema.bin`, no CLI text scraping). It auto-detects v1 vs v2 instances, decodes binary `ContractEvent` and view bytes, dynamically discovers all init/update/rejected-receive transactions across a finalized block range with zero hardcoded hashes, folds the complete mandate DAG purely from events, and reconciles bit-for-bit against on-chain views:

```sh
cd indexer
cargo clippy --all-targets -- -D warnings
cargo test
cargo run -- snapshot --contract 13175
cargo run -- replay --contract 13175 --from-height 51419754 --to-height 51420441
cargo run -- snapshot --contract 13269
cargo run -- replay --contract 13269 --from-height 51762740 --to-height 51763247
```

## Python reference model & backend

The Python reference model (`mandategraph.py`) mirrors the v2 protocol semantics (`settled`/`refunded`/`allocated` split, `totals()`, `MAX_DEPTH = 8`, `MAX_CHILDREN_PER_MANDATE = 32`, per-mandate evaluators, and two-phase revocation grace windows). It requires Python 3.10+ with no third-party dependencies:

```sh
python3 -m unittest discover -s tests -v
python3 demo.py
```

The FastAPI backend (`backend/`) reads the deployed testnet contract pinned to a finalized block through `mandate-indexer` over gRPC v2 (with automatic fallback to `concordium-client`), simulates entrypoints via `concordium-client contract invoke`, verifies off-chain deliverable hashes, constructs canonical 132-byte v2 `SettlementVoucher` signing payloads (`backend/app/blockchain/vouchers.py`), and binds workflow roles to real accounts via `backend/accounts.local.json` (copy from `backend/accounts.example.json`):

```sh
cd backend
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/uvicorn app.main:app --port 8000
```

## Frontend dashboard

```sh
cd frontend
npm install
npx tsc --noEmit
npm run dev
```

## Testnet deployment status

The default API and this dashboard read testnet contract `<13175, 0>` (`docs/deployment.md`), the closed v1 deployment: 100 CCD funded, 60 CCD delegated, 50 CCD overspend rejected with code `-15`, 25 CCD settled, 75 CCD refunded, `0 CCD` remaining. One account held every role. Do not rerun `deploy.sh`; it funds a new root. The verifiable v2 instance is `<13269, 0>`, also closed at `0 CCD`, with overspend code `-18`. `contracts/mandate/deploy_v2.sh` is dry-run by default, and `--execute` submits a new deployment. Verify either instance with `contracts/mandate/verify_v2.sh`. Set `MANDATEGRAPH_DEPLOYMENT_FILE` to the v2 manifest before expecting the API to read `<13269, 0>`.

Official Concordium docs: [Smart Contracts Quick Start](https://docs.concordium.com/en/mainnet/docs/smart-contracts/guides/quick-start.html) and [Agent Registry](https://docs.concordium.com/en/mainnet/technical-reference/agent-registry/index.html). Never use mainnet addresses on testnet.
