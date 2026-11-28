OWNER = "3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg"
EVALUATOR = OWNER
AGENTS = {OWNER}
USED_RECEIPTS = {(17,) + (0,) * 31}

CONTRACT = {
    "index": 13175,
    "subindex": 0,
    "name": "mandategraph",
    "module": "68085a301436910f6ad3b969804b5c7b0e4c08f954d11541a66f4abef9f17749",
    "owner": OWNER,
    "evaluator": EVALUATOR,
}

TRANSACTIONS = [
    {"ok": True, "kind": "deploy", "hash": "1dfcd53081e5e8b06b456e66fe97584127f03ccb00e3d421966b7c71fa63be0e", "summary": "Module deployed", "detail": "420.75 CCD"},
    {"ok": True, "kind": "init", "hash": "632cc22323be04fca1b532c9f0a30b0207938a0d9a045e4744c975276203f0ae", "summary": "Contract 13175,0 initialized", "detail": "8.82 CCD"},
    {"ok": True, "kind": "registerAgent", "hash": "1abfe0896f01a84dc1b1b024751020d08b992009f5e1a42915c0f5839feeae50", "summary": "Owner registered as an agent", "detail": "8.19 CCD"},
    {"ok": True, "kind": "createRoot", "hash": "2316876cc05dbc8dadcaea852486f4af18c8ab381599ed6cab6f174eb5847bf0", "summary": "Root funded with 100 CCD", "detail": "9.30 CCD"},
    {"ok": True, "kind": "delegate", "hash": "7fb0dd750dcb640fc2a154f41481712a410eb7ae0177ce20a508b9fa91d95e5e", "summary": "Child reserved 60 CCD", "detail": "11.19 CCD"},
    {"ok": False, "kind": "delegate", "hash": "a819c68331c04bface3fa93a84329d503420b928995da2d5a31f093ebd295ff4", "summary": "50 CCD overspend rejected", "detail": "BudgetExceeded · code -15 · 5.61 CCD"},
    {"ok": True, "kind": "settle", "hash": "90ba244928488404c2f2767c730dd9179a1c3f0914cd6d6ead1aaae580bd5821", "summary": "Paid 25 CCD on mandate 2", "detail": "13.84 CCD"},
    {"ok": True, "kind": "revoke", "hash": "ba83c4956cf9529b56353f02198b99fc2f9e6161a611329eb5f0725e9249c8ab", "summary": "Root revoked", "detail": "8.73 CCD"},
    {"ok": True, "kind": "close", "hash": "2c69df9a3d77f00a82582bd15dfd9e25f64f53efa65ac4fd3d53377f756b2b6d", "summary": "Child closed, 35 CCD released", "detail": "10.06 CCD"},
    {"ok": True, "kind": "close", "hash": "45f9d52ff8950e0387935fb08d49bea0f7d8fd23ac06bde1208e09f4f20025ff", "summary": "Root closed, 75 CCD refunded", "detail": "11.10 CCD"},
]
