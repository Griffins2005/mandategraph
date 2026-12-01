import unittest
from concurrent.futures import ThreadPoolExecutor
from mandategraph import Ledger, Rejected

class TestLedger(unittest.TestCase):
    def setUp(self):
        self.now=10
        self.l=Ledger('owner','judge',['a','b','c'],lambda:self.now)
        self.r=self.l.create_root('owner','a',{'read','analyze'},100,100)
    def child(self, **kw):
        args=dict(actor='a',parent=self.r,holder='b',scope={'read'},budget=60,expires=90,delegable=True); args.update(kw)
        return self.l.delegate(**args)
    def test_nested_budget(self):
        b=self.child(); self.l.delegate('b',b,'c',{'read'},40,80)
        with self.assertRaises(Rejected): self.l.delegate('b',b,'c',{'read'},21,80)
        with self.assertRaises(Rejected): self.child(budget=41)
    def test_scope(self):
        with self.assertRaises(Rejected): self.child(scope={'write'})
    def test_expiry_escalation(self):
        with self.assertRaises(Rejected): self.child(expires=101)
    def test_unregistered(self):
        with self.assertRaises(Rejected): self.child(holder='unknown')
    def test_unauthorized_actor(self):
        with self.assertRaises(Rejected): self.child(actor='c')
    def test_revoke_ancestor(self):
        b=self.child(); self.l.revoke('owner',self.r)
        with self.assertRaises(Rejected): self.l.delegate('b',b,'c',{'read'},1,80)
    def test_expired(self):
        self.now=100
        with self.assertRaises(Rejected): self.child()
    def test_settlement_replay(self):
        b=self.child(); args=('b',b,'read',20,'receipt','a'*64,'judge'); self.l.settle(*args)
        with self.assertRaises(Rejected): self.l.settle(*args)
        self.assertEqual(self.l.snapshot()['mandates'][1]['available'],40)
    def test_concurrent_reservations(self):
        def attempt(_):
            try: self.child(budget=60); return True
            except Rejected: return False
        with ThreadPoolExecutor(max_workers=8) as pool: results=list(pool.map(attempt,range(20)))
        self.assertEqual(sum(results),1)
    def test_invalid_amount(self):
        for x in (0,-1,True,1.5):
            with self.assertRaises(Rejected): self.child(budget=x)
    def test_no_delegation(self):
        b=self.child(delegable=False)
        with self.assertRaises(Rejected): self.l.delegate('b',b,'c',{'read'},1,80)
    def test_bad_evaluator(self):
        b=self.child()
        with self.assertRaises(Rejected): self.l.settle('b',b,'read',1,'r','a'*64,'b')
    def test_depth_is_bounded(self):
        parent = self.r
        for _ in range(7):
            parent = self.l.delegate('a', parent, 'a', {'read'}, 1, 90, delegable=True)
        with self.assertRaises(Rejected) as caught:
            self.l.delegate('a', parent, 'a', {'read'}, 1, 90, delegable=True)
        self.assertEqual(str(caught.exception), 'depth exceeded')

    def test_close_refunds_unspent_balance(self):
        child = self.child(budget=60, delegable=False)
        self.l.settle('b', child, 'read', 25, 'receipt', 'ab' * 32, 'judge')
        with self.assertRaises(Rejected):
            self.l.close('owner', self.r)
        self.l.revoke('owner', self.r)
        self.assertEqual(self.l.close('owner', child), 35)
        self.assertEqual(self.l.close('owner', self.r), 75)
        snap = self.l.snapshot()
        root = next(mandate for mandate in snap['mandates'] if mandate['id'] == self.r)
        self.assertTrue(root['closed'])
        self.assertEqual(root['settled'], 25)
        self.assertEqual(root['refunded'], 75)
        self.assertEqual(root['available'], 0)
        self.assertEqual(
            snap['totals'],
            {'total_funded': 100, 'total_settled': 25, 'total_refunded': 75, 'balance': 0},
        )

    def test_v2_two_phase_revocation_grace_window(self):
        root = self.l.create_root('owner', 'a', {'read'}, 100, 100, claim_grace=10)
        child = self.l.delegate('a', root, 'b', {'read'}, 60, 90, delegable=True)
        self.l.revoke('owner', root)
        # Delegation halts immediately on revoke.
        with self.assertRaises(Rejected):
            self.l.delegate('b', child, 'c', {'read'}, 10, 80)
        # Close blocked during grace window.
        with self.assertRaises(Rejected):
            self.l.close('owner', child)
        # Settlement still permitted inside grace window (now = 15 <= 10 + 10).
        self.now = 15
        self.l.settle('b', child, 'read', 20, 'grace-rcpt', 'cd' * 32, 'judge')
        # After grace window (now = 21 > 20), settlement fails and close succeeds.
        self.now = 21
        with self.assertRaises(Rejected):
            self.l.settle('b', child, 'read', 5, 'late-rcpt', 'cd' * 32, 'judge')
        self.assertEqual(self.l.close('owner', child), 40)
        self.assertEqual(self.l.close('owner', root), 80)

    def test_v2_fanout_and_min_budget_and_per_mandate_evaluator(self):
        from mandategraph import MAX_CHILDREN_PER_MANDATE, MIN_MANDATE_BUDGET

        strict = Ledger('owner', 'judge', ['a', 'b'], lambda: self.now, min_budget=MIN_MANDATE_BUDGET)
        with self.assertRaises(Rejected):
            strict.create_root('owner', 'a', {'read'}, 999, 100)
        root = strict.create_root('owner', 'a', {'read'}, 100_000, 100, evaluator='judge-2')
        for _ in range(MAX_CHILDREN_PER_MANDATE):
            strict.delegate('a', root, 'b', {'read'}, 1_000, 90)
        with self.assertRaises(Rejected) as caught:
            strict.delegate('a', root, 'b', {'read'}, 1_000, 90)
        self.assertEqual(str(caught.exception), 'too many children')
        # Child inherited 'judge-2', so default 'judge' cannot settle it.
        child_id = strict.snapshot()['mandates'][1]['id']
        with self.assertRaises(Rejected):
            strict.settle('b', child_id, 'read', 1_000, 'r1', 'ef' * 32, 'judge')
        strict.settle('b', child_id, 'read', 1_000, 'r1', 'ef' * 32, 'judge-2')

    def test_v2_orchestrator_cannot_substitute_evaluator(self):
        root = self.l.create_root('owner', 'a', {'read'}, 100, 100, evaluator='judge-official')
        # Orchestrator attempting to appoint a colluding evaluator must be rejected.
        with self.assertRaises(Rejected) as caught:
            self.l.delegate('a', root, 'b', {'read'}, 50, 90, evaluator='colluder')
        self.assertEqual(str(caught.exception), 'evaluator substitution not authorized')
        # Passing None or matching evaluator succeeds and preserves inheritance.
        child = self.l.delegate('a', root, 'b', {'read'}, 50, 90, evaluator='judge-official')
        node = next(m for m in self.l.snapshot()['mandates'] if m['id'] == child)
        self.assertEqual(node['evaluator'], 'judge-official')

    def test_v2_exact_grace_boundary_and_child_shorter_grace_closability(self):
        # AUD-03 regression: exact boundary now == revoked_at + grace blocks settle and allows close;
        # and child with shorter grace than revoked root is immediately closable once child grace ends.
        root = self.l.create_root('owner', 'a', {'read'}, 100, 500, claim_grace=100)
        child = self.l.delegate('a', root, 'b', {'read'}, 60, 400, claim_grace=5)
        self.l.revoke('owner', root)   # revoked_at = 10, root grace_end = 110
        self.l.revoke('a', child)      # revoked_at = 10, child grace_end = 15
        # At t = 14 (inside child grace): settle allowed, close rejected.
        self.now = 14
        with self.assertRaises(Rejected):
            self.l.close('a', child)
        self.l.settle('b', child, 'read', 10, 'rcpt-14', 'ab' * 32, 'judge')
        # At exact boundary t = 15 == 10 + 5: settle MUST fail and close MUST succeed (even though root grace is 110!).
        self.now = 15
        with self.assertRaises(Rejected):
            self.l.settle('b', child, 'read', 10, 'rcpt-15', 'ab' * 32, 'judge')
        self.assertEqual(self.l.close('a', child), 50)

    def test_failed_request_unchanged(self):
        before=self.l.snapshot()
        with self.assertRaises(Rejected): self.child(holder='unknown')
        self.assertEqual(before,self.l.snapshot())
if __name__=='__main__': unittest.main()
