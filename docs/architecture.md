# Architecture

Financial enforcement lives in the Concordium contract. The backend and the page only read that state and apply the same rules before anyone is asked to sign.

```
Concordium testnet
  contract 13175,0  (mandate)
        │
        │  concordium-client
        ▼
frontend dev server          FastAPI on :8000
  /api/graph                 GET  /mandates /verify /evidence /attacks
  /api/evidence              POST /allocate /authorize
  /api/allocate              POST /register /roots /delegations
  /api/attacks               POST /settlements /revocations /closures
  /api/preview
        │
        ▼
React Flow page
  live graph, allocation sandbox, attack list, entrypoint previews
```

The reference model in `mandategraph.py` is the executable specification. Actors there are strings. The contract replaces those strings with the transaction sender.

The page at `http://localhost:5173` reads contract `13175,0` through the local client. The allocation sandbox and the adversarial checks run the Python policy without a chain round-trip. Entrypoint buttons call the FastAPI previews. A preview never submits a transaction.

One testnet account is the instance owner, the evaluator, and the holder of both mandates: `3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg`.
