"""Local v2 reference model. Actor names are NOT authenticated identities."""
from dataclasses import dataclass, asdict
from threading import RLock
from time import time
from uuid import uuid4
import hashlib
import json


class Rejected(ValueError):
    pass


MAX_DEPTH = 8
MAX_CHILDREN_PER_MANDATE = 32
MAX_OPEN_DESCENDANTS_PER_ROOT = 128
MIN_MANDATE_BUDGET = 1_000
MAX_CLAIM_GRACE_SEC = 86_400


def require(ok, message):
    if not ok:
        raise Rejected(message)


def amount(n, minimum=1):
    require(
        type(n) is int and n >= minimum,
        'amount must be a positive integer in microCCD' if minimum == 1 else f'amount below minimum budget ({minimum})',
    )


@dataclass
class Mandate:
    id: str
    parent: str | None
    issuer: str
    holder: str
    evaluator: str
    scope: frozenset[str]
    budget: int
    expires: int
    delegable: bool
    settled: int = 0
    refunded: int = 0
    allocated: int = 0
    active_children: int = 0
    open_descendants: int = 0
    claim_grace: int = 0
    revoked_at: int | None = None
    closed: bool = False

    @property
    def spent(self):
        return self.settled

    @property
    def revoked(self):
        return self.revoked_at is not None

    @property
    def available(self):
        return self.budget - self.settled - self.refunded - self.allocated


class Ledger:
    def __init__(self, owner, evaluator, agents, clock=time, min_budget=1):
        self.owner, self.evaluator = owner, evaluator
        self.agents = frozenset(agents)  # fixture allowlist, not registry verification
        self.clock = clock
        self.min_budget = min_budget
        self._nodes, self._events, self._settled = {}, [], set()
        self.total_funded = 0
        self.total_settled = 0
        self.total_refunded = 0
        self._lock = RLock()

    def _event(self, kind, **data):
        event = dict(
            seq=len(self._events),
            kind=kind,
            previous=self._events[-1]['hash'] if self._events else '0' * 64,
            **data,
        )
        event['hash'] = hashlib.sha256(json.dumps(event, sort_keys=True).encode()).hexdigest()
        self._events.append(event)

    def _delegation_active(self, key):
        require(key in self._nodes, 'unknown mandate')
        now = self.clock()
        n = self._nodes[key]
        while n:
            require(
                n.revoked_at is None and not n.closed and now < n.expires,
                'mandate or ancestor inactive',
            )
            n = self._nodes[n.parent] if n.parent else None
        return self._nodes[key]

    def _settlement_ended(self, node, now):
        if node.closed or now >= node.expires:
            return True
        if node.revoked_at is not None and now >= node.revoked_at + node.claim_grace:
            return True
        return False

    def _root_of(self, key):
        current = key
        while self._nodes[current].parent is not None:
            current = self._nodes[current].parent
        return current

    def _settlement_active(self, key):
        require(key in self._nodes, 'unknown mandate')
        now = self.clock()
        n = self._nodes[key]
        while n:
            require(not self._settlement_ended(n, now), 'mandate or ancestor inactive')
            n = self._nodes[n.parent] if n.parent else None
        return self._nodes[key]

    def _create(self, parent, issuer, holder, evaluator, scope, budget, expires, delegable, claim_grace):
        amount(budget, self.min_budget)
        require(holder in self.agents, 'agent not allowlisted')
        require(type(expires) is int and expires > self.clock(), 'invalid expiration')
        require(
            type(claim_grace) is int and 0 <= claim_grace <= MAX_CLAIM_GRACE_SEC,
            'claim grace exceeded',
        )
        require(bool(scope) and all(isinstance(s, str) and s for s in scope), 'invalid scope')
        key = uuid4().hex
        self._nodes[key] = Mandate(
            id=key,
            parent=parent,
            issuer=issuer,
            holder=holder,
            evaluator=evaluator,
            scope=frozenset(scope),
            budget=budget,
            expires=expires,
            delegable=delegable,
            claim_grace=claim_grace,
        )
        self._event(
            'created',
            id=key,
            parent=parent,
            issuer=issuer,
            holder=holder,
            evaluator=evaluator,
            scope=sorted(scope),
            budget=budget,
            expires=expires,
            claim_grace=claim_grace,
            delegable=delegable,
        )
        return key

    def create_root(self, actor, holder, scope, budget, expires, delegable=True, evaluator=None, claim_grace=0):
        with self._lock:
            require(actor == self.owner, 'owner required')
            key = self._create(
                None,
                actor,
                holder,
                evaluator or self.evaluator,
                frozenset(scope),
                budget,
                expires,
                delegable,
                claim_grace,
            )
            self.total_funded += budget
            return key

    def delegate(
        self,
        actor,
        parent,
        holder,
        scope,
        budget,
        expires,
        delegable=False,
        evaluator=None,
        claim_grace=None,
    ):
        with self._lock:
            p = self._delegation_active(parent)
            scope = frozenset(scope)
            amount(budget, self.min_budget)
            require(actor == p.holder and p.delegable, 'delegation not authorized')
            require(scope <= p.scope, 'scope escalation')
            require(expires <= p.expires, 'expiration escalation')
            require(budget <= p.available, 'budget exceeded')
            require(p.active_children < MAX_CHILDREN_PER_MANDATE, 'too many children')
            root_key = self._root_of(parent)
            require(
                self._nodes[root_key].open_descendants < MAX_OPEN_DESCENDANTS_PER_ROOT,
                'too many children',
            )
            require(self._depth(parent) < MAX_DEPTH, 'depth exceeded')
            require(
                evaluator is None or evaluator == p.evaluator,
                'evaluator substitution not authorized',
            )
            grace = p.claim_grace if claim_grace is None else claim_grace
            require(type(grace) is int and 0 <= grace <= p.claim_grace, 'claim grace exceeded')
            key = self._create(
                parent,
                actor,
                holder,
                p.evaluator,
                scope,
                budget,
                expires,
                delegable,
                grace,
            )
            p.allocated += budget
            p.active_children += 1
            self._nodes[root_key].open_descendants += 1
            return key

    def settle(self, actor, key, operation, cost, receipt, evidence_hash, approved_by):
        """Record a simulated payout, not transfer funds. Trusted evaluator fixture."""
        with self._lock:
            n = self._settlement_active(key)
            amount(cost)
            require(actor == n.holder, 'holder required')
            require(approved_by == n.evaluator, 'evaluator approval required')
            require(operation in n.scope, 'operation outside scope')
            require(cost <= n.available, 'budget exceeded')
            require(
                isinstance(receipt, str) and bool(receipt) and receipt not in self._settled,
                'duplicate or invalid receipt',
            )
            require(
                isinstance(evidence_hash, str)
                and len(evidence_hash) == 64
                and all(c in '0123456789abcdef' for c in evidence_hash),
                'invalid evidence hash',
            )
            n.settled += cost
            self._settled.add(receipt)
            self.total_settled += cost
            self._event(
                'settled',
                id=key,
                operation=operation,
                cost=cost,
                receipt=receipt,
                evidence_hash=evidence_hash,
                evaluator=approved_by,
            )

    def revoke(self, actor, key):
        with self._lock:
            require(key in self._nodes, 'unknown mandate')
            n = self._nodes[key]
            require(actor in (self.owner, n.issuer), 'issuer or owner required')
            require(n.revoked_at is None and not n.closed, 'already revoked')
            now = int(self.clock())
            n.revoked_at = now
            self._event('revoked', id=key, actor=actor, revoked_at=now)

    def _depth(self, key):
        depth = 0
        seen = set()
        current = key
        while current is not None:
            require(current not in seen, 'depth exceeded')
            seen.add(current)
            depth += 1
            require(depth <= MAX_DEPTH, 'depth exceeded')
            current = self._nodes[current].parent
        return depth

    def _closable(self, key):
        now = self.clock()
        current = key
        seen = set()
        while current is not None:
            if current in seen:
                return True
            seen.add(current)
            node = self._nodes[current]
            if self._settlement_ended(node, now):
                return True
            current = node.parent
        return False

    def close(self, actor, key):
        """Release an inactive mandate once any revocation grace window has elapsed."""
        with self._lock:
            require(key in self._nodes, 'unknown mandate')
            node = self._nodes[key]
            require(actor in (self.owner, node.issuer), 'issuer or owner required')
            require(not node.closed, 'already revoked')
            require(node.allocated == 0 and node.active_children == 0, 'children outstanding')
            require(self._closable(key), 'not closable')
            released = node.available
            if node.parent is not None:
                root_key = self._root_of(key)
                parent = self._nodes[node.parent]
                require(not parent.closed, 'inactive')
                require(parent.allocated >= node.budget, 'budget exceeded')
                parent.allocated -= node.budget
                parent.active_children -= 1
                parent.settled += node.settled
                self._nodes[root_key].open_descendants -= 1
                require(
                    parent.settled + parent.refunded + parent.allocated <= parent.budget,
                    'budget exceeded',
                )
                node.closed = True
                self._event('closed', id=key, released=released, refunded_to_owner=False)
            else:
                require(node.open_descendants == 0, 'children outstanding')
                node.refunded += released
                node.closed = True
                self.total_refunded += released
                self._event('closed', id=key, released=released, refunded_to_owner=True)
            return released

    def totals(self):
        with self._lock:
            return {
                'total_funded': self.total_funded,
                'total_settled': self.total_settled,
                'total_refunded': self.total_refunded,
                'balance': self.total_funded - self.total_settled - self.total_refunded,
            }

    def snapshot(self):
        with self._lock:
            return {
                'mandates': [
                    dict(
                        asdict(n),
                        scope=sorted(n.scope),
                        spent=n.spent,
                        revoked=n.revoked,
                        available=n.available,
                    )
                    for n in self._nodes.values()
                ],
                'totals': self.totals(),
                'events': json.loads(json.dumps(self._events)),
            }
