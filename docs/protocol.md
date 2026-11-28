# Protocol

A mandate is a funded permission. A child mandate reserves part of its parent's budget. It does not create new CCD.

Amounts are integer microCCD. 1 CCD = 1,000,000 microCCD.

## Fields

Each mandate stores a parent, issuer, holder, scope bitmask, budget, spent, allocated, expiry, delegable, revoked, and closed.

`available = budget - spent - allocated`. The invariant on every node is `spent + allocated <= budget`.

Scope bits in this deployment: `1` read, `2` analyze. A child scope must be a non-empty subset of its parent. A child expiry must be in the future and no later than its parent's expiry. Delegation depth is capped at 8, counting the node and its ancestors.

## Entry points

`registerAgent` adds an account to the instance allowlist. Only the instance owner can call it. This is not a CIS-8004 registry check.

`createRoot` is payable. The CCD sent with the call is the root budget. The holder must already be on the allowlist. The scope must be non-zero and the expiry must be in the future.

`delegate` is not payable. The parent holder must be the sender, the parent must be delegable, and the parent chain must be active. The child budget is added to `parent.allocated`. The contract balance does not increase.

`settle` pays the holder from the mandate's available balance. The configured evaluator account must be the sender. The operation must fit the mandate scope. The 32-byte receipt must be non-zero and unused. The 32-byte evidence is stored. A rejected call, including a failed transfer, leaves state unchanged.

`revoke` may be sent by the owner or the issuer. The mandate and its descendants can no longer spend or delegate.

`close` may be sent by the owner or the issuer. The mandate must already be inactive, and `allocated` must be 0. Closing a child subtracts the child budget from `parent.allocated` and adds the child's spent amount to `parent.spent`. No CCD moves. Closing a root adds its remaining available balance to `spent` and transfers that CCD to the owner.

## What a rejection means

A rejected call does not emit a contract event and does not change balances. The chain still records the rejected transaction. `BudgetExceeded` is error code `-15`.
