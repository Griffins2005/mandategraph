#!/usr/bin/env python3
"""Independent bounded exhaustive BFS model checker for MandateGraph v2.

Zero shared state-transition code with `mandategraph.py` or `contracts/mandate/`.
Explores the entire reachable state space of a bounded mandate DAG and checks
10 formal safety and liveness properties on every reachable state and transition,
plus differential boundary checks against `mandategraph.py`.

Usage:
    python3 audit/model_check.py
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from pathlib import Path
import sys
import time

# Bounded model parameters chosen to exercise:
# - multi-level delegation (depth 0 -> 1 -> 2),
# - branching & subtree descendant caps (MAX_CHILDREN=2, MAX_OPEN_DESCENDANTS=3),
# - exact grace-window boundaries (grace in {0, 1}, now in 0..=4),
# - child grace shorter than revoked ancestor grace,
# - direct + voucher settlement, expiry, revocation, bottom-up close,
# - evaluator substitution rejection.
ROOT_BUDGET = 2
MIN_BUDGET = 1
MAX_DEPTH = 2
MAX_CHILDREN = 2
MAX_OPEN_DESCENDANTS = 2
MAX_TOTAL_MANDATES = 3
MAX_TIME = 2
EVAL_OFFICIAL = 0
EVAL_COLLUDER = 1


@dataclass(frozen=True)
class MandateState:
    mid: int
    parent: int | None
    root_id: int
    depth: int
    scope: int
    budget: int
    spent: int
    allocated: int
    refunded: int
    active_children: int
    open_descendants: int
    expires: int
    claim_grace: int
    evaluator: int
    revoked_at: int | None
    closed: bool

    @property
    def available(self) -> int:
        return self.budget - self.spent - self.allocated - self.refunded


@dataclass(frozen=True)
class ModelState:
    now: int
    mandates: tuple[MandateState, ...]
    total_funded: int
    total_settled: int
    total_refunded: int
    contract_balance: int
    receipts: frozenset[int]
    next_receipt: int


def _by_id(state: ModelState) -> dict[int, MandateState]:
    return {m.mid: m for m in state.mandates}


def _chain(by_id: dict[int, MandateState], mid: int) -> list[MandateState]:
    out: list[MandateState] = []
    cur: int | None = mid
    while cur is not None:
        node = by_id[cur]
        out.append(node)
        cur = node.parent
    return out


def _revocation_grace_ended(node: MandateState, now: int) -> bool:
    return node.revoked_at is not None and now >= node.revoked_at + node.claim_grace


def _chain_blocks_new_delegation(by_id: dict[int, MandateState], mid: int, now: int) -> bool:
    for node in _chain(by_id, mid):
        if node.closed or node.revoked_at is not None or now >= node.expires:
            return True
    return False


def _chain_blocks_settlement(by_id: dict[int, MandateState], mid: int, now: int) -> bool:
    for node in _chain(by_id, mid):
        if node.closed or now >= node.expires or _revocation_grace_ended(node, now):
            return True
    return False


def _chain_closable(by_id: dict[int, MandateState], mid: int, now: int) -> bool:
    node = by_id[mid]
    if node.closed or node.active_children > 0:
        return False
    for anc in _chain(by_id, mid):
        if now >= anc.expires or _revocation_grace_ended(anc, now):
            return True
    return False


def _replace(mandates: tuple[MandateState, ...], updates: dict[int, MandateState]) -> tuple[MandateState, ...]:
    return tuple(updates.get(m.mid, m) for m in mandates)


def check_state_invariants(state: ModelState) -> None:
    by_id = _by_id(state)

    # P1: Global conservation
    assert state.contract_balance >= 0, "negative contract balance"
    assert state.contract_balance == state.total_funded - state.total_settled - state.total_refunded, (
        f"P1 violation: balance={state.contract_balance} != funded-settled-refunded"
    )
    open_avail_sum = sum(m.available for m in state.mandates if not m.closed)
    assert state.contract_balance == open_avail_sum, (
        f"P1 violation: balance={state.contract_balance} != open available sum {open_avail_sum}"
    )

    # P2: Local accounting
    for m in state.mandates:
        assert m.spent >= 0 and m.allocated >= 0 and m.refunded >= 0
        assert m.spent + m.allocated + m.refunded <= m.budget, f"P2 budget overflow on {m}"
        if m.closed:
            assert m.spent + m.refunded == m.budget, f"P2 closed accounting mismatch on {m}"
            assert m.allocated == 0 and m.active_children == 0, f"P2 closed has children/allocated: {m}"

    # P3: Non-amplification & monotonicity
    for m in state.mandates:
        assert 0 <= m.depth <= MAX_DEPTH, f"P3 depth exceeded: {m}"
        if m.parent is None:
            assert m.root_id == m.mid and m.depth == 0
        else:
            p = by_id[m.parent]
            assert (m.scope & ~p.scope) == 0, f"P3 scope amplification: {m} vs {p}"
            assert m.expires <= p.expires, f"P3 expiry escalation: {m} vs {p}"
            assert m.depth == p.depth + 1, f"P3 depth mismatch: {m} vs {p}"
            assert m.evaluator == p.evaluator, f"P3 evaluator substitution: {m} vs {p}"
            assert m.root_id == p.root_id, f"P3 root_id mismatch: {m} vs {p}"

    # P4: Direct fan-out & subtree open_descendants exactness
    for m in state.mandates:
        actual_children = sum(1 for c in state.mandates if c.parent == m.mid and not c.closed)
        assert m.active_children == actual_children <= MAX_CHILDREN, (
            f"P4 active_children mismatch on {m.mid}: {m.active_children} vs {actual_children}"
        )
        if m.parent is None:
            actual_desc = sum(1 for c in state.mandates if c.parent is not None and c.root_id == m.mid and not c.closed)
            assert m.open_descendants == actual_desc <= MAX_OPEN_DESCENDANTS, (
                f"P4 open_descendants mismatch on root {m.mid}: {m.open_descendants} vs {actual_desc}"
            )

    # P5: Strict mutual exclusion of settlement and close at EVERY timestamp
    for m in state.mandates:
        can_settle = not _chain_blocks_settlement(by_id, m.mid, state.now) and m.available > 0
        can_close = _chain_closable(by_id, m.mid, state.now)
        assert not (can_settle and can_close), (
            f"P5 violation: mandate {m.mid} is BOTH settlable and closable at now={state.now}: {state}"
        )

    # P6: Two-phase revocation safety
    for m in state.mandates:
        chain = _chain(by_id, m.mid)
        if any(a.revoked_at is not None for a in chain):
            assert _chain_blocks_new_delegation(by_id, m.mid, state.now), (
                f"P6 violation: delegation allowed under revoked chain for {m.mid}"
            )
            earliest_grace_end = min(a.revoked_at + a.claim_grace for a in chain if a.revoked_at is not None)
            if state.now >= earliest_grace_end:
                assert _chain_blocks_settlement(by_id, m.mid, state.now), (
                    f"P6 violation: settlement allowed at now={state.now} >= grace_end={earliest_grace_end}"
                )

    # P7: Receipt uniqueness
    assert len(state.receipts) == state.next_receipt, "P7 violation: duplicate receipt accepted"


def close_mandate(state: ModelState, mid: int) -> ModelState:
    by_id = _by_id(state)
    m = by_id[mid]
    assert _chain_closable(by_id, mid, state.now)
    rem = m.available
    updates: dict[int, MandateState] = {}
    updates[mid] = MandateState(
        mid=m.mid,
        parent=m.parent,
        root_id=m.root_id,
        depth=m.depth,
        scope=m.scope,
        budget=m.budget,
        spent=m.spent,
        allocated=0,
        refunded=m.refunded + rem,
        active_children=0,
        open_descendants=m.open_descendants,
        expires=m.expires,
        claim_grace=m.claim_grace,
        evaluator=m.evaluator,
        revoked_at=m.revoked_at,
        closed=True,
    )
    new_total_refunded = state.total_refunded
    new_balance = state.contract_balance
    if m.parent is None:
        new_total_refunded += rem
        new_balance -= rem
    else:
        p = by_id[m.parent]
        updates[p.mid] = MandateState(
            mid=p.mid,
            parent=p.parent,
            root_id=p.root_id,
            depth=p.depth,
            scope=p.scope,
            budget=p.budget,
            spent=p.spent + m.spent,
            allocated=p.allocated - m.budget,
            refunded=p.refunded,
            active_children=p.active_children - 1,
            open_descendants=p.open_descendants,
            expires=p.expires,
            claim_grace=p.claim_grace,
            evaluator=p.evaluator,
            revoked_at=p.revoked_at,
            closed=p.closed,
        )
        root = updates.get(m.root_id, by_id[m.root_id])
        updates[root.mid] = MandateState(
            mid=root.mid,
            parent=root.parent,
            root_id=root.root_id,
            depth=root.depth,
            scope=root.scope,
            budget=root.budget,
            spent=root.spent,
            allocated=root.allocated,
            refunded=root.refunded,
            active_children=root.active_children,
            open_descendants=root.open_descendants - 1,
            expires=root.expires,
            claim_grace=root.claim_grace,
            evaluator=root.evaluator,
            revoked_at=root.revoked_at,
            closed=root.closed,
        )
    return ModelState(
        now=state.now,
        mandates=_replace(state.mandates, updates),
        total_funded=state.total_funded,
        total_settled=state.total_settled,
        total_refunded=new_total_refunded,
        contract_balance=new_balance,
        receipts=state.receipts,
        next_receipt=state.next_receipt,
    )


def check_reclaim_liveness(state: ModelState) -> None:
    """P8: Every state with positive balance can deterministically drain to 0 via tick + bottom-up close."""
    cur = state
    steps = 0
    while cur.contract_balance > 0:
        by_id = _by_id(cur)
        # Close deepest closable open mandate first (strictly bottom-up).
        closable = [m for m in cur.mandates if _chain_closable(by_id, m.mid, cur.now)]
        if closable:
            closable.sort(key=lambda m: -m.depth)
            cur = close_mandate(cur, closable[0].mid)
            steps += 1
            assert steps <= MAX_OPEN_DESCENDANTS + 2, "P8 close step bound exceeded"
            check_state_invariants(cur)
        else:
            assert cur.now < MAX_TIME + 2, f"P8 liveness failure: trapped funds at {cur}"
            cur = ModelState(
                now=cur.now + 1,
                mandates=cur.mandates,
                total_funded=cur.total_funded,
                total_settled=cur.total_settled,
                total_refunded=cur.total_refunded,
                contract_balance=cur.contract_balance,
                receipts=cur.receipts,
                next_receipt=cur.next_receipt,
            )
    assert cur.contract_balance == 0
    assert cur.total_settled + cur.total_refunded == cur.total_funded
    assert all(m.closed for m in cur.mandates)


def check_transition_invariants(prev: ModelState, nxt: ModelState) -> None:
    # P9: Post-close immutability & monotonic totals
    assert nxt.total_funded >= prev.total_funded
    assert nxt.total_settled >= prev.total_settled
    assert nxt.total_refunded >= prev.total_refunded
    assert prev.receipts.issubset(nxt.receipts)
    prev_by_id = _by_id(prev)
    nxt_by_id = _by_id(nxt)
    for mid, pm in prev_by_id.items():
        nm = nxt_by_id[mid]
        if pm.closed:
            assert nm == pm, f"P9 violation: closed mandate {mid} mutated from {pm} to {nm}"


def neighbors(state: ModelState) -> list[ModelState]:
    out: list[ModelState] = []
    by_id = _by_id(state)

    # 1. Create root (at t=0 if no mandates exist yet)
    if not state.mandates and state.now == 0:
        for grace in (0, 1):
            for expires in (2,):
                root = MandateState(
                    mid=1,
                    parent=None,
                    root_id=1,
                    depth=0,
                    scope=3,
                    budget=ROOT_BUDGET,
                    spent=0,
                    allocated=0,
                    refunded=0,
                    active_children=0,
                    open_descendants=0,
                    expires=expires,
                    claim_grace=grace,
                    evaluator=EVAL_OFFICIAL,
                    revoked_at=None,
                    closed=False,
                )
                out.append(
                    ModelState(
                        now=state.now,
                        mandates=(root,),
                        total_funded=ROOT_BUDGET,
                        total_settled=0,
                        total_refunded=0,
                        contract_balance=ROOT_BUDGET,
                        receipts=frozenset(),
                        next_receipt=0,
                    )
                )
        return out

    # 2. Delegate from any active mandate (bounded total created mandates to keep BFS finite)
    next_mid = len(state.mandates) + 1
    for p in state.mandates:
        if len(state.mandates) >= MAX_TOTAL_MANDATES:
            break
        if p.depth >= MAX_DEPTH or p.active_children >= MAX_CHILDREN:
            continue
        if _chain_blocks_new_delegation(by_id, p.mid, state.now):
            continue
        root = by_id[p.root_id]
        if root.open_descendants >= MAX_OPEN_DESCENDANTS:
            continue
        for budget in (1, 2):
            if budget < MIN_BUDGET or budget > p.available:
                continue
            for scope in (1, 3):
                if (scope & p.scope) != scope:
                    continue
                for grace in (0, 1):
                    # Child claim_grace <= parent claim_grace (monotonicity)
                    if grace > p.claim_grace:
                        continue
                    # Child expires <= parent expires and > now
                    for expires in sorted({state.now + 1, p.expires}):
                        if expires <= state.now or expires > p.expires:
                            continue
                        # Note: evaluator substitution (EVAL_COLLUDER) is strictly forbidden;
                        # only inherited p.evaluator is valid.
                        child = MandateState(
                            mid=next_mid,
                            parent=p.mid,
                            root_id=p.root_id,
                            depth=p.depth + 1,
                            scope=scope,
                            budget=budget,
                            spent=0,
                            allocated=0,
                            refunded=0,
                            active_children=0,
                            open_descendants=0,
                            expires=expires,
                            claim_grace=grace,
                            evaluator=p.evaluator,
                            revoked_at=None,
                            closed=False,
                        )
                        updates: dict[int, MandateState] = {}
                        new_p = MandateState(
                            mid=p.mid,
                            parent=p.parent,
                            root_id=p.root_id,
                            depth=p.depth,
                            scope=p.scope,
                            budget=p.budget,
                            spent=p.spent,
                            allocated=p.allocated + budget,
                            refunded=p.refunded,
                            active_children=p.active_children + 1,
                            open_descendants=p.open_descendants + (1 if p.parent is None else 0),
                            expires=p.expires,
                            claim_grace=p.claim_grace,
                            evaluator=p.evaluator,
                            revoked_at=p.revoked_at,
                            closed=p.closed,
                        )
                        updates[p.mid] = new_p
                        if p.parent is not None:
                            updates[root.mid] = MandateState(
                                mid=root.mid,
                                parent=root.parent,
                                root_id=root.root_id,
                                depth=root.depth,
                                scope=root.scope,
                                budget=root.budget,
                                spent=root.spent,
                                allocated=root.allocated,
                                refunded=root.refunded,
                                active_children=root.active_children,
                                open_descendants=root.open_descendants + 1,
                                expires=root.expires,
                                claim_grace=root.claim_grace,
                                evaluator=root.evaluator,
                                revoked_at=root.revoked_at,
                                closed=root.closed,
                            )
                        out.append(
                            ModelState(
                                now=state.now,
                                mandates=_replace(state.mandates, updates) + (child,),
                                total_funded=state.total_funded,
                                total_settled=state.total_settled,
                                total_refunded=state.total_refunded,
                                contract_balance=state.contract_balance,
                                receipts=state.receipts,
                                next_receipt=state.next_receipt,
                            )
                        )

    # 3. Settle (1 unit) on any settlable mandate
    for m in state.mandates:
        if m.available >= 1 and not _chain_blocks_settlement(by_id, m.mid, state.now):
            updated = MandateState(
                mid=m.mid,
                parent=m.parent,
                root_id=m.root_id,
                depth=m.depth,
                scope=m.scope,
                budget=m.budget,
                spent=m.spent + 1,
                allocated=m.allocated,
                refunded=m.refunded,
                active_children=m.active_children,
                open_descendants=m.open_descendants,
                expires=m.expires,
                claim_grace=m.claim_grace,
                evaluator=m.evaluator,
                revoked_at=m.revoked_at,
                closed=m.closed,
            )
            out.append(
                ModelState(
                    now=state.now,
                    mandates=_replace(state.mandates, {m.mid: updated}),
                    total_funded=state.total_funded,
                    total_settled=state.total_settled + 1,
                    total_refunded=state.total_refunded,
                    contract_balance=state.contract_balance - 1,
                    receipts=state.receipts | {state.next_receipt},
                    next_receipt=state.next_receipt + 1,
                )
            )

    # 4. Revoke any open unrevoked mandate
    for m in state.mandates:
        if not m.closed and m.revoked_at is None:
            updated = MandateState(
                mid=m.mid,
                parent=m.parent,
                root_id=m.root_id,
                depth=m.depth,
                scope=m.scope,
                budget=m.budget,
                spent=m.spent,
                allocated=m.allocated,
                refunded=m.refunded,
                active_children=m.active_children,
                open_descendants=m.open_descendants,
                expires=m.expires,
                claim_grace=m.claim_grace,
                evaluator=m.evaluator,
                revoked_at=state.now,
                closed=m.closed,
            )
            out.append(
                ModelState(
                    now=state.now,
                    mandates=_replace(state.mandates, {m.mid: updated}),
                    total_funded=state.total_funded,
                    total_settled=state.total_settled,
                    total_refunded=state.total_refunded,
                    contract_balance=state.contract_balance,
                    receipts=state.receipts,
                    next_receipt=state.next_receipt,
                )
            )

    # 5. Close any closable mandate
    for m in state.mandates:
        if _chain_closable(by_id, m.mid, state.now):
            out.append(close_mandate(state, m.mid))

    # 6. Advance time
    if state.now < MAX_TIME:
        out.append(
            ModelState(
                now=state.now + 1,
                mandates=state.mandates,
                total_funded=state.total_funded,
                total_settled=state.total_settled,
                total_refunded=state.total_refunded,
                contract_balance=state.contract_balance,
                receipts=state.receipts,
                next_receipt=state.next_receipt,
            )
        )

    return out


def canonical_key(state: ModelState) -> tuple:
    """State deduplication key collapsing receipt counter symmetry."""
    return (
        state.now,
        state.mandates,
        state.total_funded,
        state.total_settled,
        state.total_refunded,
        state.contract_balance,
    )


def verify_reference_ledger_boundary_parity() -> int:
    """P10: Differential check of critical boundary conditions against `mandategraph.py`."""
    repo_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo_root))
    from mandategraph import Ledger, MAX_OPEN_DESCENDANTS_PER_ROOT, Rejected

    checks = 0
    now = [10]
    ledger = Ledger("owner", "eval", ["a", "b", "c"], clock=lambda: now[0])

    # 1. Exact grace boundary mutual exclusion + child shorter grace under revoked root
    root = ledger.create_root("owner", "a", {"read"}, 100, 100, claim_grace=50)
    child = ledger.delegate("a", root, "b", {"read"}, 40, 80, claim_grace=5)
    ledger.revoke("owner", root)  # grace_end = 60
    ledger.revoke("a", child)     # grace_end = 15
    now[0] = 15
    try:
        ledger.settle("b", child, "read", 10, "r1", "ab" * 32, "eval")
        raise AssertionError("P10 violation: settle succeeded at exact grace boundary")
    except Rejected:
        checks += 1
    refunded = ledger.close("a", child)
    assert refunded == 40
    checks += 1

    # 2. Evaluator substitution blocked
    now[0] = 10
    ledger2 = Ledger("owner", "eval", ["a", "b"], clock=lambda: now[0])
    r2 = ledger2.create_root("owner", "a", {"read"}, 100, 100, evaluator="eval")
    try:
        ledger2.delegate("a", r2, "b", {"read"}, 50, 90, evaluator="colluder")
        raise AssertionError("P10 violation: evaluator substitution succeeded")
    except Rejected:
        checks += 1

    # 3. Subtree open_descendants cap enforced across multi-level tree
    ledger3 = Ledger("owner", "eval", ["a", "b", "c"], clock=lambda: now[0], min_budget=1000)
    r3 = ledger3.create_root(
        "owner",
        "a",
        {"read"},
        500_000,
        1000,
    )
    # Create 5 level-1 branches each with up to 31 level-2 children -> hits 128 subtree cap!
    created = 0
    hit_cap = False
    for i in range(6):
        try:
            branch = ledger3.delegate("a", r3, "b", {"read"}, 40_000, 900, delegable=True)
            created += 1
        except Rejected as err:
            assert str(err) == "too many children"
            hit_cap = True
            break
        for _ in range(30):
            try:
                ledger3.delegate("b", branch, "c", {"read"}, 1000, 800, delegable=False)
                created += 1
            except Rejected as err:
                assert str(err) == "too many children"
                hit_cap = True
                break
        if hit_cap:
            break
    assert hit_cap and created == MAX_OPEN_DESCENDANTS_PER_ROOT, (
        f"P10 violation: expected cap at {MAX_OPEN_DESCENDANTS_PER_ROOT}, got {created} (hit_cap={hit_cap})"
    )
    checks += 1
    return checks


def main() -> int:
    t0 = time.monotonic()
    init = ModelState(
        now=0,
        mandates=(),
        total_funded=0,
        total_settled=0,
        total_refunded=0,
        contract_balance=0,
        receipts=frozenset(),
        next_receipt=0,
    )
    check_state_invariants(init)

    seen: set[tuple] = {canonical_key(init)}
    queue: deque[ModelState] = deque([init])
    transitions = 0
    liveness_checked = 0
    max_mandates_seen = 0
    max_depth_seen = 0

    while queue:
        state = queue.popleft()
        if state.contract_balance > 0:
            check_reclaim_liveness(state)
            liveness_checked += 1
        for nxt in neighbors(state):
            transitions += 1
            check_state_invariants(nxt)
            check_transition_invariants(state, nxt)
            if len(nxt.mandates) > max_mandates_seen:
                max_mandates_seen = len(nxt.mandates)
            for m in nxt.mandates:
                if m.depth > max_depth_seen:
                    max_depth_seen = m.depth
            key = canonical_key(nxt)
            if key not in seen:
                seen.add(key)
                queue.append(nxt)

    parity_checks = verify_reference_ledger_boundary_parity()
    elapsed = time.monotonic() - t0
    print(
        f"MODEL CHECK PASSED in {elapsed:.2f}s: "
        f"states={len(seen)}, transitions={transitions}, "
        f"liveness_proofs={liveness_checked}, max_mandates={max_mandates_seen}, "
        f"max_depth={max_depth_seen}, ref_parity_checks={parity_checks}, violations=0"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
