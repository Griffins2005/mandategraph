# **Research: Trust infrastructure for the autonomous agent economy**

## **1. The first major discovery — we are not entering an empty market**

Several of the ideas we discussed are already being developed, standardized or commercialized. This is important because it eliminates a number of superficially attractive hackathon projects.

Most notably, **ERC-8183**, proposed on February 25, 2026, already defines a commercial transaction lifecycle between agents, including escrow, work submission, independent evaluation and conditional settlement.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://eips.ethereum.org\&sz=32)

Ethereum Improvement Proposals+1



Virtuals' Agent Commerce Protocol goes further by providing infrastructure where agents can discover service providers, negotiate jobs, establish agreements and release escrowed funds following evaluation.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://agentcommerceprotocol.ai\&sz=32)

Agent Commerce Protocol



There are also emerging Internet-Drafts addressing machine-verifiable delivery, dispute resolution, subcontracting liability and portable reputation.

This means our original proposal, if implemented generically, would risk becoming a smaller version of existing infrastructure.

## **2. Mapping the existing ecosystem**

## **The autonomous commerce stack**

Existing protocols and products address different layers of economic cooperation.

**Identity and discovery**

ERC-8004 · CIS-8004

Who is the agent?

**Authority and consent**

AP2 · Nevermined

What is the agent allowed to do?

**Commerce and agreements**

ACP · ERC-8183 · PACT

What has been agreed upon?

**Payments and settlement**

x402 · Nevermined

How does value change hands?

**Performance verification**

VCAP · Independent evaluators

Was the work completed?

**Disputes and remedies**

Kleros · PACT

What happens when something goes wrong?

### **Competitor and protocol analysis**

| Infrastructure      | What it already solves                                | Remaining question                                     |
| ------------------- | ----------------------------------------------------- | ------------------------------------------------------ |
| Concordium CIS-8004 | Verifiable agent ownership and identity               | Does ownership establish competence?                   |
| ERC-8004            | Identity, reputation and validation interfaces        | Can behavioral evidence be trusted?                    |
| x402                | Agent-native HTTP payments                            | Was the purchased service satisfactory?                |
| Nevermined          | Delegated spending, pricing and settlement            | What happens across chains of subcontractors?          |
| ERC-8183            | Job escrow and evaluator-based settlement             | Who verifies the evaluator?                            |
| Virtuals ACP        | Agent-to-agent commercial workflows                   | How reliable are complex, multi-agent deliverables?    |
| VCAP                | Evidence-based work verification and settlement       | How do we verify subjective work economically?         |
| PACT                | Contracts, liability, subcontracting and verification | How well does it perform under adversarial conditions? |
| Kleros AI           | Escrow, verification and dispute infrastructure       | Can disputes be resolved cheaply at machine speed?     |

Sources:&#x20;

[image](https://www.google.com/s2/favicons?domain=https://proposals.concordium.com\&sz=32)

Interoperability Specifications+6



These are gaps or open questions suggested by the reviewed architectures, not proof that the respective platforms have no solutions for them.

One particularly important finding is that PACT, an emerging contract-layer proposal, already considers many of the components we previously brainstormed, including verification tiers, escrow, fraud challenges and subcontracting liability.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://mirrors.nic.funet.fi\&sz=32)

mirrors.nic.funet.fi



Simply combining those components would not be sufficient differentiation.

## **3. Where the more interesting problems exist**

After reviewing the ecosystem, I would shift our attention away from individual transactions and toward the problems that emerge when autonomous agents operate as a network.

### **A. Invisible subcontracting and cascading liability**

Imagine a business hires an AI research agent. That agent hires a data collection agent, which hires two other agents for document extraction and validation.

A hypothetical autonomous service supply chain. A single unreliable subcontractor can compromise the final deliverable.

The business may not even know that the downstream agents exist.

If the final report contains fabricated information, who is responsible? Who received payment? Which agent introduced the error? Did the primary contractor violate the original agreement by outsourcing the work?

This resembles traditional supply-chain management, but at software execution speeds.

A September 2026 analysis by Mayer Brown identifies accountability, subcontracting transparency and oversight as emerging concerns in agentic AI supply chains. AWS also documents cascading failures and circular delegation as multi-agent architectural risks.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://www.mayerbrown.com\&sz=32)

Mayer Brown+1



**Product opportunity:** Verifiable agent supply-chain governance, where permissions, budgets, payments and evidence remain traceable across subcontracting relationships.

### **B. Fraudulent reputation and artificial trust**

Consider an agent marketplace with thousands of registered agents.

An operator creates multiple agents that repeatedly transact with one another and leave positive feedback. These transactions create the appearance of economic activity and reliability.

A legitimate buyer then selects one of these agents because of its seemingly excellent reputation.

The problem is that:

- A registered identity does not prove independence.
- A completed payment does not prove satisfactory delivery.
- Positive feedback does not prove an honest relationship.
- Ten agents could represent one economic actor.

ERC-8004 provides mechanisms for collecting reputation signals, while emerging research such as LEGIT examines credentialing and Sybil-resistant reputation economics.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://ercs.ethereum.org\&sz=32)

Ethereum Improvement Proposals+1



**Product opportunity:** An agent counterparty risk engine that detects suspicious reputation patterns, wash transactions, related-account activity and potentially coordinated fraud.

Concordium's verified ownership infrastructure could help identify some relationships, although it would not automatically expose every account belonging to the same person. Its privacy model deliberately restricts such linkage.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://docs.concordium.com\&sz=32)

Concordium documentation



### **C. The evaluator problem**

Existing commercial protocols can appoint an evaluator to determine whether an agent successfully completed a job.

But introducing an evaluator simply creates another trust problem.

What happens when the evaluator is biased, incompetent, compromised, colluding with the seller or manipulated by the submitted content?

This is where your AI debate and scalable oversight research becomes particularly relevant. You have already investigated alternative methods for evaluating AI outputs rather than relying entirely on a single judge.

**Product opportunity:** Adversarially robust evaluation infrastructure for commercial AI-agent transactions, combining deterministic tests, independent evaluators, evidence-based challenges and conditional settlement.

The distinction is that we would not build another escrow protocol. We would improve the reliability of the decision that determines whether escrowed funds should be released.

### **D. Financial contagion between agents**

As agents increasingly hire other agents, they may become economically interconnected.

Suppose an agent accepts a contract, commits resources and hires five subcontractors. Its client subsequently rejects its work.

Can the agent still pay the subcontractors? What happens if several other agents depend on its outstanding payments?

This introduces familiar economic problems:

- Counterparty exposure.
- Liquidity shortages.
- Overcommitment.
- Correlated failures.
- Cascading financial losses.

Emerging research is already exploring credit risk, dynamic transaction limits and insurance for autonomous agents.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://papers.ssrn.com\&sz=32)

SSRN+1



**Product opportunity:** Real-time risk monitoring and exposure management for autonomous agent networks.

This is intellectually interesting, but it depends more heavily on a mature agent economy with sufficient transaction activity. That makes immediate customer validation difficult.

## **4. Evaluating the opportunities**

I would assess the projects using six criteria: problem severity, differentiation, Concordium integration, technical depth, hackathon feasibility and commercial potential.

The following scores are my qualitative assessments, not measured market data or official judging scores.

### **Opportunity assessment**

Agent supply-chain governance

8.7/10

Adversarially robust settlement

8.5/10

Agent reputation fraud detection

8.2/10

Agent financial risk management

7.8/10

Generic agent governance

7.3/10

Agent marketplace

6.5/10

Autonomous civilization simulation

6.2/10

| Project                    | Main weakness                                                         |
| -------------------------- | --------------------------------------------------------------------- |
| Supply-chain governance    | Existing delegation standards and competing enterprise infrastructure |
| Robust settlement          | Subjective evaluation remains fundamentally imperfect                 |
| Reputation fraud detection | Limited real-world transaction data and privacy restrictions          |
| Financial risk management  | Market may be too immature                                            |
| Generic governance         | Crowded ecosystem                                                     |
| Marketplace                | Difficult differentiation and network effects                         |
| Civilization simulation    | Unclear paying customer                                               |

The strongest direction to investigate further is agent supply-chain governance, potentially incorporating robust evaluation as one component.

# **5. Proposed project: Agent economic supply-chain infrastructure**

Working name: **MandateGraph**

*Verifiable authority, financial accountability and execution provenance across autonomous agent networks.*

## **The problem**

When organizations delegate work to AI agents, they can define permissions, spending limits and expected outcomes for the primary agent.

However, when that agent independently delegates work to other agents, maintaining control becomes considerably harder.

Existing approaches to delegated authorization include OAuth token exchange, Macaroons, Biscuit and UCAN. Several recent Internet-Drafts specifically address recursive AI-agent delegation, including a gap analysis published on November 25, 2026.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://datatracker.ietf.org\&sz=32)

IETF Datatracker+2



Therefore, we should not claim to have invented recursive authorization.

Our proposed differentiation would be connecting delegated authorization with **economic commitments, verified ownership, payment settlement and failure attribution** in one observable workflow.

## **The solution**

Every autonomous task receives a verifiable mandate that specifies:

- Who authorized the task.
- Which agent is responsible.
- The permitted actions.
- The available budget.
- Whether subcontracting is permitted.
- Which credentials counterparties must possess.
- The required completion evidence.
- The expiration and revocation conditions.

When the primary agent hires another agent, that authorization must be inherited without expanding beyond the original mandate.

Most importantly, budgets must be conserved across the entire network, not merely checked independently for each agent.

## **6. How it would actually work**

Consider a company commissioning a supply-chain risk report with a 100 CCD budget for a testnet demonstration.

### **Interactive concept demonstration**

Select a scenario to see how MandateGraph would respond.

Normal execution

Budget violation

Unverified agent

Authority escalation

Invalid deliverable

**Affected settlement withheld**

The submitted evidence fails the agreed acceptance tests. Conditional payment is withheld.

Illustrative behavior of the proposed system, not a running blockchain implementation.

The customer gets something more valuable than an ordinary transaction receipt: a verifiable record of how its original instructions propagated throughout the network.

## **7. The technical foundation**

There are four core properties worth implementing.

### **Authority conservation**

A child agent cannot receive permissions that its parent agent does not possess.

\\[ P\_{\text{child}}\subseteq P\_{\text{parent}} \\]

### **Budget conservation**

The total amount already spent or reserved for outstanding commitments cannot exceed the authorized budget.

\\[ S\_{\text{parent}}+\sum\_{i=1}^{n}R_i \leq B\_{\text{parent}} \\]

Where:

- \\(S\\) is settled expenditure.
- \\(R_i\\) is an outstanding reserved commitment.
- \\(B\\) is the authorized budget.

Nested commitments must be accounted for without double-counting.

### **Identity binding**

Every delegated mandate is associated with a verifiable agent identity and signed by an authorized issuer.

### **Execution provenance**

Each delegated task produces a signed record linking its parent mandate, agent identity, execution evidence, verification result and settlement transaction.

This makes it possible to reconstruct what happened when a distributed workflow fails, although establishing actual causation or legal liability would require additional evidence.

## **8. System architecture**

### **Technology selection**

| Component             | Proposed technology                                      |
| --------------------- | -------------------------------------------------------- |
| Frontend              | React, TypeScript                                        |
| Network visualization | React Flow                                               |
| Backend               | FastAPI                                                  |
| Smart contracts       | Rust, Concordium SDK                                     |
| Agent identity        | CIS-8004                                                 |
| Payments              | Concordium x402                                          |
| Agent communication   | A2A / MCP                                                |
| Off-chain records     | PostgreSQL                                               |
| Agent reasoning       | LLM APIs                                                 |
| Verification          | Deterministic policy engine and task-specific evaluators |
| Testing               | Pytest, Rust contract tests                              |

Concordium provides documented support for Rust smart contracts, registry integrations and x402 settlement, so the foundational technology exists.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://docs.concordium.com\&sz=32)

Concordium documentation+2



One technical issue requiring validation is how to enforce shared budget reservations atomically with the chosen payment flow. An ordinary x402 payment cannot simply be assumed to support escrow or custom mandate conditions.

## **9. Why Concordium specifically?**

This question should remain central to every architectural decision.

| Conventional infrastructure           | Proposed Concordium integration             |
| ------------------------------------- | ------------------------------------------- |
| Organization-specific account records | Portable, verifiable agent ownership        |
| Internal permission database          | Shared mandate commitments                  |
| Private transaction logs              | Independently verifiable settlement records |
| Centralized audit administrator       | Cross-organization verification             |
| Disclosure of identity documents      | Selective credential proofs                 |

Concordium is most valuable when agents operate across independent organizations that cannot rely on a common database or administrator.

It is much less compelling when all the agents are controlled by a single organization.

The hackathon's published judging considerations include meaningful use of Concordium technology, end-to-end functionality, practical problems and a credible route to mainnet adoption. This proposed direction addresses those considerations directly.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://www.concordium.com\&sz=32)

concordium.com



## **10. Who would pay for this?**

| Potential customer           | Value proposition                                        |
| ---------------------------- | -------------------------------------------------------- |
| Enterprise AI platforms      | Govern external agent delegation                         |
| Agent marketplaces           | Reduce unauthorized transactions and commercial disputes |
| Financial institutions       | Maintain control over agent spending                     |
| Procurement platforms        | Verify subcontractors and trace expenditure              |
| AI infrastructure developers | Integrate reusable economic governance                   |
| Auditors and insurers        | Obtain verifiable execution and risk evidence            |

The initial customer should probably be **developers of agent marketplaces and cross-organization agent workflows**, rather than large enterprises directly.

Large enterprises already have substantial identity, financial and governance infrastructure. Selling them a replacement would be difficult. Providing developers with missing cross-organizational capabilities through an SDK is a more plausible entry point.

A potential business model would be an open-source mandate verification SDK with paid hosted policy management, monitoring, analytics and enterprise integrations.

That remains a hypothesis requiring customer interviews.

## **11. What we should build for the hackathon**

We have approximately 11 days until submission. Building the entire proposed infrastructure would be a mistake.

The MVP should demonstrate five things exceptionally well:

1. A verified owner creates a mandate for an autonomous agent.
2. That agent hires other independently registered agents using restricted child mandates.
3. Unauthorized spending and permission escalation are rejected.
4. Authorized service transactions execute on Concordium testnet.
5. A dashboard reconstructs the entire economic execution graph, including blocked actions and transaction receipts.

A single compelling demonstration would be better than ten incomplete integrations.

### **What we should measure**

| Metric                             | Proposed evaluation                                       |
| ---------------------------------- | --------------------------------------------------------- |
| Unauthorized transaction rejection | Percentage of invalid transactions blocked                |
| False rejection rate               | Percentage of legitimate transactions incorrectly blocked |
| Budget integrity                   | Number of budget conservation violations                  |
| Trace completeness                 | Percentage of executed actions linked to valid mandates   |
| Verification latency               | Time required to authorize an action                      |
| Settlement overhead                | Additional transaction and verification cost              |
| Revocation effectiveness           | Whether revoked mandates can still authorize new actions  |

We could reuse architectural ideas from ORCA for policy enforcement, your AI debate research for evaluating subjective deliverables, and your Town Simulator for generating experimental multi-agent environments.

That would give us a coherent foundation rather than starting three separate projects again.

## **12. Research conclusion and remaining uncertainties**

I would advance **two finalists** rather than declare the winning idea now.

|                             | MandateGraph                                        | Robust settlement infrastructure           |
| --------------------------- | --------------------------------------------------- | ------------------------------------------ |
| Core problem                | Agents lose accountability across delegation chains | Evaluators cannot always be trusted        |
| Primary discipline          | Distributed systems and economic governance         | AI safety and mechanism design             |
| Main technical contribution | Conserved budgets and verifiable execution graphs   | Adversarially robust commercial evaluation |
| Concordium fit              | Strong                                              | Strong                                     |
| Immediate customer          | Agent infrastructure developers                     | Agent marketplaces                         |
| Major risk                  | Overlap with existing authorization standards       | Difficulty establishing ground truth       |

My current preference is MandateGraph because its central guarantees can be tested more objectively, its use of Concordium is natural, and the demonstration is feasible within the remaining hackathon window.

However, the research has **not established an uncontested market gap**. I have identified substantial competing work, but have not audited their implementations, interviewed potential customers, or tested Concordium's testnet integration.

The next investigative step is a direct comparison against the closest implementations, particularly PACT, AP2, Nevermined and existing agent delegation frameworks. We should determine whether our proposed economic execution graph offers a concrete capability they lack.

The objective is not to invent a new protocol merely because we can. It is to identify a useful guarantee that existing systems cannot reliably provide, then build and demonstrate it.


..... 
# **MandateGraph — Development kickoff**

**Verifiable authority and financial accountability across autonomous agent networks.**

We are building a governance protocol that allows independently owned AI agents to delegate work, allocate funds, purchase services and verify execution without losing the constraints imposed by their original owner.

This is an infrastructure project, not a chatbot, marketplace or simulation game.

Our primary technical contribution will be enforcing **authority conservation, budget conservation and execution provenance across recursive agent delegation.**

## **1. Locking down the MVP**

For the December 9 hackathon submission, we should build one complete economic workflow with real Concordium testnet transactions.

| Component                        | Priority |
| -------------------------------- | -------- |
| Mandate creation and management  | P0       |
| Recursive agent delegation       | P0       |
| Permission and scope enforcement | P0       |
| Atomic budget reservation        | P0       |
| Concordium smart contract        | P0       |
| Verified agent registration      | P0       |
| Conditional payment settlement   | P0       |
| Interactive execution graph      | P0       |
| Revocation and expiration        | P0       |
| x402 payment integration         | P1       |
| Independent AI evaluators        | P1       |
| Behavioral reputation            | P2       |
| Financial risk prediction        | P2       |
| Decentralized dispute resolution | P2       |

P0 is mandatory, P1 is conditional on completing the core infrastructure, and P2 is outside the initial hackathon scope.

We should build the protocol first and the visual interface second. A beautiful dashboard displaying simulated transactions will not demonstrate the guarantees we are claiming.

## **2. Initial implementation — Phase 1**

I have created the first working local implementation of MandateGraph's core protocol and executed its test suite.

Automated tests

# **13/13**

All passed

Dependencies

# **0**

Python standard library

Testnet deployment

# **Pending**

Phase 2

The initial implementation supports recursive delegation, budget reservations, permission enforcement, expiration, revocation, simulated settlement, replay protection and hash-linked execution records.

| Test                                      | Result |
| ----------------------------------------- | ------ |
| Nested budget conservation                | Passed |
| Concurrent budget reservations            | Passed |
| Permission escalation prevention          | Passed |
| Expiration escalation prevention          | Passed |
| Unknown agent rejection                   | Passed |
| Unauthorized actor rejection              | Passed |
| Ancestor revocation enforcement           | Passed |
| Expired mandate rejection                 | Passed |
| Settlement replay prevention              | Passed |
| Invalid financial amounts                 | Passed |
| Restricted delegation enforcement         | Passed |
| Evaluator approval requirement            | Passed |
| State preservation after rejected request | Passed |

This is a local reference model, not yet a secure blockchain implementation. Agent identities and evaluator approvals are currently simulated.

Download MandateGraph — starter code

View the technical README

## **3. Project repository structure**

This is the target structure as we develop the complete system. The downloadable starter currently contains the reference model, demo, tests and README.

```
MandateGraph/
├── contracts/
│   └── mandate/
│       ├── Cargo.toml
│       ├── src/
│       │   ├── lib.rs
│       │   ├── mandate.rs
│       │   ├── delegation.rs
│       │   ├── settlement.rs
│       │   └── errors.rs
│       └── tests/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── agents/
│   │   ├── policies/
│   │   ├── blockchain/
│   │   └── verification/
│   └── tests/
├── frontend/
│   └── src/
│       ├── components/
│       ├── pages/
│       ├── graph/
│       └── services/
├── reference/
│   ├── mandategraph.py
│   ├── demo.py
│   └── tests/
├── docs/
│   ├── architecture.md
│   ├── protocol.md
│   ├── threat-model.md
│   └── deployment.md
├── README.md
└── .gitignore
```

## **4. System architecture**

Target architecture. Financial enforcement belongs on-chain rather than relying on an agent's voluntary compliance.

## **5. The core financial mechanism**

Every mandate has its own budget, but a child mandate does not create additional money. It reserves a portion of its parent's existing allocation.

### **Budget conservation sandbox**

Adjust the requested subcontractor allocations against a 100 CCD root mandate.

Root budget

# **100 CCD**

Unallocated budget

# **25 CCD**

Data agent

**25 CCD**

Analysis agent

**35 CCD**

Validation agent

**15 CCD**

Data

Analysis

Validation

Available

**Within authorized budget**

75 CCD reserved and 25 CCD available.

Reset scenario

This is the invariant that must remain true even when multiple agents simultaneously attempt to allocate the same funds.

The starter implementation already tests concurrent reservations.

## **6. Setting up your development environment**

Since you work with Cursor and VS Code, extract the starter project and open its directory in your preferred editor.

Run:

```
python -m unittest discover -s tests -v
python demo.py
```

Initialize Git:

```
git init
git add .
git commit -m "Implement mandate protocol reference model"
```

### **Concordium setup**

Install the following before starting smart contract development:

- Rust and Cargo through [rustup](https://rustup.rs/?utm_source=chatgpt.com).
- `cargo-concordium`.
- `concordium-client`.
- Concordium testnet wallet.
- Testnet CCD.

Install the WebAssembly compilation target:

```
rustup target add wasm32v1-none
```

Verify your installation:

```
rustc --version
cargo --version
cargo concordium --version
concordium-client --version
```

Concordium officially supports Rust smart contracts compiled to WebAssembly. Its recommended tooling includes `cargo-concordium` for building and deploying contracts.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://docs.concordium.com\&sz=32)

Concordium documentation+1



Relevant documentation:

- [Smart contract development tools](https://docs.concordium.com/en/mainnet/how-to/smart-contracts/build-contract.html?utm_source=chatgpt.com)
- [Smart contract quickstart](https://docs.concordium.com/en/mainnet/docs/smart-contracts/guides/quick-start.html?utm_source=chatgpt.com)
- [Agent Registry documentation](https://docs.concordium.com/en/mainnet/technical-reference/agent-registry/index.html?utm_source=chatgpt.com)
- [CIS-8004 specification](https://docs.concordium.com/en/mainnet/technical-reference/agent-registry/cis-8004.html?utm_source=chatgpt.com)

## **7. Development roadmap**

### **Development tracker**

3/35 tasks

Nov 28

**Protocol reference implementation**

Define core mandate data structure

Implement recursive delegation

Test budget and permission invariants

Initialize GitHub repository

Set up Concordium development environment

Nov 29–30

**Smart contract development**

Implement Rust mandate registry

Implement funded root mandates

Implement atomic child allocations

Implement settlement and refund lifecycle

Deploy first contract to testnet

Dec 1–2

**Identity and payments**

Register demonstration agents

Bind registry identities to authorized accounts

Execute real CCD payments

Implement authenticated evaluator approvals

Verify transaction receipts

Dec 3–4

**Agent orchestration**

Build FastAPI backend

Implement primary and subcontractor agents

Integrate on-chain mandate verification

Implement execution evidence

Complete end-to-end workflow

Dec 5–6

**Frontend**

Build mandate creation interface

Implement interactive delegation graph

Visualize budget allocations

Display transaction and evidence records

Display rejected requests

Dec 7

**Adversarial testing**

Concurrent spending attempts

Permission escalation

Revoked ancestor

Unauthorized settlement

Transaction replay and failed transfer

Dec 8–9

**Submission**

Complete technical documentation

Record demo video

Verify testnet contract and transactions

Publish repository

Submit hackathon project

## **8. Engineering decisions we must not compromise**

| Decision                         | Reason                                                      |
| -------------------------------- | ----------------------------------------------------------- |
| On-chain budget enforcement      | Backend authorization alone can be bypassed.                |
| Integer financial amounts        | Avoid floating-point accounting errors.                     |
| Deterministic policy enforcement | LLMs should not make final authorization decisions.         |
| Authenticated agent identities   | Agent names and self-reported credentials are insufficient. |
| Atomic settlement                | Prevent inconsistent financial state.                       |
| Bounded delegation depth         | Prevent unbounded contract execution costs.                 |
| Explicit refund lifecycle        | Prevent funds from becoming permanently locked.             |
| Minimal on-chain data            | Avoid unnecessary disclosure and storage costs.             |

### **Current implementation limitations**

I deliberately chose Python for the reference implementation so we can establish and test the protocol's behavior before porting it to Rust.

The current code does **not** authenticate real identities, transfer funds, persist state, implement refunds or verify blockchain transactions. Its concurrency protection is process-local. Its evidence records are hash-linked but not anchored on-chain.

These limitations are documented in the README. No Concordium deployment has been performed yet.

**Our next development milestone is a funded Rust smart contract deployed on Concordium testnet that can create a root mandate, authorize a child mandate and reject an overspending attempt.** Everything else should be built around that working foundation.