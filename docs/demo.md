# Demo path

Open http://localhost:5173 with the frontend dev server running. The page reads Concordium testnet contract `<13269, 0>`. If the node cannot be reached, or `MANDATEGRAPH_SNAPSHOT=recorded` is set, it shows the recorded closed tree and labels that view as recorded evidence, not a fresh query. A snapshot whose module or contract does not match `<13269, 0>` is an error.

1. The header links to contract `13269,0` and shows the contract balance. The recorded tree holds **0 CCD**.
2. The root card is the orchestrator mandate: budget 100 CCD, 25 CCD settled, 75 CCD refunded, available 0. The child card is the worker mandate: budget 60 CCD, 25 CCD settled, available 0. The edge says **closed**.
3. The agent-registry panel lists owner, orchestrator, worker, and evaluator. Each is a Concordium account. None is a CIS-8004 agent. The mandate contract does not perform that check.
4. The allocation sandbox is a local preview. It starts at data 25, analysis 35, validation 15, and reports **75 CCD reserved and 25 CCD available**. Choose **Request 50 CCD more**. The extra request is blocked. Nothing is submitted.
5. Adversarial checks include the recorded testnet overspend `c738d852…` with code `-18`.
6. Execution evidence shows the recorded voucher settlement `5c5a9f61…`. It paid 25 CCD to the worker. The panel says this is the finalized record, not a fresh node query. The worker's transaction fee was 23.540263 CCD.
7. Entrypoint preview simulates a call and does not submit it. It uses the selected deployment's owner, orchestrator, worker, and evaluator. If the v2 schema or the local contract alias is missing, the panel shows that error instead of a v1 result.
8. The execution-story panel reconciles 100 CCD into 25 CCD settled and 75 CCD refunded. The historical artifact row matches voucher evidence `9acd5510…`. The git audit of the current commit is a different digest. The live tree has one child.
9. Inspect repository runs the selected commit. With subcontract checked, the worker report and the one-file subcontract have different digests. That run does not submit. Run research remains the reference ledger.
10. The transaction list is the v2 record, including the rejected overspend, the rejected voucher replay, and the 75 CCD refund.

`MANDATEGRAPH_DEPLOYMENT=v1` switches the API to the historical contract `<13175, 0>`. That instance used one account and reject code `-15`. Do not mix the two.

Restart `uvicorn` on port 8000 before opening http://127.0.0.1:8000/docs. `GET /contract`, `GET /transactions`, `GET /evidence`, `GET /story`, and `GET /identity` describe the same selected deployment.
