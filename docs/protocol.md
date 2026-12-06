# Protocol

A mandate is a funded permission. A child mandate reserves part of its parent's budget and does not create new CCD.

Amounts are integer microCCD. 1 CCD = 1,000,000 microCCD. See [docs/spec.md](spec.md) for the formal state tuple, invariants, and voucher wire format.

## Fields

Each mandate in `contracts/mandate` (v2) stores `parent`, `issuer`, `holder`, `evaluator`, `scope`, `budget`, `settled`, `refunded`, `allocated`, `active_children`, `open_descendants`, `expires`, `claim_grace_ms`, `revoked_at`, `delegable`, and `closed`.

`available = budget - settled - refunded - allocated`. That is the amount a new child or a settlement may consume. A closed mandate is not spendable: settlement already rejects it, and the indexer and dashboard report its spendable balance as `0`. A child close returns the unused reservation to the parent and does not rewrite that remainder onto the child. The invariant on every node is `settled + refunded + allocated <= budget`, and globally `contract_balance == total_funded - total_settled - total_refunded`.

Scope bits: `1` read, `2` analyze. A child scope must be a non-empty subset of its parent. A child expiry must be in the future and no later than its parent's expiry. A child `claim_grace_ms` must be no larger than its parent's `claim_grace_ms`.

## Bounds

- `MAX_DEPTH = 8`: parent chains count the node and its ancestors.
- `MAX_CHILDREN_PER_MANDATE = 32`: open direct children per node.
- `MAX_OPEN_DESCENDANTS_PER_ROOT = 128`: total open descendants across an entire root tree (all depths).
- `MIN_MANDATE_BUDGET = 1_000` (0.001 CCD): minimum root or child reservation.
- `MAX_CLAIM_GRACE_MS = 86_400_000` (24 hours): maximum post-revocation settlement claim window.

## Entry points

`registerAgent` adds an account to the instance allowlist. Only the instance owner can call it. This is not a CIS-8004 registry check.

`createRoot` is payable. The CCD sent with the call is the root budget (at least `MIN_MANDATE_BUDGET`). The holder must already be on the allowlist, `scope` must be non-zero, `expires` must be in the future, and `claim_grace_ms <= MAX_CLAIM_GRACE_MS`. An optional per-mandate `evaluator` overrides the contract's `default_evaluator`.

`delegate` is not payable. The parent holder must be the sender, the parent must be delegable, and every node on the ancestor chain must be open, strictly unrevoked, and unexpired. The child budget is added to `parent.allocated` and `parent.active_children` increments by 1. **Evaluator inheritance is mandatory (`E_child == E_parent`)**: `params.evaluator` must be `None` or `Some(parent.evaluator)`, preventing an intermediate orchestrator from substituting a colluding evaluator (`Unauthorized`). The contract balance does not increase.

`settle` pays the holder from the mandate's available balance. The mandate's `evaluator` account must be the sender. The operation must fit the mandate scope, the 32-byte receipt must be non-zero and unused, and the 32-byte evidence must be non-zero. Settlement remains permitted while every ancestor is open, unexpired, and—if revoked—still inside its bounded `claim_grace_ms` window.

`settleWithVoucher` lets the mandate `holder` (paying their own gas) or `evaluator` settle using an off-chain `SettlementVoucher` bound to `(VOUCHER_DOMAIN, network_id, ctx.self_address(), mandate_id, operation, cost, receipt, evidence, claim_deadline)` and verified natively via `host.check_account_signature` against `mandate.evaluator`. The canonical 132-byte signing payload is implemented identically in Rust (`contracts/mandate/src/settlement.rs`) and Python (`backend/app/blockchain/vouchers.py`) and verified by a shared golden-vector test in both suites.

`revoke` may be sent by the owner or the issuer. It records `revoked_at = Some(slot_time)` and halts new delegation on the mandate and its descendants immediately.

`close` may be sent by the owner or the issuer once the settlement window (including any `claim_grace_ms`) has ended on the mandate or an ancestor, and `allocated == 0 && active_children == 0`. Closing a child decrements `parent.active_children`, subtracts the child's `budget` from `parent.allocated`, and adds the child's `settled` amount to `parent.settled`. No CCD moves. Closing a root adds its remaining available balance to `root.refunded` and `total_refunded` and transfers that CCD to the owner.

## Views and events

`getMandate(u64)`, `isAgent(AccountAddress)`, `isReceiptUsed([u8; 32])`, and `getTotals()` expose read-only views of contract state and global conservation totals.

The contract embeds `event = "Event"` in its module schema (`AgentRegistered`, `Created`, `Settled`, `Revoked`, `Closed`), allowing explorers and indexers to decode events directly and reconstruct the mandate DAG without querying individual mandates.

## What a rejection means

A rejected call does not emit a contract event and does not change balances. The chain still records the rejected transaction. On the historical v1 contract `<13175, 0>`, a budget overspend rejects with code `-15`. On the v2 contract `<13269, 0>` the same rejection is `-18`. The other v2 codes observed on that instance are `Unauthorized` `-4`, `DuplicateReceipt` `-25`, and `NotClosable` `-28`. Concordium assigns these as `-1, -2, ...` in the order of `ContractError`.
