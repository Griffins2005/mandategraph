# MandateGraph — phase 1 reference model

A local executable specification for recursive economic mandates. Python 3.10+, no third-party dependencies.

```sh
python -m unittest discover -s tests -v
python demo.py
```

## Invariants
For every node, spent + allocated <= budget. Each child consumes its entire budget from its parent exactly once; descendants spend within that allocation, not an additional root budget. Child scope and expiry cannot exceed the parent's. All ancestors must remain active. Only the holder can delegate or request settlement; delegation must be enabled. Receipt IDs are unique within this ledger. Amounts are integer microCCD (1 CCD = 1,000,000 microCCD).

## Limitations / threat model
This is an in-memory single-process reference model, not a financial service. Actor strings and evaluator strings are trusted test fixtures, not authentication or proof. No real escrow, wallet, registry, signatures, persistence, refunds, or network calls. Each root is a separate simulated budget, not a debit from a shared wallet. Revocation/expiry freezes new activity including settlement; existing obligations and unused allocations need an explicit cancellation/refund lifecycle before real payments. Hash-linked events are not externally anchored and rejected requests are not recorded. The lock is process-local only. Evidence hashes do not establish output correctness. No external accounts or money are used.

## Phase 2: Concordium contract acceptance criteria
- Fund each root with actual testnet CCD; authenticate sender using chain context.
- Store mandate parent, holder, scope bitmask, budget, allocated, spent, expiry and revocation.
- Validate ancestry with a bounded maximum depth; use checked integer arithmetic.
- Implement atomic delegation and payout, signed or sender-authenticated evaluator approvals bound to exact mandate, amount, operation, evidence and nonce.
- Resolve cancellation/refund and already-earned payment rights explicitly; prevent reentrancy and replay; test failed transfers and rollback.
- Bind agent registry token ownership and authorized execution account; define behavior on transfers and revocation. Verify identity claims separately when required.
- Emit events for successful transitions; keep rejected attempts in a separate authenticated off-chain observability log.
- Deploy to testnet, record contract address and successful transaction hashes; verify through explorer.
- Add API and React Flow dashboard only after contract invariants pass.

Official docs: https://docs.concordium.com/en/mainnet/docs/smart-contracts/guides/quick-start.html and https://docs.concordium.com/en/mainnet/technical-reference/agent-registry/index.html . Do not use mainnet addresses on testnet.
