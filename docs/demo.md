# Demo path

This walkthrough is the default API, which reads the closed v1 contract `<13175, 0>`. The v2 contract `<13269, 0>` is a separate closed instance. Its vouchers, reject codes, and four accounts are in [execution-validation.md](execution-validation.md). The page shows v2 only when `MANDATEGRAPH_DEPLOYMENT_FILE` points at that manifest.

Open http://localhost:5173 with the frontend dev server running. The contract read takes a few seconds.

1. The header shows contract `13175,0` holding **0 CCD**.
2. The root card is closed: budget 100 CCD, spent 100 CCD, available 0. The child card is closed: budget 60 CCD, spent 25 CCD. The edge says **closed**.
3. The allocation sandbox starts at data 25, analysis 35, validation 15. It reports **75 CCD reserved and 25 CCD available**. Choose **Request 50 CCD more**. The extra request is blocked and the first three reservations stay.
4. Adversarial checks lists six blocked attacks, including the testnet overspend `a819c68331c04bfa…` with code `-15`.
5. Execution evidence shows the primary and the subcontractor both accepting settlement `90ba2449…bd5821`. Receipt `1100…`, evidence `2200…`.
6. Under Entrypoint preview, **Register** returns authorized and **Delegate** returns inactive. Neither button submits a transaction.
7. The transaction list links the ten testnet calls, including the rejected overspend in red and the 75 CCD refund.

Restart `uvicorn` on port 8000 before opening http://127.0.0.1:8000/docs. `GET /verify` is the same closed-tree check the page is showing.
