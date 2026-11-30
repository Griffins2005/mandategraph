# **MandateGraph — Updated repository audit**

I retrieved the latest `main` branch from your [GitHub repository](https://github.com/Griffins2005/mandategraph?utm_source=chatgpt.com) and compared it against my previous inspection.

| Repository snapshot | Tree hash  |
| ------------------- | ---------- |
| Previous review     | `4d830350` |
| Current review      | `3b399a32` |

You have addressed several of the engineering issues identified in the previous audit. The architectural direction is substantially better.

However, **the new agent workflow is still a local simulation rather than autonomous on-chain execution.** That is now the most important distinction.

## **1. Progress since the previous review**

| Previous issue                     | Current status        |
| ---------------------------------- | --------------------- |
| Missing agent orchestration        | Partially resolved    |
| Missing evidence verification      | Implemented off-chain |
| Shared temporary query file        | Fixed                 |
| Inconsistent blockchain snapshot   | Fixed in code         |
| Duplicate blockchain readers       | Consolidated          |
| Hardcoded transaction verification | Partially resolved    |
| Financial numeric precision        | Partially resolved    |
| Maximum 16 mandates                | Increased to 256      |
| Missing transaction preparation    | Implemented           |
| Multiple real signing accounts     | Still missing         |
| CIS-8004 verification              | Still missing         |
| Autonomous transaction submission  | Still missing         |
| `.DS_Store` tracked in Git         | Fixed                 |
| Automated CI pipeline              | Still missing         |

The Rust smart contract source has not changed since the previous review. Most of your recent development has focused on backend integration, workflow orchestration, evidence verification and frontend improvements.

## **2. Architectural improvements**

Your repository now includes the following modules:

```
backend/app/
├── agents/
│   ├── analyst.py
│   ├── data_provider.py
│   ├── evaluator.py
│   ├── orchestrator.py
│   ├── research.py
│   └── roles.py
├── blockchain/
│   ├── events.py
│   ├── simulate.py
│   └── transactions.py
├── evidence/
│   ├── artifacts.py
│   └── verification.py
├── identity/
│   └── registry.py
├── chain.py
├── parameters.py
└── ...
```

This separation of responsibilities is consistent with our original architecture. We now have dedicated boundaries for agent execution, financial policy, transaction preparation, identity and evidence verification.

## **3. The new agent workflow: what actually works**

I reviewed [orchestrator.py](https://github.com/Griffins2005/mandategraph/blob/main/backend/app/agents/orchestrator.py?utm_source=chatgpt.com), the individual agents, the evaluator and the transaction preparation logic.

The current workflow implements the following scenario on the reference ledger:

Simulated settlement

# **60 CCD**

Simulated refund

# **40 CCD**

Expected successful execution of the current reference workflow, not new testnet payments.

The implementation also demonstrates rejection of an unknown counterparty and an additional 50 CCD delegation that would exceed the available budget.

This is a useful integration test. But there are four limitations.

### **A. The research agent does not actually plan**

The [research agent](https://github.com/Griffins2005/mandategraph/blob/main/backend/app/agents/research.py?utm_source=chatgpt.com) returns a predetermined list of two jobs.

```
def plan() -> list[dict]:    return [        {            "name": "data",            "holder": DATA,            "scope": ["read"],            "operation": "read",            "budget": 25 * MICRO,        },        ...    ]
```

It does not receive an objective, discover available services, assess their prices or dynamically decide how to allocate its budget.

### **B. The subcontractors produce predetermined artifacts**

The data provider returns hardcoded text describing the previous MandateGraph deployment.

The analyst returns another predetermined statement referencing the first artifact's hash.

Sources: [data_provider.py](https://github.com/Griffins2005/mandategraph/blob/main/backend/app/agents/data_provider.py?utm_source=chatgpt.com), [analyst.py](https://github.com/Griffins2005/mandategraph/blob/main/backend/app/agents/analyst.py?utm_source=chatgpt.com).

These are useful test fixtures, but they are not independently executing research services.

### **C. The evaluator verifies integrity more than quality**

The evaluator checks whether particular phrases exist, whether the analysis references the data hash and whether the costs match expected amounts.

An incorrect analysis could still pass these checks.

Your new `matches()` function is a meaningful improvement because it cryptographically binds settlement parameters to an artifact. However, **cryptographic integrity does not establish factual correctness.**

### **D. The demonstration remains only one delegation level deep**

The new workflow creates a root and two direct children.

Our central contribution is recursive delegation. We should demonstrate a subcontractor that independently delegates part of its own budget to another service.

Otherwise, judges may reasonably ask why a conventional spending-limit system would not accomplish the same thing.

## **4. The Concordium integration audit**

| Capability                         | Current implementation                 |
| ---------------------------------- | -------------------------------------- |
| Funded smart contract              | Existing testnet deployment documented |
| Native CCD settlement              | Previously demonstrated                |
| Contract invocation simulation     | Implemented                            |
| Finalized block snapshots          | Implemented                            |
| Historical transaction retrieval   | Implemented for known hashes           |
| Transaction parameter construction | Implemented                            |
| Transaction signing                | Not implemented in workflow            |
| Autonomous transaction submission  | Not implemented                        |
| Real multi-account workflow        | Not implemented                        |
| CIS-8004                           | Placeholder allowlist                  |
| x402                               | Not implemented                        |

### **The transaction preparation layer is not ready to execute**

Your [transactions.py](https://github.com/Griffins2005/mandategraph/blob/main/backend/app/blockchain/transactions.py?utm_source=chatgpt.com) explicitly marks every generated call as:

```
"submitted": False
```

The role definitions still use identifiers such as:

```
OWNER = "role:owner"RESEARCH = "role:research"DATA = "role:data"ANALYST = "role:analyst"EVALUATOR = "role:evaluator"
```

These are not valid Concordium accounts.

The workflow tests now explicitly expect transaction previews to return `"invalid account"`.

There is also a structural issue: the transaction plan assumes mandate IDs `1`, `2` and `3`. A subsequent workflow against an existing contract cannot assume those IDs will be available.

The execution layer must obtain actual mandate IDs from finalized transaction results.

## **5. Remaining code-level issues**

| Priority | Issue                                                       | Fix                                                    |
| -------- | ----------------------------------------------------------- | ------------------------------------------------------ |
| P0       | Workflow uses role strings instead of blockchain accounts   | Introduce configurable account bindings                |
| P0       | No transaction executor                                     | Implement signing, submission and finalization         |
| P0       | Predetermined agent deliverables                            | Execute real tasks from user-provided objectives       |
| P0       | Assumed mandate IDs                                         | Parse IDs from successful contract calls or events     |
| P0       | CIS-8004 verification missing                               | Verify registry identity and execution-account binding |
| P1       | Transaction indexing limited to known hashes                | Discover new transactions dynamically                  |
| P1       | API still relies on local CLI configuration                 | Make network and contract configuration portable       |
| P1       | Default settlement simulation supplies placeholder evidence | Require explicit evidence parameters                   |
| P1       | Workflow computes reported spending from planned costs      | Derive actual spending from successful settlements     |
| P1       | Some financial fields remain JavaScript numbers             | Apply exact integer representation consistently        |
| P1       | No CI pipeline                                              | Automate Python, Rust and frontend checks              |
| P2       | README does not reflect the new modules                     | Update documentation                                   |

### **One subtle security issue**

The existing contract authenticates the evaluator as the settlement sender. This is appropriate for the current architecture.

However, the evaluator can still approve a payment after receiving a fraudulent artifact, provided the transaction satisfies the contract's scope, budget and receipt requirements.

This is an explicit trust assumption, not a discovered signature bypass. We should communicate that limitation clearly rather than describe the system as completely trustless.

# **6. What we should build next**

I would stop working on simulations and implement the following execution path.

## **Phase A — Real transaction execution**

Add:

```
backend/app/blockchain/
├── accounts.py
├── signer.py
├── executor.py
├── finality.py
├── events.py
├── simulate.py
└── transactions.py
```

The transaction executor should:

- Resolve role identifiers into actual testnet accounts.
- Validate transaction parameters.
- Simulate the requested call.
- Sign with the correct account.
- Submit the transaction.
- Wait for finalization.
- Verify success or rejection.
- Extract the resulting mandate ID.
- Update workflow state from finalized results.

Private keys must never be committed to GitHub or exposed to the browser.

## **Phase B — A real recursive agent workflow**

I suggest building a small software and repository auditing service as the first practical use case.

A user commissions a security and code-quality report for a public GitHub repository.

Illustrative allocations. The subcontractors' budgets come from existing reservations, not additional customer funds.

Why this use case?

- The agents perform genuinely useful work.
- Repository data is readily available.
- Some deliverables can be tested deterministically.
- Subcontracting has a natural purpose.
- The workflow can demonstrate different scopes and prices.
- We can test malicious or unauthorized agent behavior in a controlled environment.
- It connects naturally with your previous interest in AI code review infrastructure.

MandateGraph remains a general-purpose protocol. Repository auditing would simply be its first reference application.

## **7. Updated hackathon priorities**

### **Updated milestone tracker**

9/19

Python reference ledger

Rust financial protocol

Recorded testnet deployment

Settlement and refund lifecycle

Execution graph dashboard

Reference agent orchestration

Artifact integrity verification

Consistent blockchain snapshots

Contract invocation simulation

Real account bindings

Transaction signing and execution

Dynamic agent planning

Real external service execution

Multi-level subcontracting demonstration

CIS-8004 identity integration

Live autonomous settlement

Automated CI

Public deployment

Demo video and submission

## **8. Run the complete regression suite**

Before further development, run these commands from your repository root.

```
git pull origin main

python3 -m unittest discover -s tests -v

(
  cd backend
  .venv/bin/python -m unittest discover -s tests -v
)

(
  cd contracts/mandate
  cargo concordium test --out mandate.wasm.v1
)

(
  cd frontend
  npm ci
  npm run build
)
```

Do not rerun `deploy.sh` indiscriminately. Your existing deployment documentation warns that it can fund another root mandate.

## **9. Final verdict**

The repository has improved significantly. The separation between simulation, policy enforcement, evidence verification and transaction preparation is particularly valuable.

But the project has reached the point where additional simulated functionality offers diminishing returns.

**The next milestone must be a real, independently signing agent that creates a child mandate on Concordium testnet, executes a useful service and receives payment after evaluation.**

Once that works, we can extend it to recursive subcontracting and verified agent identities.

**Audit limitations:** I retrieved the updated repository tree and inspected the relevant source files through GitHub. I did not perform a local Git clone, run the current tests, compile the application or independently execute blockchain transactions. No repository files were modified. The repository-auditing use case is my proposed design decision, not an existing implementation or a validated customer requirement.