# MandateGraph V2 — End-to-End Correspondence, Reliability & Execution Validation

- **Baseline commit:** `315cbaddd250a6470b59497f1695180a7399b2c5`. Public `main` is `32ef24f8f80107085b9397f7c8abe64fe6e643f0`. The recovered settlement artifact and the offline commission path are in this checkout.
- **Toolchain recorded:**
  - `rustc 1.100.1 (20ddd0171 2026-11-25)`
  - `cargo-concordium 5.0.0`
  - `concordium-client 10.0.0`
- **Verifiable v2 artifact:** module `bef440e55c7aade446b1e16a884b917b56db36041e4acc115da77f3c0c22d598` (82.968 kB). Built with `cargo concordium build --verifiable` in image `concordium/verifiable-sc-wasm32v1:1`. Source archive `b71480294b74a5c1aef8bef6cdd71f9c02efa2c97a09468c9f8a9a3c649db33a`. Git HEAD at build time `4d28108143dafe2d8294fd7ce52bbd17cb4c903f`.
- **Historical v1 deployment preserved untouched:** Testnet contract `<13175, 0>`, module `68085a301436910f6ad3b969804b5c7b0e4c08f954d11541a66f4abef9f17749`, closed at `0 CCD`.

---

## 1. Local vs. Live Verification Status (No Fabricated Results)

| Completion Criterion (`next.md` §7.10) | Status | Exact Evidence / Blocker |
| :--- | :---: | :--- |
| 1. Authoritative deployment config binding network, contract, module, version, schema, block, roles | **Verified locally** | `backend/app/deployment.py::DeploymentConfig` + `verify_snapshot_matches_deployment` (`test_correspondence_and_recovery.py`). Blocks v1/v2 mixing, module mismatch, network_id mismatch, mainnet by default, and 29-byte alias collisions. |
| 2. Full on-chain transaction correspondence verification (`contract`, `entrypoint`, canonical `sender`, `amount`, `parameter_hex`, `transfers`, `events`, `block_time`) | **Verified locally + live v1 gRPC v2** | `indexer/src/main.rs::cmd_locate` live-tested against finalized v1 testnet tx `90ba244928488404c2f2767c730dd9179a1c3f0914cd6d6ead1aaae580bd5821` (block `51420147`, `25,000,000 microCCD` transfer + exact `parameter_hex` + `1,628 NRG`). `backend/app/blockchain/finality.py::verify_correspondence` rejects every single field mismatch. |
| 3. Single executable voucher path (simulated vouchers cannot enter execution) | **Verified locally** | `voucher_plan()` ALWAYS marks `preview_only=True, executable=False, mandate_id_source="simulated_fixture"`. Only `vouchers_from_snapshot()` (requiring `grpc-v2-indexer`, `version="v2"`, 64-hex `block`) produces `executable=True` vouchers; `assert_executable_voucher()` + `format_voucher_update_param()` guard signing/submission. |
| 4. Real commissioned worker service & independent evaluator verification | **Verified locally** | `backend/app/agents/repo_audit_service.py` reads git objects at a pinned commit, not the mutable working tree. The evaluator re-reads those objects with `git cat-file`. The original settlement artifact in `evidence/v2/historical-deliverable.json` hashes to voucher evidence `9acd5510a16e777288e1103726ee8e5c966d325d9b214b1fd0c264bf6f9ac224`. A git audit of a later commit, including the digest in `evidence/v2/story.json`, is a different task and is not that evidence. |
| 5. Cryptographic 132-byte voucher with millisecond-precision deadline | **Verified locally in Wasm VM** | `invariants.rs::measure_v2_entrypoint_nrg_and_ms_deadline_voucher_economics` redeems a real Ed25519-signed 132-byte voucher (`network_id=2`, `.456` ms deadline) from the worker account via `host.check_account_signature`, matching Python `vouchers.py` bit-for-bit. |
| 6. Crash recovery & transaction idempotency without duplicate payments | **Verified locally** | `backend/app/blockchain/journal.py` (SQLite) + `executor.py`: interrupting after submission (`SUBMITTED_UNKNOWN`) resolves via `verify_finality(tx_hash)` on restart with **0** duplicate submissions; interrupting mid-submission before `tx_hash` (`SUBMITTING`) halts explicitly with `UncertainExecutionError`. |
| 7. Stateful v2 deployment pipeline | **Used on testnet** | `contracts/mandate/deploy_v2.sh` deployed `<13269, 0>`, extracted the contract index, module reference, mandate ids, and close height from `mandate-indexer`, and settled with a 132-byte voucher. It does not fall back to direct `settle`. Dry-run remains the default. |
| 8. Live 4-account Concordium testnet v2 deployment & live voucher redemption | **Verified on testnet** | Verifiable module `bef440e55c7aade446b1e16a884b917b56db36041e4acc115da77f3c0c22d598` initialized as `<13269, 0>` at block `51762740`. Four distinct accounts. Worker redeemed a 132-byte evaluator voucher (`5c5a9f618e45abf01d42580388a4d34290a26d0b503ad0a4c2fb9ad962b9ea1d`, `via_voucher: true`). Replay rejected with `-25`. `mandate-indexer` replay `51762740..=51763247` returned `"reconciled": true` and contract balance `0`. v1 `<13175, 0>` was not modified. |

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

The same entrypoints on testnet contract `<13269, 0>` metered 10 NRG below those Wasm figures, at a live rate of `10,546.712` microCCD per NRG (`0.010547 CCD/NRG`), not the older `0.00850` rate:

| V2 Entrypoint | Live NRG | Live fee |
| :--- | ---: | ---: |
| `createRoot` | `1,306` | `13.774007 CCD` |
| `delegate` | `1,633` | `17.222782 CCD` |
| `settleWithVoucher` | `2,232` | `23.540263 CCD` |
| `revoke` | `1,208` | `12.740429 CCD` |
| `close` (child) | `1,425` | `15.029066 CCD` |
| `close` (root) | `1,479` | `15.598588 CCD` |

### Technical Liveness vs. Economic Liveness for `MAX_OPEN_DESCENDANTS_PER_ROOT = 128`

- **Technical liveness:** Guaranteed. Every open tree drains in at most `129` `close` transactions (`128 * 1,435 + 1,489 = 185,169 NRG` total).
- **Fee comparison, not incentive compatibility:** At the historical testnet rate used above, creating `128` descendants costs `128 * 1,643 = 210,304 NRG` (`~1,787 CCD`) and closing that same shape costs `185,169 NRG` (`~1,574 CCD`). The attacker pays about `1.14` times the defender's modeled transaction fees in this one execution shape. That is not a proof that the attack is irrational. An attacker can value disruption, delay, or external compensation differently from the fee paid in CCD, and these local Wasm figures are not a demonstrated worst-case closure cost for every permitted tree.
- **What remains unproven:** local Wasm energy, total live transaction energy, the fee actually charged, worst-case reclamation cost, and the attacker's economic benefit are different quantities. No contract change is justified by the fee ratio alone.

---

## 4. Repeating the live v2 deployment

The run in section 6 already produced `<13269, 0>`. These commands create another contract. Do that only with a new authorization. `--execute` without `MANDATEGRAPH_SKIP_BUILD=1` rebuilds the module; a rebuild changes the artifact hash and will not resume the existing journal.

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

The live run is recorded in section 6. `deploy_v2.sh` now encodes `Option` as `{ "None": [] }` or `{ "Some": [address] }`, encodes `AccountSignatures` as the schema map of `Ed25519` hex strings, and expects the v2 reject codes (`Unauthorized` `-4`, `BudgetExceeded` `-18`, `DuplicateReceipt` `-25`, `NotClosable` `-28`). Those codes follow the enum order in `contracts/mandate/src/errors.rs`. The v1 overspend on `<13175, 0>` remains code `-15`. A rerun reuses the finalized root expiry so it does not bind a new intent to an already finalized step. CIS-8004 identity binding is not part of this deployment.

---

## 6. Live v2 proof, testnet contract `<13269, 0>`

Roles are four distinct testnet accounts from one identity. Addresses are distinct; this is not a check that four different people hold the keys.

| Step | Transaction | Outcome |
| :--- | :--- | :--- |
| Module deploy | `b0ecca08fe83c7241e3884446b117771061b5b1c1d510ae28ea730413944fa16` | module `bef440e55c7aade446b1e16a884b917b56db36041e4acc115da77f3c0c22d598` |
| Init | `30270d3a3d9cde071c654fc03a3780b3b964da6d69f9fba1a8411d6e76e44031` | `<13269, 0>` at height `51762740` |
| Register orchestrator | `773dd39bf91b13451d5a69cb12b9b23420c96cc92cd9a5f1ce3d583e2b116b93` | accepted |
| Register worker | `bc43f97ca2a3faee7a425ca0035ff4ba9cc859106aab2ee0353b66ce6ea8d43a` | accepted |
| `createRoot` 100 CCD | `e0e4f23182c83217f1bedb820198a4cd4965da90fd831cd600b9e5b101102224` | mandate 1, holder orchestrator |
| `delegate` 60 CCD | `c25d4c12f944033e340aecbdbdcb52d1cf6c20fd4e59aa4aeb9e84b4a6adcbe4` | mandate 2, holder worker |
| 50 CCD overspend | `c738d8528312696f201841a2b6e9e9009c74fb7d3c6dcc102b0f1568150ccf14` | rejected `-18` |
| Evaluator substitution | `4c23d84addf7241efa2dbd1af9b1ee4c572dadcb64e6a60201b559d38e22f7ac` | rejected `-4` |
| `settleWithVoucher` 25 CCD | `5c5a9f618e45abf01d42580388a4d34290a26d0b503ad0a4c2fb9ad962b9ea1d` | `via_voucher: true` |
| Voucher replay | `39f675ebe8e598b6e7470e63bcea711a8065220d031c59b1992ec14ea4775d8c` | rejected `-25` |
| `revoke` root | `4d4ff7b7f722d3e3a66543d86e54da8ea1a80f5aff87d3112fa1b21d8b83addf` | accepted |
| `close` inside grace | `2c95ac0be229786988a4bc98548cd321485910bfbb70ca6d45a7510f8c326f83` | rejected `-28` |
| `close` child | `b8784ffa772dac441a5390998213bd385edee083e4367ddaa96e05aa4f437672` | released 35 CCD to the parent |
| `close` root | `e953c477098c53785b940c9e0f12dec94e65bed8685642d6068aa72d586d6989` | refunded 75 CCD to owner |

Final totals: funded `100000000`, settled `25000000`, refunded `75000000`, on-chain balance `0`. Replay from `51762740` to `51763247` reconciled at block `1f9ac0068badfa9d1f9706f317e837785a5f73b5857d75f9b9a9841193e06a87` with no mismatches.

A closed child still stores its pre-close remainder in `budget - settled - refunded - allocated`. Settlement is already impossible because `closed` is set. The indexer now reports that mandate's spendable `available` as `0`.
