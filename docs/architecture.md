# Architecture

Financial enforcement lives in the Concordium smart contract (`contracts/mandate`). Off-chain components read contract state, simulate calls without submitting, verify deliverable hashes, and prepare signable parameters.

```text
Formal Specification (docs/spec.md)
        │
        ▼
Concordium Wasm Contract (contracts/mandate, v2)
  - Separate settled / refunded / allocated + global Totals (with network_id)
  - Bounded depth (8), direct fan-out (32), subtree fan-out (128), min budget (1,000 microCCD)
  - Concordium 29-byte account alias canonicalization (get_alias(0) / is_alias)
  - Two-phase revoke with bounded claim_grace_ms
  - Direct settle + check_account_signature settleWithVoucher (132 B domain+network-bound payload)
  - Embedded event = "Event" schema + isAgent / isReceiptUsed / getTotals views
        │
        ├── Verified by:
        │     - contracts/mandate/tests/invariants.rs (23 Wasm invariant/exploit/NRG/voucher tests)
        │     - contracts/mandate/tests/stateful_fuzz.rs (160-trace differential Wasm fuzzer)
        │     - audit/model_check.py (448,401-state bounded exhaustive BFS + liveness proofs)
        │     - audit/mutate_contract.py (8/8 Wasm security mutants killed)
        │     - .github/workflows/ci.yml
        │
        └── Deployed testnet instances
              v2 contract 13269,0 (default, closed, 0 CCD, four accounts, verifiable module)
              v1 contract 13175,0 (historical, closed, 0 CCD, one account, overspend code -15)
                │
                ├── Raw gRPC v2 Event Indexer & Verifier (indexer/)
                │     - Direct TLS gRPC v2 via concordium-rust-sdk (no concordium-client)
                │     - Binary MandateV1/V2, TotalsV2, and EventV1/V2 decoding
                │     - Dynamic block-range indexing (init, updates, rejected receives)
                │     - Event-sourced DAG fold reconciled bit-for-bit against on-chain views
                │
                │  app.chain reads mandate-indexer
                │  transport failure: labeled recorded v2 tree
                │  metadata mismatch: error, not a fallback
                ▼
        frontend dev server (:5173)         FastAPI (:8000)
          /api/graph   (app.chain)          GET  /contract /transactions /mandates
          /api/story   (app.story)          GET  /verify /evidence /story /identity /attacks
          /api/identity (app.identity.registry)
          /api/preview (app.blockchain.simulate)  POST /allocate /authorize /workflow
          /api/workflow (app.agents.orchestrator) POST /register /roots /delegations
          /api/evidence /api/allocate /api/attacks     /settlements /revocations /closures
                │
                ▼
        React Flow Dashboard
          live graph (gRPC v2 indexer provenance + version), allocation sandbox,
          workflow bindings + unsigned v2 SettlementVoucher payloads, contract simulations
```

## Source-of-truth boundaries

- **On-chain contract (`contracts/mandate`):** Sole financial authority. All tests in `contracts/mandate/tests/` execute directly against the compiled `mandate.wasm.v1` module in `concordium-smart-contract-testing`.
- **gRPC v2 event indexer & verifier (`indexer/` + `backend/app/blockchain/indexer.py`):** Standalone Rust binary (`mandate-indexer`) using `concordium-rust-sdk` directly over TLS gRPC v2. Supports `snapshot` (pinned finalized state via `GetInstanceInfo` + `InvokeInstance`), `locate` (transaction block height and decoded binary events), and `replay` (dynamic block-range indexing with zero hardcoded hashes, discovering successful events and rejected receives alike, then folding and reconciling 100% against on-chain views). Auto-detects v1 vs v2 instances via `mandate.getTotals`. A command with no `--contract` reads `<13269, 0>`. `locate` with no `--version` decodes protocol v2; a `<13175, 0>` transaction needs `--version v1`. `backend/app/chain.py` reads through `mandate-indexer` when the binary is built. A transport failure shows the recorded v2 tree and says it is not a fresh query. A snapshot whose module, contract, or network does not match the selected deployment is an error and is not replaced with that recording. Neither path substitutes `<13175, 0>`. `MANDATEGRAPH_SNAPSHOT=recorded` selects the v2 recording directly and is valid only for `<13269, 0>`. The `concordium-client` path remains for entrypoint simulation and uses the selected deployment's schema.
- **v2 voucher encoder, correspondence verifier & crash-safe executor (`backend/app/blockchain/{vouchers,transactions,executor,finality,journal}.py`, `backend/app/deployment.py`):** One authoritative `DeploymentConfig` binds network, contract, module reference, protocol version, schema, deployment block, and distinct canonical roles so v1 and v2 state cannot be mixed. `vouchers_from_snapshot()` is the sole executable 132-byte `SettlementVoucher` path (`voucher_plan()` is strictly non-executable preview). `execute_call()` defaults to dry-run, persists execution state in a SQLite `ExecutionJournal` (resolving interrupted submissions via `verify_finality()` without duplicate payments and halting explicitly on `UncertainExecutionError`), and asserts full on-chain transaction correspondence (`verify_correspondence()`) against raw gRPC v2 `mandate-indexer locate` output. The worker audit reads git objects at a pinned commit in `backend/app/agents/repo_audit_service.py`. The recovered settlement artifact in `evidence/v2/historical-deliverable.json` is the voucher evidence. A later git audit is a separate task. `backend/app/agents/commission.py` runs an inspect or subcontract objective offline and does not submit it. `MANDATEGRAPH_REQUIRE_REGISTRY=1` refuses a live `delegate` or `createRoot` before the journal claims it.
- **Reference model (`mandategraph.py`):** In-memory Python v2 ledger mirroring the contract's accounting (`settled`, `refunded`, `allocated`, `totals()`), fan-out and depth bounds, per-mandate evaluators, and two-phase revocation grace window for local workflow execution and offline tests. Actors are role strings (`role:*`), not cryptographic keys.
- **Dashboard simulations (`frontend/server/preview.mjs` -> `backend/app/blockchain/simulate.py`):** Calls `concordium-client contract invoke` pinned to the last finalized block. Nothing is submitted.
- **Account bindings (`backend/app/blockchain/accounts.py`):** Maps workflow roles to real Concordium accounts via `backend/accounts.local.json` (gitignored) or `MANDATEGRAPH_ACCOUNT_*` environment variables. Prepared calls stop at `awaiting_signature` and never read private keys or submit transactions.

## Deployed testnet note

Contract `<13269, 0>` is the verifiable v2 deployment and the default the API and dashboard read. It is closed at `0 CCD`. Contract `13175,0` in [deployment.md](deployment.md) is the closed v1 deployment where one account (`3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg`) acted as owner, evaluator, and holder. It holds `0 CCD`. `MANDATEGRAPH_DEPLOYMENT=v1` selects that historical instance. The two instances are not interchangeable.
