# MandateGraph Independent Protocol Security Audit

- **Audited baseline commit:** `71a890688dd37aa6000140bfc934dbe01c28eeed`
- **Scope:** On-chain Concordium Wasm smart contract (`contracts/mandate`), standalone gRPC v2 event indexer (`indexer/`), Python reference ledger (`mandategraph.py`), backend application boundary (`backend/`), deployment scripts (`contracts/mandate/deploy_v2.sh`), historical testnet instance `<13175, 0>`, and verifiable v2 testnet instance `<13269, 0>`.
- **Central question:** *Can an adversarial network of independently controlled agents violate MandateGraph's promised financial, authorization, or settlement guarantees through any reachable sequence of valid or invalid operations?*

---

## 1. Executive Verdict

At baseline commit `71a89068`, **yes**—adversarial analysis uncovered **5 confirmed defects / counterexamples** (3 High, 2 Medium) plus **1 test-suite blind spot** caught by real Wasm mutation testing:

| ID | Severity | Classification | Summary | Status |
| :--- | :--- | :--- | :--- | :--- |
| **AUD-01** | **High** | Confirmed counterexample | Multi-level fan-out griefing bypassed `MAX_CHILDREN_PER_MANDATE = 32`, allowing up to `100,000` open descendants under a 100 CCD root across depth 8 and making reclamation fees exceed the refund. | **Fixed & verified** |
| **AUD-02** | **High** | Confirmed counterexample | Concordium `2^24` account aliases (sharing bytes `0..29`) bypassed `agents` uniqueness and exact 32-byte actor/evaluator equality on-chain, while `backend/app/parameters.py` accepted invalid-checksum 50-char strings and missed 29-byte alias collisions. | **Fixed & verified** |
| **AUD-03** | **High** | Confirmed counterexample | `mandategraph.py` had an off-by-one boundary (`now <= revoked_at + claim_grace` vs `now >=`) allowing both `settle` and `close` at `t == revoked_at + claim_grace`, and broke ancestor-vs-child grace precedence on `close`. | **Fixed & verified** |
| **AUD-04** | **Medium** | Confirmed counterexample | `SettlementVoucher` bound `(contract_index, subindex)` but omitted a network discriminator (`network_id`), enabling cross-network (testnet $\leftrightarrow$ mainnet) voucher replay when `(index, subindex)` collides. | **Fixed & verified** |
| **AUD-05** | **Medium** | Confirmed defect | `indexer/src/main.rs` truncated mandate enumeration at a hardcoded cap of `256` and did not reconcile `TotalsV2` (`total_funded`, `total_settled`, `total_refunded`, `mandate_count`) against folded events. | **Fixed & verified** |
| **MUT-01** | **Medium** | Test coverage gap (mutation testing) | Removing the per-mandate settlement budget check survived all 21 existing Wasm tests because no test attempted to overspend a child mandate while sibling funds remained in the contract balance. | **Fixed (8/8 mutants killed)** |

After applying minimal fixes and regression tests for all 6 items, **no violation** was found across:
- **23** Wasm invariant/exploit/cryptographic/NRG integration tests (`cargo concordium test`),
- **160** randomized multi-actor differential Wasm fuzz traces (~7,200+ Wasm transactions),
- **448,401** reachable states, **682,488** transitions, and **226,850** constructive reclaim-liveness proofs in an independent bounded exhaustive BFS model checker (`audit/model_check.py`),
- **8/8 (100.0%)** security mutants killed by `audit/mutate_contract.py`,
- **19** Python reference ledger tests, **100** backend tests, **4** Rust indexer codec tests, and **live Concordium testnet gRPC v2 replay** of `<13175, 0>` and `<13269, 0>`.

**Residual qualification:** Core financial conservation, authority non-amplification, replay resistance, and bounded reclamation hold under Concordium account authentication and evaluator honesty within budget/scope. v1 `<13175, 0>` and verifiable v2 `<13269, 0>` are both closed at `0 CCD`. The v2 proof used four distinct accounts from one identity, so it separates addresses and does not show four independent owners. An evaluator that colludes with a worker can still settle up to the mandate's bounded budget and scope, because deliverable quality is attested off-chain. The 128-descendant griefing bound was not the tree that ran on testnet.

---

## 2. Independently Reconstructed Protocol Model

Reconstructed directly from the contract state transitions in `contracts/mandate/src/{lib,mandate,delegation,settlement}.rs` (not copied from `docs/spec.md`):

### State Tuple

\[
S = \bigl(\text{owner},\ \text{default\_evaluator},\ \text{network\_id},\ \text{next\_id},\ M,\ A,\ R,\ T,\ B\bigr)
\]

- $\text{owner}, \text{default\_evaluator} \in \text{AccountAddress}$ (compared up to 29-byte Concordium alias equivalence `a.is_alias(&b)`).
- $\text{network\_id} \in \mathbb{N}_{64}$ (immutable discriminator set at `init`: `1 = mainnet`, `2 = testnet`, `0 = local`).
- $A \subseteq \text{CanonicalAccount}$ (allowlist storing canonical `addr.get_alias(0)` 29-byte identities).
- $R \subseteq \{0,1\}^{256} \setminus \{0^{256}\}$ (single-use settlement receipts).
- $T = (\text{total\_funded}, \text{total\_settled}, \text{total\_refunded}) \in \mathbb{N}_{64}^3$; $B = \text{host.self\_balance()}$.
- Each mandate $m \in M$:
  `(parent, issuer, holder, evaluator, scope, budget, settled, refunded, allocated, active_children, open_descendants, expires, claim_grace_ms, revoked_at, delegable, closed)`.

### Derived Predicates (for mandate $m$ at slot time $t$, ancestor chain $\text{anc}(m)$)

- $\text{available}(m) = m.\text{budget} - m.\text{settled} - m.\text{refunded} - m.\text{allocated}$.
- $\text{ended}(n, t) \iff n.\text{closed} \lor t \ge n.\text{expires} \lor \bigl(n.\text{revoked\_at} = \text{Some}(t_r) \land t \ge t_r + n.\text{claim\_grace\_ms}\bigr)$.
- $\text{delegation\_active}(m, t) \iff \forall n \in \text{anc}(m):\ \neg n.\text{closed} \land n.\text{revoked\_at} = \text{None} \land t < n.\text{expires}$.
- $\text{settlement\_active}(m, t) \iff \forall n \in \text{anc}(m):\ \neg\text{ended}(n, t)$.
- $\text{closable}(m, t) \iff \neg m.\text{closed} \land m.\text{allocated} = 0 \land m.\text{active\_children} = 0 \land \bigl(\exists n \in \text{anc}(m):\ \text{ended}(n, t)\bigr)$.

Note that $\text{settlement\_active}(m, t)$ and $\text{closable}(m, t)$ are **strictly mutually exclusive** at every timestamp $t$—including the exact boundary $t = t_r + \text{claim\_grace\_ms}$ and $t = \text{expires}$.

### Trust Boundaries

1. **Trusted on-chain:** Concordium consensus, slot timestamps, `ctx.sender()` account authentication, `host.check_account_signature`, atomic rollback on `invoke_transfer` error, and the contract Wasm bytecode.
2. **Untrusted / potentially adversarial:** Every registered agent (`holder`), intermediate orchestrators, external callers, off-chain backend/frontend operators, and network relays.
3. **Bounded-trust role:** The root `evaluator` appointed by `owner` is trusted to verify off-chain deliverable quality before calling `settle` or signing a `SettlementVoucher`; even if compromised, the contract caps their blast radius to the mandate's `available` budget, `scope`, `expires`, and active grace window.

---

## 3. Security Property Verification Matrix

| # | Security Property | Source Inspection | Local Wasm (`invariants.rs`) | Differential Fuzz (`stateful_fuzz.rs`) | Exhaustive Bounded BFS (`audit/model_check.py`) | Mutation Testing (`audit/mutate_contract.py`) | Live Testnet (gRPC v2) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **P1** | Global microCCD conservation ($B = F - S - R = \sum \text{avail}$) | Verified | Verified (23 tests) | Verified (160 traces) | **Exhaustive** (448,401 states) | **Killed** (`MUT-01`) | v1 `<13175,0>` and v2 `<13269,0>`, both closed at `0 CCD` |
| **P2** | Per-mandate accounting ($\text{settled}+\text{refunded}+\text{allocated} \le \text{budget}$) | Verified | Verified | Verified | **Exhaustive** | **Killed** (`MUT-01`) | Both instances. v2 child settled 25 CCD of 60; root refunded 75 |
| **P3** | Authority & evaluator monotonicity (scope, expiry, grace, depth $\le 8$, $E_c = E_p$) | Verified | Verified | Verified | **Exhaustive** | **Killed** (`MUT-02`, `MUT-03`) | v2 evaluator substitution rejected `-4`. Depth and fan-out were not exercised |
| **P4** | Subtree & direct fan-out griefing bounds ($\le 32$ direct, $\le 128$ per root, $\ge 1000\,\mu\text{CCD}$) | Verified | Verified | Verified | **Exhaustive** | **Killed** (`MUT-04`) | Not exercised live. The v2 tree had one child |
| **P5** | Strict mutual exclusion of `settle` and `close` at all timestamps | Verified | Verified | Verified | **Exhaustive** | **Killed** (`MUT-07`) | v2 close inside the grace window rejected `-28` |
| **P6** | Two-phase revocation grace-window enforcement | Verified | Verified | Verified | **Exhaustive** | **Killed** (`MUT-07`) | v2 revoke, grace rejection `-28`, then close after the window |
| **P7** | Cryptographic voucher binding (`domain`, `network_id`, `contract`, `deadline`, `receipt`, `evaluator` sig) | Verified | Verified (132 B golden vector) | Verified | Modeled (receipt uniqueness) | **Killed** (`MUT-06`, `MUT-08`) | v2 voucher settled; replay rejected `-25`. Cross-network replay was not submitted |
| **P8** | Concordium 29-byte account alias canonicalization & checksum validation | Verified | Verified | Checked via `is_alias` | N/A (abstract actors) | **Killed** (`MUT-05`) | Four distinct canonical accounts on v2. An alias collision was not submitted |
| **P9** | Reclaim liveness (no permanently trapped funds; bounded close steps) | Verified | Verified | Verified (drains to `0 CCD`) | **Exhaustive** (226,850 drain proofs) | N/A | Both instances drained to `0 CCD`. The 128-descendant shape was not live |
| **P10** | Event-stream DAG reconstruction & `TotalsV2` reconciliation | Verified | Verified | N/A | N/A | N/A | v1 `51419754..=51420441` and v2 `51762740..=51763247`, both `reconciled: true` |

---

## 4. Confirmed Findings & Reproducible Counterexamples

### AUD-01 (High — Confirmed Counterexample): Multi-Level Fan-Out Griefing Bypasses `MAX_CHILDREN_PER_MANDATE`

- **Location (at `71a89068`):** `contracts/mandate/src/mandate.rs:8`, `contracts/mandate/src/delegation.rs:124-127`, `mandategraph.py:189-192`, `docs/spec.md:46,130`.
- **Violated property:** Bounded reclamation cost / anti-griefing (P4, P9).
- **Attacker capability:** Any registered agent holding a delegable root mandate with a modest budget (e.g., 100 CCD) and `MAX_DEPTH = 8`.
- **Minimal reproducible counterexample:**
  1. Owner funds a 100 CCD root ($10^8\,\mu\text{CCD}$, depth 1).
  2. Malicious orchestrator delegates `32` level-2 children ($\approx 3.125$ CCD each, `delegable = true`).
  3. Each level-2 holder delegates `32` level-3 children ($32^2 = 1{,}024$), and each level-3 holder delegates `32` level-4 children ($32^3 = 32{,}768$), hitting `33,824` open descendants (bounded only by `budget / MIN_MANDATE_BUDGET = 100,000` across depths 2..8).
- **Expected vs observed:** `docs/spec.md` claimed `MAX_CHILDREN_PER_MANDATE = 32` prevented unbounded close-cost griefing; in reality it only capped *direct* children per node, forcing the owner to submit up to `100,000` sequential `close` transactions (far exceeding the 100 CCD refund in gas).
- **Fix applied:** Added `MAX_OPEN_DESCENDANTS_PER_ROOT: u32 = 128` and `open_descendants: u32` on `Mandate` (`contracts/mandate/src/{mandate,delegation}.rs`, `mandategraph.py`, `indexer/src/codec.rs`). Every `delegate` increments `root.open_descendants` (rejecting at 128 with `ChildrenLimitExceeded`); every child `close` decrements `root.open_descendants`; root `close` asserts `open_descendants == 0`. Worst-case full-tree reclamation is now strictly $\le 129$ `close` calls.
- **Regression tests:** `contracts/mandate/tests/invariants.rs::multi_level_fanout_griefing_capped_at_max_open_descendants_per_root`, `audit/model_check.py::verify_reference_ledger_boundary_parity`, and `MUT-04`.

---

### AUD-02 (High — Confirmed Counterexample): Concordium `2^24` Account Alias Bypass (On-Chain & Off-Chain)

- **Location (at `71a89068`):** `contracts/mandate/src/{delegation,settlement,lib}.rs` (raw `==` comparisons and raw `agents` set keys), `backend/app/parameters.py:21` (regex-only check), `contracts/mandate/deploy_v2.sh:102` (string `sort -u` distinctness).
- **Violated property:** Role authentication, allowlist uniqueness, and multi-account role separation (P8).
- **Attacker capability:** On Concordium, every account has $2^{24}$ valid `AccountAddress` aliases agreeing on bytes `0..29` and varying bytes `29..32`. Any account holder can transact from any of its $2^{24}$ aliases.
- **Minimal reproducible counterexample:**
  1. Owner registers `A_0 = addr.get_alias(0)`.
  2. Calling `registerAgent(A_1)` where `A_1 = addr.get_alias(1)` succeeded as a "distinct" allowlist entry; conversely `isAgent(A_1)` returned `false` even though `A_0` was registered, and calling `delegate`/`settle`/`revoke`/`close` from `A_1` failed exact 32-byte `sender == holder` checks while `deploy_v2.sh` treated `A_0` and `A_1` as distinct accounts for owner/orchestrator/worker/evaluator separation.
  3. Off-chain, `backend/app/parameters.py::account_address("3" * 50)` returned `True` despite an invalid Base58Check checksum.
- **Fix applied:**
  - On-chain: added `canonical_account(addr) = addr.get_alias(0).unwrap_or(addr)` in `contracts/mandate/src/mandate.rs`, canonicalized all `agents` insertions and lookups (`register_agent`, `create_root`, `delegate`, `is_agent`), and replaced every actor/evaluator equality check with `AccountAddress::is_alias`.
  - Off-chain: implemented full Concordium Base58Check (`version = 0x01`, SHA-256d checksum) decoding and 29-byte canonical identity checks in `backend/app/parameters.py` (`decode_concordium_account`, `canonical_account_id`, `same_concordium_account`), added `alias_collisions()` in `backend/app/blockchain/accounts.py`, and enforced 29-byte canonical distinctness in `contracts/mandate/deploy_v2.sh`.
- **Regression tests:** `contracts/mandate/tests/invariants.rs::concordium_account_alias_canonicalization_blocks_duplicate_registration`, `backend/tests/test_accounts.py::test_base58check_rejects_bad_checksum_and_detects_concordium_alias_collisions`, and `MUT-05`.

---

### AUD-03 (High — Confirmed Counterexample): Reference Ledger Grace-Window Off-by-One & Ancestor Precedence Bug

- **Location (at `71a89068`):** `mandategraph.py:130-149` (`_settlement_active` vs `_closable`).
- **Violated property:** Mutual exclusion of settlement and closure (P5) and specification parity with Wasm.
- **Minimal reproducible counterexample:**
  1. Create root with `claim_grace = 50`, child with `claim_grace = 5`, at `t = 10`.
  2. Revoke root (`grace_end = 60`) and child (`grace_end = 15`).
  3. At `t = 15`: `_settlement_active` checked `now <= n.revoked_at + n.claim_grace` (`15 <= 15` $\implies$ `True`), while `_closable` checked `now >= n.revoked_at + n.claim_grace` (`15 >= 15` $\implies$ `True`)—making the child **simultaneously settlable and closable** at the exact boundary!
  4. Furthermore, `_closable` returned `False` early upon seeing an ancestor still inside grace (`root`, `15 < 60`), blocking closure of a child whose *own* grace had already expired (`15 >= 15`), diverging from the Wasm contract.
- **Fix applied:** Replaced `_settlement_active` and `_closable` in `mandategraph.py` with a single `_settlement_ended(node, now)` helper (`now >= node.expires` or `now >= node.revoked_at + node.claim_grace`) so `_closable` is the exact negation of `_settlement_active` across the ancestor chain, matching `contracts/mandate/src/mandate.rs::settlement_ended` and `chain_close_status`.
- **Regression tests:** `tests/test_ledger.py::test_v2_exact_grace_boundary_and_child_shorter_grace_closability`, `audit/model_check.py` (Property P5 checked on all 448,401 states), and `MUT-07`.

---

### AUD-04 (Medium — Confirmed Counterexample): Cross-Network `SettlementVoucher` Replay

- **Location (at `71a89068`):** `contracts/mandate/src/settlement.rs:20-35`, `contracts/mandate/src/mandate.rs:70-95`, `backend/app/blockchain/vouchers.py:25-115`.
- **Violated property:** Cross-domain cryptographic voucher replay resistance (P7).
- **Attacker capability:** Malicious worker holding a valid signed testnet voucher where the evaluator reuses the same signing key across testnet and mainnet and a MandateGraph contract exists at the same `(index, subindex)` on both networks.
- **Minimal reproducible counterexample:** A 124-byte `SettlementVoucher` signed for testnet contract `<14001, 0>` contained identical `signing_bytes()` for mainnet contract `<14001, 0>` because Concordium contract addresses do not embed a chain/network ID.
- **Fix applied:** Added immutable `network_id: u64` (`1 = mainnet`, `2 = testnet`, `0 = local`) to `InitParams`, `State`, `Totals`, and `SettlementVoucher` (canonical signing payload is now **132 bytes**: 16-byte `MANDATEGRAPH:V2\0` + 8-byte `network_id` + 108-byte voucher body), enforced `voucher.network_id == host.state().network_id` in `settle_with_voucher`, and updated `backend/app/blockchain/{vouchers,transactions}.py`, `indexer/src/{codec,main}.rs`, `contracts/mandate/deploy_v2.sh`, and `frontend/src/{App.tsx,types.ts}` with a shared cross-language 132-byte golden vector.
- **Regression tests:** `contracts/mandate/tests/invariants.rs::cross_network_voucher_replay_is_rejected`, `settlement_voucher_golden_wire_bytes_match_python_encoder`, `backend/tests/test_vouchers.py::test_voucher_signing_bytes_match_rust_golden_vector`, and `MUT-06`.

---

### AUD-05 (Medium — Confirmed Defect): Indexer 256-Mandate Truncation & Missing `TotalsV2` Reconciliation

- **Location (at `71a89068`):** `indexer/src/main.rs:95-110, 175-185`.
- **Violated property:** Complete off-chain state visibility and event-to-view reconciliation (P10).
- **Observed defect:** `fetch_all_mandates()` stopped scanning at `id = 256`, silently truncating any v2 deployment with >256 historical mandates, and `replay` only compared individual `Mandate` structs without checking `TotalsV2` (`total_funded`, `total_settled`, `total_refunded`, `mandate_count`) against the folded event stream.
- **Fix applied:** Updated `indexer/src/main.rs` to query `getTotals()` first on v2 contracts, scan the exact range `1..=totals.mandate_count` (falling back to open-ended probing on v1), and verify `mandate_count`, `total_funded`, `total_settled`, and `total_refunded` against the event fold during `replay` reconciliation.

---

### MUT-01 (Medium — Test Coverage Gap Discovered by Real Mutation Testing)

- **Observed defect:** Running `audit/mutate_contract.py` against the 21-test `invariants.rs` suite initially killed **7/8 (87.5%)** mutants. `MUT-01`—deleting the per-mandate settlement budget check (`req.cost <= mandate.available()`) in `contracts/mandate/src/settlement.rs`—**survived** because every existing settlement overspend test either lacked surplus contract balance (so Concordium's `invoke_transfer` failed anyway) or tested overspend via `delegate` rather than `settle`.
- **Fix applied:** Added `contracts/mandate/tests/invariants.rs::settlement_cannot_overspend_child_mandate_even_when_contract_holds_sibling_funds` (Root = 100 CCD, Child 1 = 30 CCD, Child 2 = 70 CCD; attempt to settle 30.000001 CCD on Child 1 while the contract holds 100 CCD $\implies$ must reject with `BudgetExceeded`). Re-running `audit/mutate_contract.py` now kills **8/8 (100.0%)** security mutants.

---

## 5. Independent Formal Modeling, Differential Fuzzing, and Mutation Testing

### 5.1 Exhaustive Bounded BFS Model Checker (`audit/model_check.py`)

Implemented from scratch with zero shared state-transition code with `mandategraph.py` or `contracts/mandate/`.
- **Bounds:** `ROOT_BUDGET = 2`, `MIN_BUDGET = 1`, `MAX_DEPTH = 2`, `MAX_CHILDREN = 2`, `MAX_OPEN_DESCENDANTS = 2`, `MAX_TOTAL_MANDATES = 3`, `MAX_TIME = 2`, `grace in {0, 1}`, `scope in {1, 3}`.
- **Execution result:**
  ```text
  MODEL CHECK PASSED in 21.56s: states=448401, transitions=682488, liveness_proofs=226850, max_mandates=3, max_depth=2, ref_parity_checks=4, violations=0
  ```
- **Properties checked exhaustively:** P1 global conservation, P2 local accounting, P3 non-amplification & evaluator inheritance, P4 direct & subtree fan-out exactness, P5 strict mutual exclusion of `settle` and `close`, P6 two-phase revocation safety, P7 receipt uniqueness, P8 constructive reclaim liveness from every positive-balance state, P9 post-close immutability, and P10 boundary differential checks against `mandategraph.py`.

### 5.2 Real Wasm Security Mutation Testing (`audit/mutate_contract.py`)

Applies 8 single-site behavioral security regressions to `contracts/mandate/src/`, compiles the mutated Wasm module via `cargo concordium build`, runs `cargo test --test invariants`, and restores exact original sources:

| Mutant | Injected Vulnerability | Result | Killing Test(s) |
| :--- | :--- | :---: | :--- |
| `MUT-01` | Remove per-mandate settlement budget check | **KILLED** | `settlement_cannot_overspend_child_mandate_even_when_contract_holds_sibling_funds` |
| `MUT-02` | Drop scope non-amplification check in `delegate` | **KILLED** | `scope_expiry_actor_and_registration_are_enforced` |
| `MUT-03` | Allow orchestrator evaluator substitution in `delegate` | **KILLED** | `orchestrator_cannot_substitute_colluding_evaluator_on_delegate` (+1) |
| `MUT-04` | Raise `MAX_OPEN_DESCENDANTS_PER_ROOT` from `128` to `100_000` | **KILLED** | `multi_level_fanout_griefing_capped_at_max_open_descendants_per_root` |
| `MUT-05` | Disable 29-byte Concordium alias canonicalization | **KILLED** | `concordium_account_alias_canonicalization_blocks_duplicate_registration` |
| `MUT-06` | Disable `voucher.network_id == state.network_id` check | **KILLED** | `cross_network_voucher_replay_is_rejected` |
| `MUT-07` | Flip `now.millis >= grace_end` to `>` in `settlement_ended` | **KILLED** | 7 tests (`close_separates_settled_from_refunded...`, etc.) |
| `MUT-08` | Disable `check_account_signature` verdict check in `settle_with_voucher` | **KILLED** | `cryptographic_voucher_settlement_and_replay_defenses` |

**Kill rate:** **8/8 (100.0%)** in 46.3s (baseline unmutated pass verified first; compile errors rejected as invalid kills).

### 5.3 Evaluation of Existing Differential Fuzzer (`contracts/mandate/tests/stateful_fuzz.rs`)

The 160-trace differential Wasm fuzzer is effective at catching state-accounting bugs (conservation, rollback, allocation release, random time/revocation interleavings), **but** it shares design assumptions with the contract author (e.g., it did not generate multi-level >128 fan-out griefing attacks, Concordium 29-byte alias collisions, or cross-network voucher replay because its oracle modeled the same simplified assumptions). This is why independent adversarial review, `audit/model_check.py`, and `audit/mutate_contract.py` were essential.

---

## 6. Source-to-Deployment Correspondence

| Dimension | Deployed v1 instance `<13175, 0>` | Verifiable v2 instance `<13269, 0>` |
| :--- | :--- | :--- |
| **Protocol Version** | **v1** (historical closed deployment) | **v2** (hardened audit build) |
| **Module Reference** | `68085a301436910f6ad3b969804b5c7b0e4c08f954d11541a66f4abef9f17749` | Verifiable testnet module `bef440e55c7aade446b1e16a884b917b56db36041e4acc115da77f3c0c22d598` at `<13269, 0>` |
| **Live Testnet Verification** | Verified via native gRPC v2 (`mandate-indexer replay --contract 13175 --from-height 51419754 --to-height 51420441`): 688 blocks scanned, `"reconciled": true`, closed at `0 CCD`. | Verified via `mandate-indexer` replay `51762740..=51763247`: `"reconciled": true`, `"mismatches": []`, closed at `0 CCD`. Voucher settlement `5c5a9f618e45abf0…`. |
| **Account Separation** | Single account (`3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg`) acted as owner, orchestrator, worker, and evaluator. | Four distinct canonical accounts. One identity created all four; that is address separation, not independent human ownership. |
| **Verifiable Build** | Non-verifiable build. | `cargo concordium build --verifiable`, image `concordium/verifiable-sc-wasm32v1:1`, archive `b71480294b74a5c1aef8bef6cdd71f9c02efa2c97a09468c9f8a9a3c649db33a`. |

**Conclusion:** `<13175, 0>` remains the closed v1 deployment and does not run this v2 source. The verifiable v2 module is a separate testnet instance, `<13269, 0>`. Its voucher settlement, duplicate-receipt rejection, grace-window close rejection, and final `0 CCD` balance were reconciled from the event stream. Details are in [docs/execution-validation.md](execution-validation.md).

---

## 7. Prioritized Remediation Status

1. **Completed (Code & Tests):** All 5 confirmed findings (`AUD-01`..`AUD-05`) and the mutation-discovered test gap (`MUT-01`) have been fixed minimally with regression tests and CI integration (`.github/workflows/ci.yml` now also runs `audit/model_check.py`).
2. **Done on testnet:** `<13269, 0>` is the verifiable four-account v2 deployment. `mandate-indexer` replay `51762740..=51763247` reconciled with no mismatches and a `0 CCD` balance. See [docs/execution-validation.md](execution-validation.md).
3. **CI stays offline:** `.github/workflows/ci.yml` checks the v2 Wasm module, the **6** indexer tests, the reference ledger, the model checker, the backend tests (including the recorded `<13269, 0>` evidence), and the dashboard build. It asserts the default deployment is `<13269, 0>` and that `evidence/v2` is present, including the recovered settlement artifact. It does not deploy, broadcast, or query a node. The count of **100** backend tests in section 1 is the audited baseline. Later checkouts add tests; CI runs the suite that is in the tree.

---

## 8. Explicit Residual Risks & Verification Limitations

1. **Evaluator Honesty & Off-Chain Deliverable Quality:** The contract verifies that the appointed `mandate.evaluator` signed the settlement/voucher and enforces budget/scope/time bounds, but cannot inspect off-chain artifacts. A compromised evaluator can approve payouts for low-quality deliverables up to the mandate's cap.
2. **Off-Chain Work Timing vs. `claim_grace_ms`:** Two-phase revocation prevents instant rug-pulls by giving workers a bounded grace window, but the chain cannot prove whether work finished *before* `revoked_at`, nor compel an uncooperative evaluator to sign a voucher during grace.
3. **Bounded Model-Checking Scope (`audit/model_check.py`):** Exhaustive exploration of 448,401 states establishes that **no invariant violations exist within the explored bounded abstract model** (`ROOT_BUDGET = 2, MAX_DEPTH = 2, MAX_TOTAL_MANDATES = 3, MAX_TIME = 2`); it is **not** an unbounded proof over production parameters (`MAX_DEPTH = 8, MAX_CHILDREN = 32, MAX_OPEN_DESCENDANTS = 128`, 64-bit timestamps/budgets).
4. **Technical vs. Economic Reclamation Liveness:** `MAX_OPEN_DESCENDANTS_PER_ROOT = 128` establishes technical liveness (at most 129 `close` calls; one measured shape costs `185,169 NRG` to close and `210,304 NRG` to create). As recorded in [docs/execution-validation.md](execution-validation.md), that fee ratio is not a proof that griefing is irrational, and full-tree reclamation fees can still exceed a small root budget.
5. **No CIS-8004 / Sybil Identity Check:** `registerAgent` is an owner-managed allowlist of canonical 29-byte Concordium accounts; it does not attest legal identity or prevent one operator from registering multiple distinct accounts if approved by `owner`.
6. **Live v2 is a separate instance:** `<13269, 0>` ran the verifiable v2 module with four distinct accounts. `check_account_signature` accepted the evaluator's Ed25519 voucher and rejected the replay. Live NRG on the successful economic calls was 10 below the local Wasm measurements, at `0.010547 CCD/NRG`. One identity created all four accounts.
