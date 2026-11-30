# Threat model

The contract trusts Concordium account authentication—either transaction sender authentication (`ctx.sender()`) or native on-chain account signature verification (`host.check_account_signature`). It never trusts an unauthenticated actor string inside a parameter.

## Enforced on chain (`contracts/mandate` v2)

- **Role authentication:** Only `owner` may register agents or fund roots. Only the parent `holder` may delegate. Only `mandate.evaluator` may call `settle` directly, or sign a domain-separated `SettlementVoucher` claimed by `mandate.holder` / `mandate.evaluator` via `settleWithVoucher`.
- **Authority & evaluator monotonicity:** A child cannot widen `scope`, extend `expires`, extend `claim_grace_ms`, substitute a different `evaluator` (`E_child == E_parent` enforced on `delegate`), or exceed `MAX_DEPTH` (8). Only `owner` appoints a per-root evaluator on `createRoot`.
- **Atomic budget conservation:** A child budget cannot exceed the parent's available balance. `settled`, `refunded`, and `allocated` are tracked separately so `settled + refunded + allocated <= budget` and `contract_balance == total_funded - total_settled - total_refunded` hold after every transition.
- **Anti-griefing bounds:** `MIN_MANDATE_BUDGET` (1,000 microCCD) and `MAX_CHILDREN_PER_MANDATE` (32) prevent 1-microCCD fan-out spam from locking an owner's refund behind unbounded close gas.
- **Anti-front-run revocation:** `revoke` halts new delegation immediately while honoring a bounded `claim_grace_ms` (at most 24 hours) so a worker can redeem eligible claims before `close` sweeps funds. Explicit boundary: a zero-length grace period, mandate expiration, or a shorter ancestor window ends eligibility immediately; the contract does not force evaluator cooperation or prove off-chain work timing on-chain.
- **Replay protection:** Every 32-byte receipt is single-use and non-zero. Signed vouchers additionally bind `VOUCHER_DOMAIN`, `ctx.self_address()`, and `claim_deadline` to block cross-contract and stale-voucher replay.
- **Atomic rollback & reentrancy prevention:** Contract senders are rejected (`ContractSender`). Checked arithmetic fails on overflow. A failed CCD transfer aborts the entire transaction and rolls back `settled`, `total_settled`, and `receipts`.
- **Machine-checked verification:** `tests/invariants.rs` verifies all exploit defenses, event-stream DAG reconciliation, and worst-case NRG bounds (`< 5,000` NRG per call at depth 8). `tests/stateful_fuzz.rs` runs 160 randomized multi-actor traces (7,200+ Wasm mutations) differentially against an independent oracle and asserts full reclamation to `0 CCD`.

## Accepted limits

- **Identity:** Agents are an allowlist maintained by the instance owner. The contract does not yet check CIS-8004 registry tokens, so a registered account is an authorized key rather than a verified real-world identity.
- **Evaluator trust:** Evidence is stored as a 32-byte hash and is not recomputed on-chain. A compromised or colluding evaluator can still sign a settlement for a bad deliverable within the mandate's budget and scope.
- **Rejected attempts:** Rejected calls roll back and do not emit contract events; the chain transaction itself is the rejection record.
- **Deployed v1 instance vs. v2 source:** Testnet contract `13175,0` was deployed from the v1 contract (single global evaluator, `spent` combining settlement and refund, no embedded event schema, single testnet account for all roles) and is closed at `0 CCD`. The v2 contract in `contracts/mandate/src/` adds split `settled`/`refunded`, anti-griefing bounds, two-phase revocation, per-mandate evaluators with `settleWithVoucher`, embedded `event = "Event"` schema, and read views; deploying v2 requires a fresh verifiable build and multi-account testnet run.
- **Previews:** API previews and dashboard simulations (`concordium-client contract invoke`) never submit transactions and do not reserve funds.
