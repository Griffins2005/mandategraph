"""Local reference model. Actor names are NOT authenticated identities."""
from dataclasses import dataclass, asdict
from threading import RLock
from time import time
from uuid import uuid4
import hashlib, json

class Rejected(ValueError): pass

MAX_DEPTH = 8

def require(ok, message):
    if not ok: raise Rejected(message)

def amount(n):
    require(type(n) is int and n > 0, 'amount must be a positive integer in microCCD')

@dataclass
class Mandate:
    id: str
    parent: str | None
    issuer: str
    holder: str
    scope: frozenset[str]
    budget: int
    expires: int
    delegable: bool
    spent: int = 0
    allocated: int = 0
    revoked: bool = False
    closed: bool = False

    @property
    def available(self): return self.budget - self.spent - self.allocated

class Ledger:
    def __init__(self, owner, evaluator, agents, clock=time):
        self.owner, self.evaluator = owner, evaluator
        self.agents = frozenset(agents)  # fixture allowlist, not registry verification
        self.clock = clock
        self._nodes, self._events, self._settled = {}, [], set()
        self._lock = RLock()

    def _event(self, kind, **data):
        event = dict(seq=len(self._events), kind=kind, previous=self._events[-1]['hash'] if self._events else '0'*64, **data)
        event['hash'] = hashlib.sha256(json.dumps(event, sort_keys=True).encode()).hexdigest()
        self._events.append(event)

    def _active(self, key):
        require(key in self._nodes, 'unknown mandate')
        n = self._nodes[key]
        while n:
            require(not n.revoked and not n.closed and self.clock() < n.expires, 'mandate or ancestor inactive')
            n = self._nodes[n.parent] if n.parent else None
        return self._nodes[key]

    def _create(self, parent, issuer, holder, scope, budget, expires, delegable):
        amount(budget)
        require(holder in self.agents, 'agent not allowlisted')
        require(type(expires) is int and expires > self.clock(), 'invalid expiration')
        require(bool(scope) and all(isinstance(s,str) and s for s in scope), 'invalid scope')
        key = uuid4().hex
        self._nodes[key] = Mandate(key,parent,issuer,holder,frozenset(scope),budget,expires,delegable)
        self._event('created', id=key,parent=parent,issuer=issuer,holder=holder,scope=sorted(scope),budget=budget,expires=expires,delegable=delegable)
        return key

    def create_root(self, actor, holder, scope, budget, expires, delegable=True):
        with self._lock:
            require(actor == self.owner, 'owner required')
            return self._create(None, actor, holder, frozenset(scope),budget,expires,delegable)

    def delegate(self, actor, parent, holder, scope, budget, expires, delegable=False):
        with self._lock:
            p = self._active(parent); scope = frozenset(scope)
            amount(budget)
            require(actor == p.holder and p.delegable, 'delegation not authorized')
            require(scope <= p.scope, 'scope escalation')
            require(expires <= p.expires, 'expiration escalation')
            require(budget <= p.available, 'budget exceeded')
            require(self._depth(parent) < MAX_DEPTH, 'depth exceeded')
            key = self._create(parent,actor,holder,scope,budget,expires,delegable)
            p.allocated += budget
            return key

    def settle(self, actor, key, operation, cost, receipt, evidence_hash, approved_by):
        """Record a simulated payout, not transfer funds. Trusted evaluator fixture."""
        with self._lock:
            n = self._active(key); amount(cost)
            require(actor == n.holder, 'holder required')
            require(approved_by == self.evaluator, 'evaluator approval required')
            require(operation in n.scope, 'operation outside scope')
            require(cost <= n.available, 'budget exceeded')
            require(isinstance(receipt,str) and bool(receipt) and receipt not in self._settled, 'duplicate or invalid receipt')
            require(isinstance(evidence_hash,str) and len(evidence_hash)==64 and all(c in '0123456789abcdef' for c in evidence_hash), 'invalid evidence hash')
            n.spent += cost; self._settled.add(receipt)
            self._event('settled', id=key, operation=operation,cost=cost,receipt=receipt,evidence_hash=evidence_hash,evaluator=approved_by)

    def revoke(self, actor, key):
        with self._lock:
            require(key in self._nodes, 'unknown mandate')
            n = self._nodes[key]
            require(actor in (self.owner,n.issuer), 'issuer or owner required')
            require(not n.revoked and not n.closed, 'already revoked')
            n.revoked = True; self._event('revoked',id=key,actor=actor)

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

    def _chain_inactive(self, key):
        current = key
        seen = set()
        while current is not None:
            if current in seen:
                return True
            seen.add(current)
            node = self._nodes[current]
            if node.revoked or node.closed or self.clock() >= node.expires:
                return True
            current = node.parent
        return False

    def close(self, actor, key):
        """Release an inactive mandate. A root refunds its remaining balance."""
        with self._lock:
            require(key in self._nodes, 'unknown mandate')
            node = self._nodes[key]
            require(actor in (self.owner, node.issuer), 'issuer or owner required')
            require(not node.closed, 'already revoked')
            require(node.allocated == 0, 'children outstanding')
            require(self._chain_inactive(key), 'not closable')
            released = node.available
            if node.parent is not None:
                parent = self._nodes[node.parent]
                require(not parent.closed, 'inactive')
                require(parent.allocated >= node.budget, 'budget exceeded')
                parent.allocated -= node.budget
                parent.spent += node.spent
                require(parent.spent + parent.allocated <= parent.budget, 'budget exceeded')
                node.revoked = True
                node.closed = True
                self._event('closed', id=key, released=released, refunded_to_owner=False)
            else:
                node.spent += released
                node.revoked = True
                node.closed = True
                self._event('closed', id=key, released=released, refunded_to_owner=True)
            return released

    def snapshot(self):
        with self._lock:
            return {'mandates':[dict(asdict(n),scope=sorted(n.scope),available=n.available) for n in self._nodes.values()], 'events':json.loads(json.dumps(self._events))}
