from mandategraph import Ledger, Rejected
from time import time
import hashlib, json
l=Ledger('organization','evaluator',['research','data','analysis'])
expiry=int(time())+3600
r=l.create_root('organization','research',{'read','analyze'},100_000_000,expiry)
d=l.delegate('research',r,'data',{'read'},25_000_000,expiry)
a=l.delegate('research',r,'analysis',{'analyze'},35_000_000,expiry)
try: l.delegate('research',r,'data',{'read'},50_000_000,expiry)
except Rejected as e: print('Blocked:',e)
l.settle('data',d,'read',25_000_000,'demo-1',hashlib.sha256(b'demo output').hexdigest(),'evaluator')
print(json.dumps(l.snapshot(),indent=2))
