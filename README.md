# MandateGraph

Verifiable authority, budget conservation, and execution provenance for recursive delegation on Concordium.

A mandate is a funded permission. An owner can delegate part of that budget to another account, and that account can only spend what the mandate allows. An evaluator signs a settlement voucher. The contract pays the worker, rejects overspending, evaluator substitution, and voucher replay, and refunds what was not spent. The live demonstration is Concordium testnet contract `<13269, 0>`.

## Documentation

- [Formal specification (v2)](docs/spec.md)
- [Independent Security Audit & Formal Verification Report](docs/audit.md)
- [End-to-End Correspondence, Reliability & Execution Validation](docs/execution-validation.md)
- [Protocol](docs/protocol.md)
- [Architecture](docs/architecture.md)
- [Threat model](docs/threat-model.md)
- [Testnet deployment](docs/deployment.md)
- [Public v2 evidence](evidence/v2/README.md)
- [Submission notes](docs/submission.md)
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
cargo run -- snapshot --contract 13269
cargo run -- replay --contract 13269 --from-height 51762740 --to-height 51763247
cargo run -- snapshot --contract 13175
cargo run -- replay --contract 13175 --from-height 51419754 --to-height 51420441
```

`locate` with no `--version` decodes protocol v2. A `<13175, 0>` transaction needs `--version v1`.

## Python reference model & backend

The Python reference model (`mandategraph.py`) mirrors the v2 protocol semantics (`settled`/`refunded`/`allocated` split, `totals()`, `MAX_DEPTH = 8`, `MAX_CHILDREN_PER_MANDATE = 32`, per-mandate evaluators, and two-phase revocation grace windows). It requires Python 3.10+ with no third-party dependencies:

```sh
python3 -m unittest discover -s tests -v
python3 demo.py
```

The FastAPI backend (`backend/`) reads `<13269, 0>` through `mandate-indexer` over gRPC v2. If that read fails, or `MANDATEGRAPH_SNAPSHOT=recorded` is set, it serves the recorded v2 tree and labels it as recorded evidence. Entrypoint preview uses `concordium-client contract invoke` against the selected deployment and does not submit. The backend verifies off-chain deliverable hashes from git objects, constructs canonical 132-byte v2 `SettlementVoucher` signing payloads (`backend/app/blockchain/vouchers.py`), and can bind workflow roles to accounts via `backend/accounts.local.json` (copy from `backend/accounts.example.json`):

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

The default API and dashboard read testnet contract `<13269, 0>`. It is the verifiable v2 deployment: 100 CCD funded, 60 CCD delegated to the worker, a 50 CCD overspend rejected with code `-18`, 25 CCD settled by `settleWithVoucher`, a replay rejected with `-25`, a close inside the grace window rejected with `-28`, and 75 CCD refunded. The contract balance is 0 CCD. Four distinct accounts signed the transactions. One identity created all four, so this is address separation, not four verified owners. None of those accounts owns a CIS-8004 agent on the testnet registry `<12802, 0>`.

The voucher redemption fee on that 25 CCD settlement was 23.540263 CCD, paid by the worker in addition to the settlement. At that fee, a small payment is mostly overhead. MandateGraph is aimed at higher-value delegated work, where the authorization record is worth the settlement cost. Batching and cheaper settlement are production research, not part of this deployment.

`<13175, 0>` remains the historical v1 contract, including its overspend code `-15`. Select it with `MANDATEGRAPH_DEPLOYMENT=v1`. Do not rerun `deploy.sh` or `deploy_v2.sh --execute`; each run funds or creates another contract. Verify the recorded instances with `contracts/mandate/verify_v2.sh`. Public identifiers are in [evidence/v2/README.md](evidence/v2/README.md).

If a live node read fails, the dashboard shows the recorded v2 tree and says it is not a fresh query. A snapshot whose module, contract, or network does not match the selected deployment is an error and is not replaced with that recording. The dashboard does not substitute the v1 contract. Set `MANDATEGRAPH_SNAPSHOT=recorded` to show the v2 tree on purpose, still labeled as recorded evidence.

## Limitations

The contract returned the unspent 75 CCD, and the balance is 0. That is technical reclaimability. The worker also paid a 23.540263 CCD transaction fee to receive the 25 CCD payment, so about 1.46 CCD of that payment remained after the fee. Returning the unspent budget does not refund the fee. At this cost, the deployment fits higher-value delegated work. Batching is production research and is not in this release.

The live tree is one child under one root. Deeper delegation is covered by the contract tests, the model checker, and the offline repository-inspection commission. It was not the tree that ran on this instance. A second on-chain tree was not submitted: this checkout has no configured Concordium signing account.

CIS-8004 is an application check against registry `<12802, 0>`. These four accounts are not registered, and one identity created all four. The mandate contract does not enforce the registry. `MANDATEGRAPH_REQUIRE_REGISTRY=1` refuses a live `delegate` or `createRoot` before the journal claims submission. The default is off.

The original settlement artifact is `evidence/v2/historical-deliverable.json`. Its canonical SHA-256 is the voucher evidence `9acd5510a16e777288e1103726ee8e5c966d325d9b214b1fd0c264bf6f9ac224`. The dashboard's git audit of the current commit is a different task and does not replace that evidence.

Official Concordium docs: [Smart Contracts Quick Start](https://docs.concordium.com/en/mainnet/docs/smart-contracts/guides/quick-start.html) and [Agent Registry](https://docs.concordium.com/en/mainnet/technical-reference/agent-registry/index.html). Never use mainnet addresses on testnet.
