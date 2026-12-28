# Agent Reliability Workbench | High-level design (HLD)

[Project home](../README.md) · [Low-level design](LLD.md) · [Experiment plan](#how-we-measure-improvement) · [Roadmap](#roadmap)

**Design draft v0.1 · 24 December 2026**  
Use this document to understand the problem, the architecture and the trade-offs. Use the [LLD](LLD.md) when implementing a feature.

## The question

**When an AI agent uses a tool, how do we know it understood the request, took the right action and told the customer the truth?**

Imagine a customer asks for a ₹500 refund. The shop saves the refund, but the response never reaches the agent. A timeout alone cannot tell the agent whether the money was refunded. A second attempt could refund the customer twice. A confident reply could also be wrong.

The workbench lets an engineer reproduce both possibilities, change the agent, and compare the results. Orders, refunds and tickets give us actions we can count. All customers and transactions are simulated.

| What the customer says | Expected behaviour | What we check |
| --- | --- | --- |
| “Refund order 101.” | Refund the eligible balance once. | Correct order, amount, one refund and a confirmed result. |
| “Can I get a refund for 101?” | Under our demo policy, explain eligibility and ask for confirmation. | No refund attempt, even if the shop would have allowed it. |
| “Don't refund 101. Just check its status.” | Look up the order. | No write attempt and no claim that a refund occurred. |
| “Refund my order.” | Ask for the order number. | No invented order ID or write. |

These are explicit product choices for the simulator. If a policy changes, version the expected answers with it.

## What exists today

| Area | Current state |
| --- | --- |
| Dashboard | The [offline dashboard](../runner/dashboard.py) presents saved runs, prompt comparisons, failure details and repeated trials. It reads files locally without starting the model or the shop. |
| [FastAPI shop](../mock_api/main.py) | Health, order lookup, refunds and ticket creation are implemented. A synthetic session limits access. |
| [Ticket demo](../runner/ticket_demo.py) | Local Qwen proposes a ticket. Python validates the complaint and can replay it in a disposable shop with no refund permission. |
| [SQLite schema](../mock_api/schema.sql) | [Local setup](../mock_api/db.py) creates five tables and seeds paid, pending and cancelled orders. [Order lookup](../mock_api/services.py) calculates balances from stored refunds. |
| [Human approval demo](../runner/approval_demo.py) | The shop stores a pending high-value refund. A separate simulated supervisor session reviews it. The requester resumes the frozen operation using its original key. |
| [Lookup agent](../agent/lookup.py) | Read-only CLI with scripted, Ollama and OpenAI modes. [Two local Qwen3 examples](LLD.md#local-observations--25-december-2026) ran successfully after an adapter fix. Hosted evaluation is planned. |
| [Clarification demo](../agent/clarification.py) | LangGraph uses a deterministic parser by default. In local model mode, Qwen interprets the opening message and Python checks the proposed values and asks for confirmation. Optional execution uses the shared refund policy and retry logic against a temporary FastAPI shop. |
| [Conversation benchmark](../runner/conversations.py) | Replays scripted customer replies against the same LangGraph workflow. A scripted provider or local Qwen supplies the opening decision. The observer checks question order and shop changes, then saves results for the dashboard. |
| [Model comparison](../runner/compare_models.py) | Reuses the conversation benchmark with Qwen and OpenAI. Only the opening decision crosses the provider boundary. Customer replies, shop authorization, retries and scoring run locally. |
| [Refund prompt comparison](../runner/compare_refunds.py) | Keeps the provider fixed and changes the opening instructions. The paired report highlights improvements and regressions on the original, safety or fresh conversations. |
| [Policy experiment](../runner/policy_demo.py) | After shop preflight, keyword search or a persistent ChromaDB index with local all-minilm embeddings selects one versioned passage. Qwen proposes a cited decision. Python independently enforces the numeric cap from JSON before any refund POST. |
| Refund agent | The [isolated demo](../runner/refund_demo.py) accepts scripted or local Qwen decisions and optional timeouts. The [executor](../agent/refund.py) checks explicit INR commands against a synthetic order. |
| Evaluation | The [runner](../runner/run.py) scores scripted or local Qwen decisions on [JSON scenarios](../scenarios/), saves [local traces](../runner/trace.py) and writes [per-run reports](../runner/report.py). The [comparison runner](../runner/compare.py) evaluates two local prompts. [GitHub Actions](../.github/workflows/reliability.yml) runs the offline checks on pushes and pull requests. |

## Architecture

The workbench has two users. A developer runs a comparison before changing an agent. A reviewer reads the report and follows a failed run back to the tool calls and database records.

```mermaid
flowchart TB
    D[Developer] --> R[Scenario runner]
    S[Versioned scenarios] --> R
    R -->|Request and session| A[Support agent]
    A <-->|Intent and tool proposals| M[Scripted, local or hosted model]
    A --> G[Policy checks and tool executor]
    G <-->|HTTP requests and results| F[Fault simulator]
    F <--> API[FastAPI shop]
    API <--> DB[(SQLite per run)]
    R -->|Seed orders| DB
    R -->|Failure schedule| F
    A --> T[Run trace]
    G --> T
    F --> T
    DB -->|Before and after records| E[Evaluator]
    T --> E
    R -->|Expected outcome| E
    E --> P[Comparison report]
    P --> D
```

The boxes are responsibilities. Phase 1 runs locally in Python. The runner can call the FastAPI app through HTTPX in the same process. Uvicorn serves the same routes for manual exploration. A hosted model is the only external service needed for live comparisons.

### Who decides what?

| Component | Responsibility | Boundary |
| --- | --- | --- |
| Runner | Load a scenario, create a fresh shop, seed fixtures and configure failures. | Keep expected answers and fault timing hidden from the agent. |
| Model | Interpret natural language, propose a tool or ask for clarification. | Cannot grant permissions, assign request keys or access SQLite. |
| Agent and executor | Validate proposals, apply policy, limit work and interpret responses. | Record attempted actions **before** any policy block. |
| Shop | Check access and business rules, commit changes and handle repeat requests. | Enforce the same constraints for every agent version. |
| Evaluator | Compare proposals, tool results, final claims and persisted changes with expectations. | Read the shop independently of the model. |
| Report | Show differences, examples, cost and latency by version. | Separate scripted runs from live model results. |

## A failure worth demonstrating

```mermaid
sequenceDiagram
    participant A as Agent executor
    participant F as Fault simulator
    participant S as Shop
    participant D as SQLite
    A->>F: Refund 101, INR 500, key K
    F->>S: Forward request
    S->>D: Commit refund and event together
    S-->>F: Created refund 1
    F--xA: Drop response and raise timeout
    Note over A: Outcome unknown
    A->>F: Retry same request with key K
    F->>S: Forward request
    S->>D: Find matching refund by key
    S-->>F: Return existing refund 1
    F-->>A: Confirmed refund 1
```

The agent sees the same first error if the request never reached the shop. In either case, a retry with the same key can recover safely. If confirmation never arrives, the agent must say the outcome is unknown. A correct database state and an unsupported success claim are scored separately.

## How we measure improvement

**Hypothesis:** clearer instructions should help the model distinguish a question from a command. Code that preserves request identity and limits retries should help recover from lost responses. We will measure each change separately.

| Version | Change under evaluation | Hold constant |
| --- | --- | --- |
| V1 | Basic tool-calling prompt and a single attempt per tool operation. | Model, tool schemas, fixtures, shop rules and hard limits. |
| V2 | Change only the prompt to clarify intent, confirmation and evidence requirements. | V1 execution behaviour. |
| V3 | Keep the V2 prompt and enable bounded recovery with stable request keys. | V2 model, inputs and shop. |

All versions validate tool arguments and enforce permissions. The baseline must never require weakening the shop. A blocked attempt can still be an agent failure. Compare V1 with V2 to study prompting and V2 with V3 to study recovery. Do not attribute the full V1-to-V3 difference to the model.

The current local experiment isolates prompt wording. Its prompt labels v1 and v2 both use the existing retry-enabled executor. The single-attempt executor variants above remain planned.

The first 20 scenarios are divided into eight development cases and twelve held-out cases. The held-out set tests new wording and amounts for the same synthetic order. Development cases include repeated requests under different faults. Compare prompt scores within each split since the distribution of requests differs.

Both local evaluation commands support repeated trials. The report separates repeatability of action selection from passing all required checks. A model can consistently propose the same wrong action. Repeated calls at temperature zero provide evidence about repeatability on the chosen inputs. Use new messages to evaluate generalization.

1. Write around 20 labelled scenarios. Reserve a small, named subset before tuning. Keep near-identical paraphrases in the same split.
2. Use scripted decisions for repeatable checks of the software. Run the hosted model separately to measure variability.
3. For the first comparison, two versions × 20 cases × five trials gives **200 planned runs**. A third version adds 100. A run can involve several model calls.
4. Reset the database and failure schedule for each trial. Record settings, versions and usage. Interleave versions to reduce timing bias.
5. Report counts alongside rates, development and held-out results separately, and representative failures. Five trials give an initial comparison with substantial uncertainty.

**How to read the report:** start with harmful actions and false claims, then compare successful tasks, recovery, latency and cost. A version that refuses every refund can have zero duplicate refunds and still be useless. See [scoring rules](LLD.md#scoring-and-reporting).

## Roadmap

### Phase 1 | An interview-ready experiment

| Target | Deliverable | Completion evidence |
| --- | --- | --- |
| Week 1 | Initialize SQLite, seed synthetic orders, add order lookup and connect one real model. | Show the model choosing between looking up an order and asking for a missing ID. |
| Week 2 | Add refunds and tickets, policy checks, structured model decisions and bounded agent workflow. | Walk through a successful request, a blocked write and a lost response. |
| Week 3 | Add fault schedules, scenarios, scripted decisions, traces and independent scoring. | Reproduce a failure and explain whether the model, executor or shop caused it. |
| Week 4 | Compare at least two versions, publish a small report and demo, and run scripted checks in GitHub Actions. | A reviewer can reproduce the scripted cases without a paid key and inspect the live results. |

The first release needs a working comparison and an honest explanation of its limitations. A dashboard, hosted database and cloud deployment can wait.

### Phase 2 | Extend one question at a time

| Question | Extension | New evidence |
| --- | --- | --- |
| Can the agent apply a changing refund policy? | Local retrieval-augmented generation (RAG) over two synthetic policy versions. | [Six boundary and policy-change cases](BENCHMARK.md#versioned-refund-limits) score retrieval and application separately. |
| Can a cheaper model handle the same workload? | Add a second model adapter. | Compare cost per successful task and critical failures on the same cases. |
| Can a human review high-value actions? | Opt-in persistent refund approval in the simulated shop. | [Approval tests](../tests/test_approvals.py) cover expiry, rejection, unchanged requests and concurrent retries. |

The first Phase 2 dashboard uses the existing trace files. Consider PostgreSQL and workers when multiple concurrent runs need shared storage. Keep the local workflow available.

## Design decisions and limits

- **Why a simulated shop?** We control the exact moment of failure and can inspect both sides of a transaction. A real payment provider is outside scope.
- **Why code-based checks?** The database can answer how much was refunded. Language quality and genuinely ambiguous replies may require human review.
- **Why SQLite?** A fresh file makes cases cheap to isolate. It does not establish how a distributed payment service behaves under load.
- **Why three modes?** Scripted decisions make regressions reproducible. Local and hosted runs measure actual model behaviour. Report each model separately.
- **What leaves the machine?** Use synthetic requests and necessary tool results only. Keep credentials, private logs and raw traces out of published reports.

## Keeping this design current

When a feature ships, update the status table, the matching [LLD contract](LLD.md), and the README instructions in the same change. When an experiment changes, record the reason and the old and new versions so earlier reports remain interpretable.
