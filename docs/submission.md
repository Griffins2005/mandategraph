# Submission notes

## Description

MandateGraph lets an owner fund a mandate and delegate a bounded part of that budget to another Concordium account. The delegate can only spend inside the mandate's scope, budget, and time window. An evaluator signs a settlement voucher. The worker submits it and receives the payment. Overspending, a substituted evaluator, and a replayed voucher are rejected. Unspent funds return to the owner.

## What Concordium does

The contract runs on Concordium testnet. Account signatures authorize every call. `settleWithVoucher` checks the evaluator's signature on a 132-byte payload that includes the network id, so a testnet voucher is not a mainnet voucher. The gRPC v2 indexer reconstructs the mandate tree from events and reconciles it with contract views.

The live instance is `<13269, 0>`, module `bef440e55c7aade446b1e16a884b917b56db36041e4acc115da77f3c0c22d598`. The historical instance `<13175, 0>` is a separate v1 deployment.

CIS-8004 identity is not enforced by the mandate contract. The application asks Concordium's hosted testnet registry, contract `<12802, 0>`, whether an account owns an agent. A record counts only when its status is Active, its network is testnet, and both owner and wallet are that account. A missing status or wallet does not count. The four accounts in the live proof do not have such a record. Set `MANDATEGRAPH_REQUIRE_REGISTRY=1` to refuse a delegation preview and a live `delegate` or `createRoot` before the journal claims the submission. The default leaves that gate off, because the recorded settlement was not registry-checked.

## What was demonstrated live

100 CCD funded, 60 CCD delegated, 25 CCD paid by voucher, 75 CCD refunded, 0 CCD left. Rejected transactions used codes `-18`, `-4`, `-25`, and `-28`. The original deliverable for that voucher is [historical-deliverable.json](../evidence/v2/historical-deliverable.json). Its canonical SHA-256 equals evidence `9acd5510a16e777288e1103726ee8e5c966d325d9b214b1fd0c264bf6f9ac224`. Details and hashes are in [evidence/v2/README.md](../evidence/v2/README.md).

An offline commission can inspect `contracts/mandate/src` at a chosen commit and, when asked, subcontract one file. It does not sign or broadcast. Registering the role accounts and opening another mandate tree needs a configured Concordium account, which this checkout does not have. No public hosted demo URL is deployed.

The recorded voucher fee was 23.540263 CCD on a 25 CCD payment. The contract can return unspent CCD, and it returned 75 CCD. That fee is not returned with the refund. About 1.46 CCD of the worker payment remained after the transaction cost. This MVP fits higher-value delegated work. It is not a micropayment rail.

## How to run

```sh
cd backend && python3.13 -m venv .venv && .venv/bin/pip install -r requirements.txt
cd ../frontend && npm install && npm run dev
```

Open http://localhost:5173. The page does not need the gitignored deployment directory. A failed live read shows the recorded v2 tree. A metadata mismatch does not.

## Three-minute demonstration

1. Open the dashboard. Show contract `13269,0`, balance 0, orchestrator root, and worker child.
2. Open the contract on CCDScan from the header link. Show the registry panel: four accounts, no CIS-8004 agents, and say the contract does not check the registry.
3. Show the transaction list: overspend `-18`, evaluator substitution `-4`, voucher payment, replay `-25`, premature close `-28`, refund.
4. Show the evidence panel for `5c5a9f61…` and the 23.54 CCD fee next to the 25 CCD payment.
5. Run the allocation sandbox and point out that it is a preview. Nothing is submitted.
6. Point at `contracts/mandate/verify_v2.sh 13269 51762740 51763247` as the independent replay.
7. Show the execution-story panel. The historical artifact matches settlement evidence `9acd5510…`. The git audit of the current commit is a different digest. The live tree has one child.

## Production direction

Mainnet needs a new deployment, a verifiable build, separate funded accounts, and an explicit decision about whether CIS-8004 registration is required before delegation. The current contract would not gain that check without a new module. Fee batching is research, not this release. Do not treat the testnet fee ratio as proof that griefing is irrational.
