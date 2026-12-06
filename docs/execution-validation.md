# MandateGraph V2 — End-to-End Correspondence, Reliability & Execution Validation

- **Baseline commit:** `315cbaddd250a6470b59497f1695180a7399b2c5` (with subsequent integration hardening on working tree)
- **Toolchain recorded:**
  - `rustc 1.100.1 (20ddd0171 2026-11-25)`
  - `cargo-concordium 5.0.0`
  - `concordium-client 10.0.0`
  - Local v2 Wasm artifact: `contracts/mandate/mandate.wasm.v1` (87.35 kB with 8,764 B embedded schema; SHA-256 `459f60fc2eee939d79ba773e7dd6329d939c4a994a215c3ae6baa0c700c104c8`)
- **Historical v1 deployment preserved untouched:** Testnet contract `<13175, 0>`, module `68085a301436910f6ad3b969804b5c7b0e4c08f954d11541a66f4abef9f17749`, closed at `0 CCD`.

---

## 1. Local vs. Live Verification Status (No Fabricated Results)

| Completion Criterion (`next.md` §7.10) | Status | Exact Evidence / Blocker |
| :--- | :---: | :--- |
| 1. Authoritative deployment config binding network, contract, module, version, schema, block, roles | **Verified locally** | `backend/app/deployment.py::DeploymentConfig` + `verify_snapshot_matches_deployment` (`test_correspondence_and_recovery.py`). Blocks v1/v2 mixing, module mismatch, network_id mismatch, mainnet by default, and 29-byte alias collisions. |
| 2. Full on-chain transaction correspondence verification (`contract`, `entrypoint`, canonical `sender`, `amount`, `parameter_hex`, `transfers`, `events`, `block_time`) | **Verified locally + live v1 gRPC v2** | `indexer/src/main.rs::cmd_locate` live-tested against finalized v1 testnet tx `90ba244928488404c2f2767c730dd9179a1c3f0914cd6d6ead1aaae580bd5821` (block `51420147`, `25,000,000 microCCD` transfer + exact `parameter_hex` + `1,628 NRG`). `backend/app/blockchain/finality.py::verify_correspondence` rejects every single field mismatch. |
| 3. Single executable voucher path (simulated vouchers cannot enter execution) | **Verified locally** | `voucher_plan()` ALWAYS marks `preview_only=True, executable=False, mandate_id_source="simulated_fixture"`. Only `vouchers_from_snapshot()` (requiring `grpc-v2-indexer`, `version="v2"`, 64-hex `block`) produces `executable=True` vouchers; `assert_executable_voucher()` + `format_voucher_update_param()` guard signing/submission. |
| 4. Real commissioned worker service & independent evaluator verification | **Verified locally** | `backend/app/agents/repo_audit_service.py`: worker reads real files on disk (`contracts/mandate/src/*.rs` + `Cargo.lock`), computes real SHA-256 digests, line counts, and unsafe-block counts; evaluator independently re-reads disk and rejects any tampered file hash or receipt. |
| 5. Cryptographic 132-byte voucher with millisecond-precision deadline | **Verified locally in Wasm VM** | `invariants.rs::measure_v2_entrypoint_nrg_and_ms_deadline_voucher_economics` redeems a real Ed25519-signed 132-byte voucher (`network_id=2`, `.456` ms deadline) from the worker account via `host.check_account_signature`, matching Python `vouchers.py` bit-for-bit. |
| 6. Crash recovery & transaction idempotency without duplicate payments | **Verified locally** | `backend/app/blockchain/journal.py` (SQLite) + `executor.py`: interrupting after submission (`SUBMITTED_UNKNOWN`) resolves via `verify_finality(tx_hash)` on restart with **0** duplicate submissions; interrupting mid-submission before `tx_hash` (`SUBMITTING`) halts explicitly with `UncertainExecutionError`. |
| 7. Zero-placeholder stateful v2 deployment pipeline | **Verified in dry-run** | `contracts/mandate/deploy_v2.sh`: extracts real `CONTRACT_INDEX`, `MODULE_REF`, `INIT_BLOCK_HEIGHT`, `ROOT_ID`, `CHILD_ID`, `CLOSE_BLOCK_HEIGHT` via `mandate-indexer locate`; builds post-deployment 132-byte voucher from finalized snapshot; never silently falls back to direct `settle`. |
| 8. Live 4-account Concordium testnet v2 deployment & live voucher redemption | **BLOCKED (external prerequisite)** | Local `concordium-client config show` currently contains only **1** testnet account (`owner -> 3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg`). **3 additional distinct funded canonical testnet accounts** (`orchestrator`, `worker`, `evaluator`) + explicit operator authorization are required before running `deploy_v2.sh --execute`. |

---

## 2. Live gRPC v2 Transaction Correspondence Check (Deployed v1 Testnet)

Executed directly against `https://grpc.testnet.concordium.com:20000` via `./target/release/mandate-indexer locate --tx 90ba244928488404c2f2767c730dd9179a1c3f0914cd6d6ead1aaae580bd5821 --version v1`:

- **Status:** `finalized`
- **Block:** height `51420147`, hash `9cebac381f3008ec0c8e1dd16462803449fb82f10096f42a3dbd5398256a992c`, slot time `2026-11-28T20:49:05.830+00:00`
- **Contract / Entrypoint:** `<13175, 0>` · `settle` (`amount_micro_ccd = 0`)
- **Sender:** `3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg`
- **Measured on-chain energy & fee:** `1,628 NRG` (`13,837,292 microCCD` = `13.837292 CCD`, i.e. **`0.00849957 CCD / NRG`** at that testnet exchange rate)
- **Verified transfer:** `<13175, 0>` $\rightarrow$ `3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg`, `25,000,000 microCCD` (`25 CCD`)
- **Raw binary parameter (`parameter_hex`):** `02000000000000000100000040787d01000000001100...2200...` (exact little-endian `SettleParams { id: 2, operation: 1, cost: 25_000_000, receipt: [0x11, 0..], evidence: [0x22, 0..] }`).

---

## 3. Measured V2 Wasm Energy & Economic Reclamation Analysis

Measured directly in Concordium's Wasm smart-contract testing VM (`contracts/mandate/tests/invariants.rs::measure_v2_entrypoint_nrg_and_ms_deadline_voucher_economics`):

| V2 Entrypoint | Measured Wasm Energy (NRG) | Illustrative Testnet Fee @ `0.00850 CCD/NRG` |
| :--- | ---: | ---: |
| `createRoot` (100 CCD, `grace=5000ms`) | `1,316 NRG` | `11.19 CCD` |
| `delegate` (60 CCD child) | `1,643 NRG` | `13.97 CCD` |
| `settleWithVoucher` (132 B, ms deadline, Ed25519) | `2,242 NRG` | `19.06 CCD` |
| `revoke` (root) | `1,218 NRG` | `10.35 CCD` |
| `close` (child) | `1,435 NRG` | `12.20 CCD` |
| `close` (root, 75 CCD refund) | `1,489 NRG` | `12.66 CCD` |

### Technical Liveness vs. Economic Liveness for `MAX_OPEN_DESCENDANTS_PER_ROOT = 128`

- **Technical liveness:** Guaranteed. Every open tree drains in at most `129` `close` transactions (`128 * 1,435 + 1,489 = 185,169 NRG` total).
- **Fee comparison, not incentive compatibility:** At the historical testnet rate used above, creating `128` descendants costs `128 * 1,643 = 210,304 NRG` (`~1,787 CCD`) and closing that same shape costs `185,169 NRG` (`~1,574 CCD`). The attacker pays about `1.14` times the defender's modeled transaction fees in this one execution shape. That is not a proof that the attack is irrational. An attacker can value disruption, delay, or external compensation differently from the fee paid in CCD, and these local Wasm figures are not a demonstrated worst-case closure cost for every permitted tree.
- **What remains unproven:** local Wasm energy, total live transaction energy, the fee actually charged, worst-case reclamation cost, and the attacker's economic benefit are different quantities. No contract change is justified by the fee ratio alone.

---

## 4. Exact Prerequisites & Commands to Unblock Live 4-Account V2 Testnet Execution

1. **Create and fund 3 additional distinct canonical testnet accounts** (using Concordium Browser Wallet / Concordium Mobile Wallet on Testnet, exported and imported into `concordium-client`):
   ```sh
   concordium-client config account import <orchestrator.export> --name orchestrator
   concordium-client config account import <worker.export> --name worker
   concordium-client config account import <evaluator.export> --name evaluator
   ```
   Verify 4 distinct canonical accounts (each funded with testnet CCD for gas; `owner` needs `>= 700 CCD` for module deploy + 100 CCD root + fees):
   ```sh
   concordium-client config show
   ```
2. **Ensure `mandate-indexer` release binary is built:**
   ```sh
   (cd indexer && cargo build --release)
   ```
3. **Provide an external evaluator voucher signer command** (receiving `<voucher_request.json> <voucher_signatures.json>` and writing Concordium `AccountSignatures` JSON `{ "0": { "0": "<128-hex-ed25519-sig>" } }` over the exact 132 bytes in `voucher_request.json["signing_bytes_hex"]`, using the evaluator's credential key outside this repository).
4. **Run a verifiable build & dry-run first, then execute live on testnet:**
   ```sh
   # Dry-run first (submits nothing):
   ./contracts/mandate/deploy_v2.sh --verifiable \
     --owner owner --orchestrator orchestrator --worker worker --evaluator evaluator

   # Authorized live testnet execution (writes .deploy-v2/deployment.json and runs verify_v2.sh):
   ./contracts/mandate/deploy_v2.sh --execute --verifiable \
     --owner owner --orchestrator orchestrator --worker worker --evaluator evaluator \
     --voucher-signer-cmd "<path-to-external-evaluator-signer>"
   ```
5. **Point the backend at the resulting authoritative manifest (never mixing v1 and v2):**
   ```sh
   export MANDATEGRAPH_DEPLOYMENT_FILE="$PWD/contracts/mandate/.deploy-v2/deployment.json"
   ```

---

## 5. Execution-boundary guarantees (local experiments)

These experiments run against the journal and executor. They do not submit testnet transactions.

| Experiment | Result |
| :--- | :--- |
| Two processes both observe a missing idempotency key, then call `execute_call` | One submission. The other receives the finalized receipt or `UncertainExecutionError`. |
| Same key, different amount, sender, contract, or entrypoint | `IntentConflictError`. The finalized receipt is not returned. |
| Crash after the claim and before a transaction hash | Status stays `SUBMITTING`. Restart does not submit again. |
| Crash after the hash is stored | Restart resolves that hash. It does not broadcast a second transaction. |
| Stale claim token, or a second hash for a finalized row | `StaleJournalError`. Finalized rows are not rewritten. |
| Explicit `contract_index` different from the snapshot | `vouchers_from_snapshot` rejects it. |
| v2 snapshot missing module, network id, or contract address | Verification fails closed. |
| Worker artifact pinned to a git commit, then the worktree is edited | The evaluator still accepts the original artifact and rejects a substituted file hash. |

Live `execute=True` now requires a deployment manifest, a complete `IntendedTransaction`, and the journal. Dry runs stay non-executable. `deploy_v2.sh --execute` calls `app.blockchain.live_exec` for module deploy, init, and every contract update. `concordium-client` still signs and broadcasts in one process, so a crash after the node accepts a transaction and before this process stores the hash cannot be retried safely. That window stays `SUBMITTING` until an operator reconciles it from chain evidence.

The parameter digest for a live update is the schema-serialized parameter from `mandate-indexer encode`, not the JSON text. Module deployment records the Wasm artifact hash as the intent and the chain module reference from the finalized `module_deployed` effect.

**Still blocked:** this machine's Concordium client has one testnet account, `owner` (`3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg`). Live v2 still needs three more distinct funded accounts (`orchestrator`, `worker`, `evaluator`), an external evaluator signer, and explicit authorization. No testnet transaction was submitted for these experiments. CIS-8004 identity binding is not part of this execution-boundary fix.
