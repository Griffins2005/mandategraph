# Deployment

Network: Concordium testnet, `grpc.testnet.concordium.com:20000`.

Contract: `<13175, 0>`, local name `mandategraph`.

Module: `68085a301436910f6ad3b969804b5c7b0e4c08f954d11541a66f4abef9f17749`.

Owner, evaluator, and holder: `3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg`.

Explorer: https://testnet.ccdscan.io/?dcount=1&dentity=contract&dcontractAddressIndex=13175&dcontractAddressSubIndex=0

Current balance, re-read from the node: **0 CCD**. The tree is closed.

## Transactions

| Result | Call | Hash | Fee |
| --- | --- | --- | --- |
| Success | Deploy module | `1dfcd53081e5e8b06b456e66fe97584127f03ccb00e3d421966b7c71fa63be0e` | 420.75 CCD |
| Success | Init | `632cc22323be04fca1b532c9f0a30b0207938a0d9a045e4744c975276203f0ae` | 8.82 CCD |
| Success | registerAgent | `1abfe0896f01a84dc1b1b024751020d08b992009f5e1a42915c0f5839feeae50` | 8.19 CCD |
| Success | createRoot, 100 CCD | `2316876cc05dbc8dadcaea852486f4af18c8ab381599ed6cab6f174eb5847bf0` | 9.30 CCD |
| Success | delegate, 60 CCD | `7fb0dd750dcb640fc2a154f41481712a410eb7ae0177ce20a508b9fa91d95e5e` | 11.19 CCD |
| Rejected, code -15 | delegate, 50 CCD | `a819c68331c04bface3fa93a84329d503420b928995da2d5a31f093ebd295ff4` | 5.61 CCD |
| Success | settle, 25 CCD on mandate 2 | `90ba244928488404c2f2767c730dd9179a1c3f0914cd6d6ead1aaae580bd5821` | 13.84 CCD |
| Success | revoke mandate 1 | `ba83c4956cf9529b56353f02198b99fc2f9e6161a611329eb5f0725e9249c8ab` | 8.73 CCD |
| Success | close mandate 2 | `2c69df9a3d77f00a82582bd15dfd9e25f64f53efa65ac4fd3d53377f756b2b6d` | 10.06 CCD |
| Success | close mandate 1, refund 75 CCD | `45f9d52ff8950e0387935fb08d49bea0f7d8fd23ac06bde1208e09f4f20025ff` | 11.10 CCD |

Fees were paid by the account. The 25 CCD settlement and the 75 CCD refund came out of the contract.

## End state

Mandate 1, the root: budget 100 CCD, spent 100 CCD, reserved 0, closed and revoked. The 100 CCD is 25 CCD paid to the holder plus 75 CCD refunded to the owner.

Mandate 2, the child: budget 60 CCD, spent 25 CCD, scope read, closed and revoked. Its unused 35 CCD reservation was returned to the root before the refund.

Do not run `deploy.sh` again. It would fund another root. `refund.sh` is safe to repeat: steps that are already done are skipped.

## Run

```sh
cd frontend && npm install && npm run dev
cd backend && .venv/bin/python -m unittest discover -s tests -v
cd backend && .venv/bin/uvicorn app.main:app --port 8000
cd contracts/mandate && cargo concordium test --out mandate.wasm.v1
python3 -m unittest discover -s tests -v && python3 demo.py
```

The page is http://localhost:5173. API docs are http://127.0.0.1:8000/docs after the server is restarted onto the current code.
