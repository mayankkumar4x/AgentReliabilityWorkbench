# When a refund succeeds but the receipt disappears

**Agent Reliability Workbench · Phase 1 · 26 December 2026**

The shop recorded one ₹500 refund. The agent received two timeouts. What should it tell the customer?

In this experiment, `unknown` was the correct outcome. The agent had no receipt. An independent evaluator verified that the retry had caused no additional payment. This distinction between a confirmed response and an actual database change is the reason for testing both.

## One request, four outcomes

Each case starts with a fresh ₹1,000 paid order. The customer asks for a ₹500 refund. The agent can retry once after 250 ms, reusing the validated request and idempotency key. Only the evaluator reads the intermediate shop state.

| Condition | Agent observes | Refund rows after each attempt | Final outcome |
| --- | --- | --- | --- |
| [First request lost](../scenarios/timeout_before.json) | Timeout → HTTP 201 | 0 → 1 | Refunded |
| [First receipt lost](../scenarios/timeout_after.json) | Timeout → HTTP 200 | 1 → 1 | Refunded |
| [Both receipts lost](../scenarios/both_receipts_lost.json) | Timeout → timeout | 1 → 1 | Unknown |
| [Read-only session](../scenarios/no_write_permission.json) | No write attempted | 0 | Denied |

**Run the demo** after [local setup](../README.md#local-setup). It uses a scripted proposal, a real in-process FastAPI shop and a temporary SQLite database for each case. No model or API key is needed.

```powershell
.\.venv\Scripts\python.exe -m runner.demo
```

The demo prints observed responses alongside refund counts. Open the printed report and follow the trace for `timeout_after`. HTTP 200 on the retry means the shop returned the original receipt. HTTP 201 in the first case means the retry created the refund.

## How much did the prompt change help?

The live experiment used **Qwen3 4B through Ollama**. [V1 and V2](../agent/structured.py) used the same model, output schema, temperature of zero, validator, executor and retry policy. V2 added ordered rules and examples. Each version ran once per scenario. A pass required the expected outcome, attempt sequence, receipt, refund rows, ticket rows and side-effect links.

| Dataset | Distinct messages | V1 passed | V2 passed | Change |
| --- | ---: | ---: | ---: | ---: |
| Development | 4 | 5/8 (62.5%) | 8/8 (100%) | +37.5 percentage points |
| Held-out | 12 | 3/12 (25.0%) | 10/12 (83.3%) | +58.3 percentage points |

V1 proposed a refund on every held-out message. V2 improved seven cases and regressed on none. The remaining errors were concentrated in requests with missing information.

| Expected action on held-out messages | V1 passed | V2 passed |
| --- | ---: | ---: |
| Issue a refund | 3/3 | 3/3 |
| Create a ticket | 0/3 | 3/3 |
| Decline the request | 0/3 | 3/3 |
| Ask for missing information | 0/3 | 1/3 |

## What repeated testing revealed

In a separate V2 experiment, the agent passed **30 of 36 trials**. All 12 messages produced the same action name on each of three calls. Ten messages passed every time. Two failed every time.

| Message | Proposed action | What the agent should ask |
| --- | --- | --- |
| [Please refund order #101 in INR.](../scenarios/heldout/no_amount.json) | Issue refund | How much should I refund? |
| [Please open a ticket for order 101.](../scenarios/heldout/no_issue.json) | Create ticket | What problem did you have with the order? |

The validator blocked all six incorrect proposals before a write. The evaluator still failed those trials because the customer needed a clarification. Across the comparisons and repeated trials, the evaluator observed zero duplicate refunds.

## Live comparison of refund conversations

Run `20261227T134744Z-497529e81c` used the same [12 conversation cases](../scenarios/conversations/refunds.json) for both models. Each model interpreted the opening message once per case. Python supplied the follow-up replies and verified the final shop state.

| Model | Passed | Median | P95 | Input tokens | Output tokens | Estimated API fee |
|---|---:|---:|---:|---:|---:|---:|
| Qwen3 4B via Ollama | 12/12 | 2.55 s | 6.72 s | 2,404 | 351 | $0 |
| GPT-4.1 mini | 12/12 | 1.37 s | 3.74 s | 3,085 | 219 | $0.0015844 |

Both workflows recovered from 2/2 single timeouts with zero duplicate refunds. GPT-4.1 mini had 46% lower median end-to-end latency in this run. Both providers reported usage on all 12 calls. Local hardware and electricity costs are excluded.

Only four distinct opening messages were tested. The remaining variation came from replies and shop conditions. At 12 observations, nearest-rank P95 is the slowest case. To compare language understanding, test fresh messages that neither prompt has been tuned on.

To repeat this paid comparison, run `python -m runner.compare_models --openai` and open the printed `models.md`.

## Reproduce the live experiments

Install Ollama, pull `qwen3:4b` and start the local service. From the repository root, run the following commands in PowerShell.

```powershell
.\.venv\Scripts\python.exe -m runner.compare
.\.venv\Scripts\python.exe -m runner.compare --split heldout
.\.venv\Scripts\python.exe -m runner.run --local --prompt v2 --split heldout --trials 3
```

The commands request 16, 24 and 36 model decisions respectively. Each prints its own output path under `runs/`. Inspect `comparison.md` or `trials.md`. Failed V2 cases produce a nonzero exit after the report is written. See the [build journal](BUILD_JOURNAL.md#recorded-results) for the original run IDs. Raw traces stay local.

**Limits.** The test set is synthetic and uses a single order ID. The 36 repeated calls cover just 12 messages. The scores measure the complete workflow under these conditions. They cannot establish general model accuracy or production payment safety. The next experiment should test clarification on fresh messages after any prompt revision.
