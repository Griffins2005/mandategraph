# MandateGraph Protocol Specification (v2)

This is the formal specification for `contracts/mandate`. Every implementation rule, view, event, and test oracle is derived from this document.

## 1. State

The contract state is the tuple:

\[
S = (\text{owner}, \text{default\_evaluator}, \text{network\_id}, \text{next\_id}, M, A, R, T, B)
\]

- \(\text{owner} \in \text{AccountAddress}\): instance creator (`ctx.init_origin()`). All actor comparisons use Concordium 29-byte alias equivalence (`AccountAddress::is_alias`).
- \(\text{default\_evaluator} \in \text{AccountAddress}\): fallback evaluator configured at `init`.
- \(\text{network\_id} \in \mathbb{N}_{64}\): immutable network discriminator (`1 = mainnet`, `2 = testnet`, `0 = local`) bound into every `SettlementVoucher` to prevent cross-network replay.
- \(\text{next\_id} \in \mathbb{N}_{\ge 1}\): strictly monotonic mandate identifier counter.
- \(M: \text{u64} \rightharpoonup \text{Mandate}\): map of all created mandates (open and closed).
- \(A \subseteq \text{CanonicalAccount}\): registered agent accounts stored in canonical 29-byte form (`addr.get_alias(0)`).
- \(R \subseteq \{0,1\}^{256}\): used settlement receipts.
- \(T = (\text{total\_funded}, \text{total\_settled}, \text{total\_refunded}) \in \mathbb{N}^3\): cumulative microCCD totals.
- \(B \in \mathbb{N}\): actual CCD balance held by the contract instance (`host.self_balance().micro_ccd()`).

Each \(m \in M\) stores:

| Field | Type | Meaning |
| :--- | :--- | :--- |
| `parent` | `Option<u64>` | `None` for roots; parent mandate id for children. |
| `issuer` | `AccountAddress` | Account that created the mandate (`owner` for roots, parent `holder` for children). |
| `holder` | `AccountAddress` | Registered agent authorized to delegate or receive settlement payouts. |
| `evaluator` | `AccountAddress` | Account authorized to approve settlement (directly or via signed voucher). |
| `scope` | `u32` | Non-zero bitmask of permitted operations (`SCOPE_READ = 1`, `SCOPE_ANALYZE = 2`). |
| `budget` | `u64` | Total microCCD cap for this mandate. |
| `settled` | `u64` | MicroCCD paid out to workers via this mandate (and rolled up from closed descendants). |
| `refunded` | `u64` | MicroCCD returned to `owner` on root close (`0` for non-roots). |
| `allocated` | `u64` | MicroCCD currently reserved by open direct children. |
| `active_children` | `u16` | Count of unclosed direct children. |
| `open_descendants` | `u32` | On root mandates (`parent == None`), total unclosed descendants across all depths (`<= MAX_OPEN_DESCENDANTS_PER_ROOT`). |
| `expires` | `Timestamp` | Hard expiration timestamp. |
| `claim_grace_ms` | `u64` | Bounded post-revocation claim window in milliseconds. |
| `revoked_at` | `Option<Timestamp>` | Timestamp when `revoke` was called, if ever. |
| `delegable` | `bool` | Whether `holder` may create child mandates. |
| `closed` | `bool` | Whether unused budget has been released/refunded. |

## 2. Protocol Bounds

| Constant | Value | Purpose |
| :--- | :--- | :--- |
| `MAX_DEPTH` | `8` | Bounds ancestor traversal to O(1) worst-case NRG. |
| `MAX_CHILDREN_PER_MANDATE` | `32` | Caps direct fan-out per node. |
| `MAX_OPEN_DESCENDANTS_PER_ROOT` | `128` | Caps total open descendants across an entire root tree (all depths $\le 8$) to defeat multi-level close-cost griefing. |
| `MIN_MANDATE_BUDGET` | `1_000` (0.001 CCD) | Rejects 1-microCCD dust reservations. |
| `MAX_CLAIM_GRACE_MS` | `86_400_000` (24h) | Bounds how long revocation can delay root refund. |

## 3. Derived Predicates

For any mandate \(m\):

\[
\text{available}(m) = m.\text{budget} - m.\text{settled} - m.\text{refunded} - m.\text{allocated}
\]

`available(m)` is the spendable remainder while \(m\) is open. Settlement and delegation already fail once \(m.\text{closed}\) is set. A child `close` releases the unused reservation to the parent and leaves the child's stored remainder unchanged, so views that report a spendable balance use `0` for a closed mandate.

Let \(\text{anc}(m) = [m_0, m_1, \dots, m_{k-1}]\) be the ancestor chain from \(m_0 = m\) to its root \(m_{k-1}\), with \(1 \le k \le \text{MAX\_DEPTH}\).

1. **Delegation-active** at slot time \(t\):
   \[\forall n \in \text{anc}(m):\; \neg n.\text{closed} \;\land\; n.\text{revoked\_at} = \text{None} \;\land\; t < n.\text{expires}\]
2. **Settlement-active** at slot time \(t\):
   \[\forall n \in \text{anc}(m):\; \neg n.\text{closed} \;\land\; t < n.\text{expires} \;\land\; \bigl(n.\text{revoked\_at} = \text{Some}(t_{\text{rev}}) \implies t < t_{\text{rev}} + n.\text{claim\_grace\_ms}\bigr)\]
3. **Closable** at slot time \(t\):
   \[\neg m.\text{closed} \;\land\; m.\text{allocated} = 0 \;\land\; m.\text{active\_children} = 0 \;\land\; \neg\text{settlement\_active}(m, t)\]

Notice that when `claim_grace_ms == 0`, revocation at \(t_{\text{rev}}\) makes \(t < t_{\text{rev}} + 0\) immediately false, so instant revoke-and-close is a special case of two-phase termination.

## 4. Conservation and Safety Invariants

Every reachable state \(S\) MUST satisfy:

1. **Global MicroCCD Conservation:**
   \[B = T.\text{total\_funded} - T.\text{total\_settled} - T.\text{total\_refunded}\]
2. **Per-Mandate Budget Conservation:**
   \[\forall m \in M:\; m.\text{settled} + m.\text{refunded} + m.\text{allocated} \le m.\text{budget}\]
3. **Open-Tree Conservation:**
   \[B = \sum_{r \in \text{roots}(M)} (r.\text{budget} - r.\text{refunded}) - \sum_{m \in M,\; \neg m.\text{closed}} m.\text{settled} - \sum_{r \in \text{roots}(M),\; r.\text{closed}} r.\text{settled}\]
4. **Closed-Root Completeness:**
   \[\forall r \in \text{roots}(M):\; r.\text{closed} \implies r.\text{allocated} = 0 \land r.\text{active\_children} = 0 \land r.\text{settled} + r.\text{refunded} = r.\text{budget}\]
5. **Authority & Evaluator Monotonicity:** For every child \(c\) with parent \(p\):
   - \(c.\text{scope} \ne 0 \land (c.\text{scope} \,\&\, p.\text{scope}) = c.\text{scope}\)
   - \(c.\text{expires} \le p.\text{expires}\)
   - \(c.\text{claim\_grace\_ms} \le p.\text{claim\_grace\_ms}\)
   - \(c.\text{evaluator} = p.\text{evaluator}\) (mandatory evaluator inheritance; only `owner` may appoint a per-root evaluator on `createRoot`, and any `delegate` supplying `Some(ev)` with `ev != p.evaluator` rejects with `Unauthorized`)
   - \(\text{depth}(c) = \text{depth}(p) + 1 \le \text{MAX\_DEPTH}\)
6. **Fan-Out & Dust Bounds:**
   - \(\forall m \in M:\; m.\text{budget} \ge \text{MIN\_MANDATE\_BUDGET}\)
   - \(\forall m \in M:\; m.\text{active\_children} \le \text{MAX\_CHILDREN\_PER\_MANDATE}\)
   - \(m.\text{active\_children} = |\{c \in M : c.\text{parent} = \text{Some}(m.\text{id}) \land \neg c.\text{closed}\}|\)
   - \(m.\text{allocated} = \sum \{c.\text{budget} : c \in M,\; c.\text{parent} = \text{Some}(m.\text{id}),\; \neg c.\text{closed}\}\)
7. **Receipt Uniqueness:** Every successful settlement inserts a non-zero 32-byte receipt into \(R\) and rejects duplicates.
8. **Eventual Reclamation (Liveness):** For any open mandate tree, once slot time \(t \ge \text{root}.\text{expires}\), closing open nodes in bottom-up order terminates in finitely many calls and returns \(B\) attributable to that tree to `0`.

## 5. Cryptographic Settlement Vouchers (`settleWithVoucher`)

To avoid requiring the evaluator to stay online and pay gas for every payout, the mandate’s configured `evaluator` may sign a domain-separated `SettlementVoucher` off-chain:

```text
signing_bytes = "MANDATEGRAPH:V2\0" || serial(SettlementVoucher {
    network_id: u64,
    contract: ContractAddress,
    mandate_id: u64,
    operation: u32,
    cost: u64,
    receipt: [u8; 32],
    evidence: [u8; 32],
    claim_deadline: Timestamp,
})
```

`settleWithVoucher` accepts `{ voucher, signatures: AccountSignatures }` from `mandate.holder` or `mandate.evaluator`, checks:
- `voucher.network_id == host.state().network_id` (blocks cross-network testnet $\leftrightarrow$ mainnet replay),
- `voucher.contract == ctx.self_address()` (blocks cross-contract replay),
- `now <= voucher.claim_deadline` (bounds voucher lifetime; JSON RFC-3339 timestamps MUST preserve exact millisecond precision so JSON and 132-byte signing payloads match byte-for-byte),
- `host.check_account_signature(mandate.evaluator, &signatures, &signing_bytes) == Ok(true)` (verifies against the evaluator’s full on-chain Concordium account access structure, including multi-key thresholds),
and then applies the exact settlement rules and CCD transfer to `mandate.holder`.

### Revocation Grace-Window Guarantee Boundary

The bounded `claim_grace_ms` window gives a revoked worker time to submit an already-authorized settlement (or obtain evaluator approval before `close` sweeps funds), **subject to explicit limits**:
- If `claim_grace_ms == 0`, revocation terminates settlement immediately.
- Expiration (`now >= expires`) always caps settlement, even if `revoked_at + claim_grace_ms` would extend later.
- Any ancestor with a shorter effective window (`expires` or `revoked_at + claim_grace_ms`) shortens descendant settlement windows.
- The contract cannot force a non-cooperative evaluator to sign a voucher, and does not prove on-chain whether off-chain work finished strictly before `revoked_at`.

## 6. Adversarial Threat Matrix

| Adversary | Attack | Mitigation |
| :--- | :--- | :--- |
| Malicious delegator | Split 100 CCD across multiple depths into up to 100,000 open descendants to make `close` cost more NRG than the refund. | `MIN_MANDATE_BUDGET`, `MAX_CHILDREN_PER_MANDATE` (32), and `MAX_OPEN_DESCENDANTS_PER_ROOT` (128) strictly bound full-tree close cost ($\le 129$ calls). |
| Account alias spoofer | Use one of Concordium's $2^{24}$ account aliases (same bytes `0..29`) to duplicate allowlist entries or defeat role separation checks. | On-chain `canonical_account` (`get_alias(0)`) + `is_alias` comparisons; off-chain Base58Check checksum + 29-byte canonical collision checks. |
| Colluding orchestrator | Appoint a colluding evaluator on a delegated child mandate to bypass the owner's evaluation policy. | Mandatory evaluator inheritance (`E_child == E_parent`): `delegate` rejects any `Some(ev)` with `ev != parent.evaluator` (`Unauthorized`). |
| Front-running owner/issuer | Wait for work delivery, then front-run `revoke(root)` to deny payout while keeping the deliverable. | Two-phase revocation: `revoke` immediately blocks new `delegate`, while `settle` / `settleWithVoucher` remain valid for `claim_grace_ms` (subject to expiry and ancestor bounds). |
| Replaying holder | Reuse a signed voucher on the same mandate or on another deployed MandateGraph instance. | `receipt` set blocks same-contract replay; `voucher.contract == ctx.self_address()` + domain prefix block cross-contract replay. |
| Compromised / wrong evaluator | Submit a voucher signed by a non-evaluator account or for another mandate’s evaluator. | `check_account_signature` binds strictly to `mandate.evaluator`. |
| Unregistered / escalated caller | Delegate past scope, expiry, grace window, depth 8, or unreserved balance. | Enforced atomically on-chain before any state mutation or transfer; failures roll back completely. |
| Failed transfer / reentrancy | Holder account cannot receive CCD, or contract sender attempts reentrancy. | `sender_account` rejects contract senders; `invoke_transfer` error aborts the entire transaction and rolls back `settled` and `receipts`. |
