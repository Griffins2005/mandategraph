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
        root = next(mandate for mandate in self.l.snapshot()['mandates'] if mandate['id'] == self.r)
        self.assertTrue(root['closed'])
        self.assertEqual(root['spent'], 100)

    def test_failed_request_unchanged(self):
        before=self.l.snapshot()
        with self.assertRaises(Rejected): self.child(holder='unknown')
        self.assertEqual(before,self.l.snapshot())
if __name__=='__main__': unittest.main()
