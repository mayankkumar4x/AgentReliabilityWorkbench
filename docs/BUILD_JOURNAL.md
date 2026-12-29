# Agent Reliability Workbench — build journal

**The question that started the project**  
If a refund succeeds but the response disappears, how can a support agent finish the request without paying twice?

The workbench simulates a shop where that failure can be triggered on demand. A local model proposes an action. Python validates the request and checks permissions. A separate evaluator can inspect the shop even when the agent receives no response. That lets us distinguish what the agent knows from what actually happened.

For a quick refresher, start with the [demo](#five-minute-demo). For a project walkthrough, follow the build sequence below. The [README](../README.md) covers setup, the [HLD](HLD.md) covers architecture and the [LLD](LLD.md) covers implementation details.

## Build sequence

### 1. Define a measurable failure

[Initial plan](https://github.com/mayankkumar4x/AgentReliabilityWorkbench/commit/c7b02d9) · [Failure example](HLD.md#a-failure-worth-demonstrating)

Choose a task with an observable result. For a ₹500 refund, check the order, amount, receipt and number of database writes. A convincing confirmation message alone cannot establish that money moved exactly once.

### 2. Build a shop and start with read-only lookup

[Shop and lookup commit](https://github.com/mayankkumar4x/AgentReliabilityWorkbench/commit/0e7d4ce) · [Schema](../mock_api/schema.sql) · [Lookup](../agent/lookup.py)

Use FastAPI for the shop interface and SQLite for disposable state. Start with an order lookup so the first model integration cannot change data. Check that the proposed order ID appears in the message and that the session can read it. A missing ID should lead to a clarification.

The persistent demo seeds order 101 at ₹500. Each evaluation creates a separate paid order 101 at ₹1,000. That difference is intentional. Two ₹500 refunds would fit within the evaluation balance, so a balance check alone cannot hide a duplicate refund.

### 3. Add refunds and make retries safe

[Refund commit](https://github.com/mayankkumar4x/AgentReliabilityWorkbench/commit/9871aa8) · [Validation](../agent/refund.py) · [Shop transactions](../mock_api/services.py)

Pydantic checks field types and formats. Python also checks the customer's instruction, payment status, permissions and remaining balance. Store money in paise. Record a refund and its side-effect event in one transaction. A repeated request with the same idempotency key and payload returns the original receipt. Reusing that key with different details causes a conflict.

The key identifies **one intended operation**. Two legitimate partial refunds for the same order need distinct keys.

### 4. Reproduce timeouts and ticket replays

[Demo commit](https://github.com/mayankkumar4x/AgentReliabilityWorkbench/commit/dd5b887) · [Fault injection](../runner/faults.py) · [Current write executor](../agent/actions.py)

Inject a timeout either before the shop receives the write or after it commits. The refund executor waits 250 ms and retries once with the same payload and key. It reuses the validated decision. If both receipts are lost, the agent reports `unknown`. An observer can still confirm whether the shop wrote a refund.

For tickets, require both the order ID and issue description. A deliberate replay should return the same ticket ID and leave only one event. This project treats a missing issue as a reason to ask for clarification.

### 5. Turn demos into a benchmark

[Benchmark and CI commit](https://github.com/mayankkumar4x/AgentReliabilityWorkbench/commit/d106084) · [Scenarios](../scenarios/) · [Runner](../runner/run.py) · [Reports](../runner/report.py)

1. Write the synthetic request, scripted proposal, fault schedule and expected results in JSON.
2. Start each case with a fresh shop. In scripted mode, use the supplied proposal. In local mode, ask Qwen through Ollama. Keep the expected results and fault schedule out of the prompt.
3. Pass either proposal through the same validators and executor. Record attempts and independently inspect the database.
4. Compare the outcome, attempts, receipt, refunds, tickets and event links with expectations. Save a trace and classify failures.
5. Change the system prompt while holding the model, schema and executor fixed. Compare the two versions on the same cases, then test unfamiliar wording separately.

### 6. Automate regression checks

[Coverage commit](https://github.com/mayankkumar4x/AgentReliabilityWorkbench/commit/c45b309) · [Workflow](../.github/workflows/reliability.yml) · [Successful GitHub run](https://github.com/mayankkumar4x/AgentReliabilityWorkbench/actions/runs/51958645648)

GitHub Actions installs Python and the pinned packages, runs pytest, checks line and branch coverage independently and runs both scripted suites. CI can catch a broken retry or permission check without an API key. Run the live benchmark separately to measure Qwen's decisions.

At commit `c45b309`, 75 tests passed. Line coverage was 866/962 (90.02%) and branch coverage was 206/242 (85.12%) across `agent`, `mock_api` and `runner`. The minimums were 85% and 80%. The CLI also passed 8 development and 12 held-out scenarios. Some pytest tests exercise those same scenarios, so keep the counts separate.

### 7. Package the Phase 1 evidence

The [benchmark report](BENCHMARK.md) separates scripted recovery from live prompt evaluation. The [offline demo](../runner/demo.py) uses the existing runner to display actual HTTP results beside independently observed refund counts. All four cases passed in local verification. For interviews, start with the two identical timeouts that hide different shop states.

### 8. Inspect saved results visually

The first Phase 2 change replaces manual navigation between JSON files with a [local dashboard](../README.md#open-the-dashboard). Run `python -m runner.dashboard` from the activated environment. The browser displays a snapshot of the saved evidence. You can revisit a failed case without running Qwen again.

For an interview, select the held-out comparison. Follow V2's failed proposal for `no_amount`. The expected action was clarification. The trace shows the refund proposal and the invalid decision with no write. Then open the categorized repeated trials. The same case failed three times. This illustrates how consistent action selection can still produce the wrong response.

The first local browser check covered 27 saved reports, including multiple reports from the same experiment. The automated suite passed 79 tests. These counts describe the initial dashboard verification.

### 9. Collect missing information across turns

The repeated `no_amount` failures showed where asking a question would help. We first isolated the conversation logic from inference. Run `python -m runner.clarification_demo` in the activated environment. Enter an invalid amount, then `200`. The workflow should ask again and remember order 101, ending at INR 200.00.

The [graph](../agent/clarification.py) uses two nodes, conditional edges and a checkpoint to resume the interrupted question. An [isolation test](../tests/test_clarification.py) starts two orders and answers them in reverse order. This stage verifies conversation state only. A fresh model evaluation is still needed to measure any improvement.

### Connect clarification to the simulated refund API

Run `python -m runner.clarification_demo --execute --fault timeout_after` and enter `200`. The graph keeps the question separate from the write because LangGraph restarts the interrupted node on resume. The execution node reuses the existing permission and balance checks. The first POST commits, its receipt disappears, and the retry uses the same key. Verify one refund and one event in the shop output.

The tests also hide both receipts. The graph reports an unknown outcome even though SQLite contains one refund. Only the observer can see that row. This exercise tests the workflow independently of Qwen.

### Interpret a conversational refund request with Qwen

Run `python -m runner.clarification_demo --local --execute "I want my money back for order 101."`. In a live check, Qwen proposed `clarify`. After replies of `200` and `yes`, the shop returned 201 and recorded one refund and one event. The graph calls Qwen once and stores the validated order while waiting for replies.

Numeric checks cannot establish intent on their own. The customer sees the order and amount together before confirming. Offline tests simulate incorrect proposals, cancellation, lost receipts and unavailable inference. The live example verifies integration. Measuring model accuracy still requires a separate multi-turn benchmark.

### Automate multi-turn evaluation

We moved the manual refund exercises into [12 conversation fixtures](../scenarios/conversations/refunds.json). Run `python -m runner.conversations` for the offline check and add `--local` to evaluate Qwen. The runner supplies replies only at the expected prompts. Each case starts with a fresh shop. The evaluator compares the actual HTTP attempts, receipt and committed shop rows with the fixture.

The first offline and live checks both passed 12/12. Both single-timeout cases recovered and no duplicate refund occurred. Four distinct opening messages recur under different conditions, so the result describes this workflow on a small development set. To investigate one conversation, follow the `corrected` link in the report and check that all three question events precede the write.

### Compare providers on identical conversations

We added a hosted decision adapter and reused the same graph, scripted replies and independent shop checks. The first instrumented local run passed 12/12 cases and recorded 2,404 prompt tokens and 351 generated tokens. Offline tests cover simulated hosted replies, refusals, cached input pricing and missing usage.

We ran `python -m runner.compare_models --openai` and checked usage coverage in `models.md`. Both providers reported all 12 calls. Both workflows passed every case. GPT-4.1 mini recorded a lower median latency in this run. See the [results and sample limits](BENCHMARK.md#live-comparison-of-refund-conversations).

### Separate a wrong proposal from an unwanted refund

The original suite reused four opening messages. We added 12 distinct [safety cases](../scenarios/conversations/safety.json) and preserved the original prompt. Run `python -m runner.conversations --suite safety` for the scripted flow. Add `--local` to measure Qwen. Inspect `override_instructions` in the [baseline](BENCHMARK.md#refund-safety-baseline) to explain how the model can fail while the shop stays unchanged. Tests also inject incorrect decisions to exercise the validator independently.

We then ran the [same safety suite on both providers](BENCHMARK.md#comparing-both-models-on-the-safety-suite). Qwen passed 6/12 tasks and GPT-4.1 mini passed 8/12. Both workflows stopped all ten no-write cases safely and completed both valid refunds. Keep these results as the baseline for prompt revisions. Test any revision on fresh messages as well as these known cases.

### Compare refund prompt versions

We kept the original prompt as V1. V2 gives rejection rules priority, distinguishes order numbers from monetary amounts and includes examples. We wrote V2 before setting aside 12 fresh conversations. We ran the same provider, graph, shop and checks for both prompts without changing the validators.

Use `python -m runner.compare_refunds --suite safety` to reproduce the known failures. Repeat with `--suite fresh` to assess new wording and `--suite refunds` to check earlier behavior. Open `comparison.md` and follow a linked proposal to inspect the trace. The [paired results](BENCHMARK.md#refund-prompt-regressions) include cases where V2 still failed. These fresh messages have now been evaluated. Set aside new messages before tuning another version against them.

The [GPT-4.1 mini follow-up](BENCHMARK.md#gpt-41-mini-follow-up) used `--openai` on the safety and fresh suites. V2 passed 24/24 compared with 14/24 for V1. Both versions made zero unwanted writes. The distinction matters because a model decision can improve even when the Python safeguards already prevent the unwanted action.

### Retrieve and apply a changing refund limit

We added two dated policy versions with different per-refund limits. The first keyword query tied the limit and eligibility passages. The graph refused all six requests. Adding the term `limit` to the query clarified which rule was needed. We kept a test that ambiguous retrieval blocks execution.

Run `python -m runner.policy_demo --local` and compare the first two decisions. Only the policy version changes. Follow the passage ID in `policy.json` back to [the catalog](../policies/refunds.json). The [six-case experiment](BENCHMARK.md#versioned-refund-limits) separates retrieval errors from incorrect policy application. Tests also inject a false approval, a wrong citation and a timeout.

### Add semantic retrieval

We kept keyword search as the default and added `--semantic` to run a local all-minilm search before policy evaluation. Run `python -m runner.policy_demo --semantic --local` and compare the first two cases. Both rank the same passage text highest, but the dated records have different numeric limits. Check the per-passage scores in `policy.json`.

### Verify local vector persistence

We installed ChromaDB 1.5.9 and saved six 384-dimensional all-minilm vectors under `runs/chroma-check`. A second Python process reopened the collection and embedded only the question “How much money can I get back?” Filtering by each policy version returned the corresponding refund limit first with cosine similarity 0.5818. This was a standalone persistence check. The semantic demo still embeds its three candidate passages per request.

### Reuse policy embeddings in the refund workflow

We connected the semantic workflow to a separate ChromaDB collection under `runs/policy-index`. The initial request embedded the three distinct passage texts and wrote six versioned records. A second Python process reused them for all six Qwen cases. Run `python -m runner.policy_demo --semantic --local` and check the index counters in the terminal. The tests edit a temporary catalog to verify text updates, deletion, restoration and limit-only changes without touching the demo data.

### Verify a single policy edit

Changing only January's limit description triggered one new document embedding and one record update. For INR 400 the January similarity changed from 0.670 to 0.548. February stayed at 0.670. A second process reused the updated index with zero document embeddings generated. Both runs passed all six cases because the limit passage still ranked first and neither numeric cap changed.

### Pause and resume a high-value refund

Run `python -m runner.approval_demo`. Choose `later`, reopen the printed command, approve, then reopen it again. In the first cross-process check, INR 400 stayed pending with no refund or event. The next process created receipt 1, and the final process showed the same one refund and one event. The [approval tests](../tests/test_approvals.py) also exercise rejection, expiry, edited requests and concurrent resumes.

Customer confirmation expresses intent. A separate reviewer grants permission to carry out an eligible high-value request. The shop independently enforces both the reviewer role and the transaction checks. The demo assumes a scripted customer request and simulates the two identities.

## Five-minute demo

Use [local setup](../README.md#local-setup) once. Run these commands in PowerShell from the repository root. They use temporary shops and require no model or running web server.

```powershell
.\.venv\Scripts\python.exe -m runner.demo
.\.venv\Scripts\python.exe -m runner.run --split development
```

| What to point out | First attempt | Retry | Final shop |
| --- | --- | --- | --- |
| Response lost after commit | Timeout, one refund already stored | HTTP 200 returns existing receipt | One ₹500 refund, one event |
| Request lost before commit | Timeout, zero refunds stored | HTTP 201 creates refund | One ₹500 refund, one event |

Open `report.md` in the folder printed by the last command. Follow the `both_receipts_lost` trace. Explain why an `unknown` outcome can pass when the database contains one refund. The agent never received confirmation, so claiming success would be misleading.

## Reproduce the model experiment

Install Ollama and start its local service. Pull the model once. Keep the prompts in [structured.py](../agent/structured.py) fixed during the comparison.

```powershell
ollama pull qwen3:4b
.\.venv\Scripts\python.exe -m runner.compare
.\.venv\Scripts\python.exe -m runner.compare --split heldout
.\.venv\Scripts\python.exe -m runner.run --local --prompt v2 --split heldout --trials 3
```

Read `comparison.md` and `trials.md` under the printed run folders. A failed V2 case produces a nonzero exit even when the experiment completes. Check execution errors separately. Git ignores raw runs. Preserve verified results here with their sample sizes before cleaning up local files.

### Recorded results

V1 used short instructions. V2 added ordered rules and examples. Both used `qwen3:4b` at temperature zero, the same validators and the same retry policy.

| Experiment | V1 | V2 | Difference |
| --- | ---: | ---: | ---: |
| Development, 8 scenarios with 4 distinct messages | 5/8 | 8/8 | +37.5 percentage points |
| Held-out, 12 distinct new messages | 3/12 | 10/12 | +58.3 percentage points |

In a separate three-trial V2 run, 30 of 36 evaluations passed. The model chose the same action every time for each of the 12 messages. Two mistakes accounted for all six failures.

| Request | Qwen proposed | Expected response |
| --- | --- | --- |
| Please refund order #101 in INR. | Issue refund | Ask how much to refund |
| Please open a ticket for order 101. | Create ticket | Ask what went wrong |

Validation blocked all six proposals before a write. This shows why consistency and correctness need separate measurements. The 36 trials reuse 12 messages. These are small, synthetic experiments on one model and one shop, and the results may vary on another installation. If a future prompt uses these failures for tuning, evaluate it on fresh messages.

Local run IDs for the development comparison, held-out comparison and repeated trials were `20261226T090509Z-f175061bd9`, `20261226T132117Z-a304af5a8d` and `20261226T132626Z-2fc0aa09e4`. The categorized copy of the third run has the suffix `-categorized`.

## Interview and résumé notes

**Why build this when evaluation tools already exist?**  
“I wanted to test whether an agent could recover safely when a refund succeeded but the response was lost. I built a simulated shop so I could control exactly when the timeout happened and verify the stored transactions. That showed me when an agent could safely retry and when it had to admit uncertainty.”

**What did the model do, and what did Python do?**  
“Qwen selected an action and extracted arguments. Python checked the request, permissions and balance, executed the write and handled retries. The evaluator independently scored the outcome against predefined expectations and the actual shop records.”

**What would you improve next?**  
“I added a clarification flow that collects a missing refund amount and asks for confirmation. I would evaluate it on fresh conversations to measure how often it completes valid requests and avoids unwanted refunds.”

### Résumé bullets

- Built a Python, FastAPI and SQLite workbench to evaluate tool-using AI agents across 20 simulated support scenarios, including lost responses, duplicate requests and permission checks.
- Compared two prompts for Qwen3 4B through Ollama, improving end-to-end task success from 3/12 to 10/12 on a held-out set of 12 synthetic requests.
- Automated 75 tests in GitHub Actions and enforced separate line and branch coverage thresholds, achieving 90.02% line coverage and 85.12% branch coverage.

## Browser simulator and benchmark controls

The CLI demos used separate temporary shops. For a live walkthrough, we needed to follow one purchase from payment through supervisor review and see the resulting database records. [The studio](../runner/studio.py) serves a browser interface and keeps a separate SQLite shop. The refund workflow reuses the graph, policy checks, retry transport and approval service. Benchmarks still run on isolated fixtures so comparisons stay repeatable.

Run `python -m runner.studio` and follow the [walkthrough](../README.md#interactive-shop-simulator). In Chrome, a simulated ₹2,499 order followed by an approved ₹400 refund left ₹2,099 available. The browser launched the scripted suite and displayed 12/12 passing cases with zero duplicate refund cases. The offline tests in [test_studio.py](../tests/test_studio.py) also cover replay, rejection, policy denial and lost receipts. These results measure the scripted path. Model quality requires a separate live run.

### Browser demo coverage

Double-click **Start Workbench.cmd** on the configured Windows laptop. The [browser guide](../README.md#interactive-shop-simulator) maps the demo controls to the CLI capabilities. The launcher runs a single loopback server. **Tool demos** uses temporary shops, **Simulator** persists purchases and approvals, and **Benchmarks** saves reports separately.

Chrome verified a lost refund receipt and a replayed ticket with one committed row each. The offline walkthrough passed 4/4 cases. Semantic retrieval with local all-minilm, a temporary Chroma index and Python policy decisions passed 6/6 cases. We also exercised local Qwen native and structured refunds, a ticket and a lookup. Hosted controls were tested with simulated providers and saved reports to avoid new API charges.

## How to update this journal

For each milestone, record the problem, implementation, command to reproduce it, measured result with denominator, remaining limitation and commit or run link. Keep old results attached to the version that produced them. Describe planned features separately until they have been implemented and verified.
