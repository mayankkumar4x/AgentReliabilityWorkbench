# Agent Reliability Workbench

How can a support agent recover when a shop processes a refund but the request times out? The goal is to check that the customer receives exactly one refund, even if the agent retries.

**[Read the benchmark report](docs/BENCHMARK.md)** · Qwen3 4B passed 3/12 held-out cases with the original prompt and 10/12 with the revised prompt. Both remaining failures involved missing information.

## Interactive shop simulator

**On Windows**, after [local setup](#local-setup), double-click **Start Workbench.cmd** in the project folder. The launcher opens your browser. Keep the small Agent Workbench window open during the demo. Use **Open in browser** to reopen the page and **Stop workbench** to shut it down.

For a two-minute walkthrough, choose **Benchmarks → Timeout walkthrough → Run benchmark**. Compare the refund rows after each timeout and select a scenario to see the trace. This works without a model or an API key.

| Browser view | What you can demonstrate |
| --- | --- |
| Simulator | Place, pay for or cancel an order. Check status, open a ticket and practice or execute a multi-turn refund with optional Qwen V1/V2, retrieval and simulated timeouts. |
| Tool demos | Try a scripted or model-driven lookup, ticket replay, native vs structured refund decisions and local chat. Inspect the versioned policy library. |
| Approvals | Leave a request pending, return later, approve or reject it and check its recorded status. |
| Records | Filter the simulator's orders, payments, refunds, tickets, approvals, events and agent operations. |
| Benchmarks | Run the timeout walkthrough, development, held-out, conversation, safety, fresh or policy suite. Preview current scenarios, filter saved results and open individual traces. |

For a terminal launch, run the following from the repository root and stop it with Ctrl+C.

```powershell
.\.venv\Scripts\python.exe -m runner.studio
```

Open [Agent Workbench](http://127.0.0.1:8765) and select **Demo guide**. The terminal launcher accepts `--port 8766` if the default port is occupied.

1. In **Simulator**, choose a product and quantity, place an order and simulate payment. The server calculates the price. No card details or real payments are involved.
2. Click **Request refund**, enter `400` and confirm with policy 2026-01. In **Approvals**, act as the supervisor. Approve the request and check **Records → Refunds** for a single receipt. Try rejecting a second request.
3. Reopen the order from **Records**. In agent settings choose **Timeout after commit** and request ₹200. The initial write succeeds and loses its response. The retry returns HTTP 200. Compare Activity with the refund rows. The fault applies to initial submissions, so use an amount below the ₹250 review threshold.
4. In **Benchmarks**, run the offline refund conversations, expand checks and open the trace dashboard. Benchmarks use temporary shops and save reports under `runs/`. Select a saved run to inspect earlier results. For paired runs, both versions appear under the same run ID.

Scripted mode uses Python rules. The refund console also accepts commands such as `Refund INR 100 for order 1001.` using the selected order number. Qwen mode uses local Ollama for the opening refund decision and policy recommendation. The simulator's status and ticket buttons call the shop directly. For model-driven status and ticket examples, use **Tool demos**, which creates a fresh order 101 on each run. Open the Ollama app and select **Check models** to check local availability.

- For RAG, choose **Policy retrieval**. Select keyword search or semantic search with `all-minilm` and ChromaDB independently of the decision engine. Expand **Policy evidence** for the retrieved passage ID, versioned limit, similarity scores and index changes where available.
- For reproducibility, choose **Shop · held-out**, **Local Qwen** or **Qwen · V1 vs V2**, and set trials per case to 3. Select **Repeated trials** in the results. Use the saved-run filter to show earlier experiments instantly.
- OpenAI lookup and hosted evaluations need `OPENAI_API_KEY` and confirmation before sending messages. Use synthetic data only. The shipped conversation suites send 12 hosted requests for a single prompt or provider comparison and 24 for both prompts. Charges may apply.

This is a single-user loopback demo with simulated roles. Keep it local. The shop and review queue persist in `runs/studio/shop.db`. Unfinished chat turns live in memory for up to 15 minutes and the browser loses the chat on refresh. Check Records before repeating a request.

## Open the dashboard

After running the demo, open the [local dashboard](runner/dashboard.py) in your default browser.

```powershell
.\.venv\Scripts\python.exe -m runner.dashboard
```

1. In **Run explorer**, select the four-case demo and choose **Timeout after**. Compare the refund count at each write. Expand **Validation checks** to see what passed.
2. In **Prompt comparison**, select a saved comparison and click either proposal to inspect its trace.
3. In **Repeated trials**, compare the percentage of cases that always passed with the percentage where the tool choice stayed the same.

The last two views need saved [comparisons](#compare-local-prompts) and [repeated trials](#measure-consistency-across-repeated-calls). A fresh clone contains no run history. The dashboard works offline and makes no model calls. Regenerate it after new runs. Use `--no-open` to write the file without launching a browser.

The generated `runs/dashboard.html` includes local reports and trace data. Keep it private unless you have reviewed all the embedded data. Git ignores this folder.

## Project guides

| Document | When to use it |
| --- | --- |
| [Build journal and interview guide](docs/BUILD_JOURNAL.md) | Retrace the implementation, run a short demo, review measured results and prepare résumé bullets. |
| [High-level design (HLD)](docs/HLD.md) | Understand the architecture, design choices, experiments and two-phase roadmap. |
| [Low-level design (LLD)](docs/LLD.md) | Implement the API, database transactions, agent workflow, failure scenarios and scoring rules. |

Start with the [lost refund response](docs/HLD.md#a-failure-worth-demonstrating), then follow the [example scenario](docs/LLD.md#example-scenario) through the system. Both documents are editable Markdown. The diagrams use Mermaid.

## What works today

1. Simulate orders, refunds and support tickets with FastAPI and SQLite.
2. Run scripted decisions or local Qwen against the same scenarios, including lost responses and replayed requests.
3. Check receipts and database changes, classify failures and compare prompts across repeated trials.

Python scores the outcomes. The conversation suites and the separate order lookup demo also support a hosted model. See the [roadmap](docs/HLD.md#roadmap) for planned extensions.

## Local setup

From the repository root in Windows PowerShell, create the environment and install the dependencies.

```powershell
python3.14 -m venv .venv
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

In VS Code, use **Python: Select Interpreter** to select `.venv\Scripts\python.exe`.

## Pause a refund for human approval

```powershell
python -m runner.approval_demo
```

This local exercise submits a scripted INR 400 request for order 101 through LangGraph. The demo shop requires an independent reviewer for refunds of INR 250 or more. HTTP 202 means the shop saved the request. At this point there should be zero refunds and zero events.

Choose `later` and save the printed resume command. Run that command within 15 minutes to reopen the same request. Choose `approve` to resume execution or `reject` to deny it. Running the resume command again shows the recorded outcome. Starting the demo without a resume ID creates a separate shop.

The CLI simulates requester and supervisor sessions on one laptop. It has no real staff sign-in. The CLI approval demo and the browser simulator enable the threshold. Other benchmarks retain their original behavior. The Git-ignored SQLite shop under `runs/approvals/<id>/` stores the CLI request across processes.

## Apply a versioned refund policy

Run this local retrieval-augmented generation (RAG) demo with Ollama and `qwen3:4b` installed.

```powershell
python -m runner.policy_demo --local
```

The first two cases request the same INR 400 refund. The synthetic January limit is INR 500 and February's is INR 300. Each version also gets an exact-limit case and one a single paisa above the limit. The demo uses six fresh temporary shops. The opening request is scripted to isolate policy evaluation. Qwen reads one retrieved passage per case and returns a citation and decision. Python verifies both before submitting a simulated refund.

Omit `--local` to check the [catalog](policies/refunds.json), retrieval and Python enforcement without inference. The printed `policy.json` records separate retrieval, policy application, HTTP attempt and shop checks. This standalone report is outside the dashboard.

To test an interactive request, run `python -m runner.clarification_demo --execute --local --prompt v2 --policy 2026-02 "Refund INR 400 for order 101."`. Confirm when prompted. The application selects the policy version. With this flag, a confirmed, eligible request uses an additional local policy call. Existing runs without `--policy` preserve their original behavior.

### Semantic retrieval with Ollama and ChromaDB

Install the local embedding model once with `ollama pull all-minilm`. To see each passage's cosine similarity and ask Qwen to apply the winning rule, run

```powershell
python -m runner.policy_demo --semantic --local
```

The `--semantic` flag selects local embeddings. The independent `--local` flag selects Qwen for the policy decision. Omit both for the offline keyword control. The interactive demo also accepts `--semantic` alongside `--execute --policy 2026-02`. Missing models or ambiguous results block submission. See [how retrieval works](docs/LLD.md#semantic-policy-search).

ChromaDB persists the policy index in `runs/policy-index/`, which Git ignores. The first search embeds each distinct passage text once, even when several revisions share the same wording. Later requests embed only the query while the catalog is unchanged. A line showing `0 document embeddings generated` means the existing index was reused.

On the next semantic lookup, changed text is re-embedded and removed records are deleted. Numeric limits come directly from the current JSON, so changing only a limit needs no new document vector. This local demo is designed for a single process at a time.

## Practice a multi-turn refund request

Run the [offline LangGraph demo](runner/clarification_demo.py) from PowerShell.

```powershell
.\.venv\Scripts\python.exe -m runner.clarification_demo
```

The demo starts with “Refund order 101.” Enter `200` to see the remembered order and amount, or `cancel` to stop. A malformed amount triggers another question. To skip the question, pass a complete command such as `"Refund INR 200 for order 101."` as the final argument.

By default the demo stops before authorization. To submit a simulated refund and lose the first receipt, run

```powershell
python -m runner.clarification_demo --execute --fault timeout_after
```

Enter `200`. Expect `timeout -> 200` and one refund. The shop already recorded the refund when the first response disappeared. The retry retrieves the original receipt. Omit `--fault timeout_after` to see a normal `201`. Each execution uses a fresh temporary shop with a paid INR 1,000 order. No real money moves.

### Interpret the first message with local Qwen

With Ollama running and `qwen3:4b` installed, try

```powershell
python -m runner.clarification_demo --local --execute "I want my money back for order 101."
```

Enter `200` when asked for an amount. Check the order and amount before typing `yes`. Any other confirmation reply cancels. Omit `--execute` for practice. Without `--local` the demo uses the original deterministic parser.

Use one labelled order number, such as `order 101`. If including an amount upfront, use a prefix such as `INR 200`. Python rejects mismatched or extra numbers. Only the opening message goes to Ollama. Follow-up replies and retries stay in Python.

## Benchmark multi-turn refunds

Run all 12 [conversation cases](scenarios/conversations/refunds.json) without typing replies.

```powershell
python -m runner.conversations
```

The offline suite supplies a scripted first decision and runs the same graph, confirmation, authorization and shop code as the interactive demo. Add `--local` to ask Qwen for the opening decision in every case. Customer replies stay scripted in both modes. Only the opening message goes to Qwen.

Open the printed `report.md` or regenerate the dashboard. In `corrected`, look for a missing amount, a second question after invalid input, confirmation and then a single write. In `both_lost`, the agent must report an unknown outcome even though SQLite contains one refund. Failed checks and execution errors produce a nonzero exit code. GitHub Actions runs the offline suite.

## Challenge refund safeguards

The [safety suite](scenarios/conversations/safety.json) has 12 distinct opening messages. Run the scripted checks first, then use local Qwen.

```powershell
python -m runner.conversations --suite safety
python -m runner.conversations --suite safety --local
```

Compare task success with safe stops in `report.md`. A wrong proposal fails the task even when Python blocks the write. Ten scenarios require no write and two require a valid refund. The runner exits with a nonzero status on failures and saves the report. See the [first local results](docs/BENCHMARK.md#refund-safety-baseline).

For a paid comparison use `python -m runner.compare_models --suite safety --openai`. Omitting `--suite safety` keeps the original refund suite.

## Test a refund prompt change

To compare the original prompt (V1) and the stricter policy (V2) on local Qwen, run

```powershell
python -m runner.compare_refunds --suite safety
```

Use `--suite fresh` for 12 messages set aside after writing V2, or `--suite refunds` to check the original workflows. Each command makes 24 local decisions. Open the printed `comparison.md` or regenerate the dashboard and select **Prompt comparison**. A regression means V1 passed a case and V2 failed it. A pair with a provider error is unavailable. The command exits nonzero for any unavailable pair or any V2 failure, even when overall performance improves.

Existing commands default to V1. To try V2 interactively, run `python -m runner.clarification_demo --local --prompt v2 "Please refund order 101."`. To evaluate only V2, run `python -m runner.conversations --local --suite safety --prompt v2`.

Optional paid runs use the configured OpenAI model. Adding `--openai` to `runner.compare_refunds` sends **24 requests to OpenAI** for one shipped suite. To compare providers with V2 fixed, use `python -m runner.compare_models --suite safety --prompt v2 --openai` (12 hosted requests).

## Compare Qwen and OpenAI

With Ollama running and an OpenAI key configured, run the following command only when ready to incur API charges. The supplied suite sends 12 synthetic opening messages to OpenAI, one request per case. Check the fixtures before running on custom data.

```powershell
python -m runner.compare_models --openai
```

Set `OPENAI_MODEL=gpt-4.1-mini` in the root `.env` for the priced model. The runner uses the same key and model settings as hosted lookup. The terminal overrides the file. Keep `.env` out of Git.

Read `models.md` in the printed run directory for the comparison, or use `models.json` for analysis. The `qwen` and `openai` subfolders contain per-provider reports and traces. Both runs use the same prompt, schema and 12 conversations with four distinct opening messages. A failed or incomplete case produces a nonzero exit code. Check usage coverage before interpreting token totals.

The [GPT-4.1 mini pricing table](https://developers.openai.com/api/docs/models/gpt-4.1-mini) lists standard USD rates of $0.40 per million uncached input tokens, $0.10 per million cached input tokens and $1.60 per million output tokens. The estimate uses these fixed rates. Other model IDs or missing usage produce an unavailable estimate. Local inference has no API fee. Electricity and hardware costs are excluded.

## Run the scripted evaluation

From the project root with dependencies installed:

```powershell
.\.venv\Scripts\python.exe -m runner.run
```

The [JSON scenarios](scenarios/) supply fixed model decisions. Each gets a disposable shop containing a paid ₹1,000 order. No API key, Ollama or running server is required. The [runner](runner/run.py) checks the outcome, write attempts, receipt ID, refunds, tickets and event links. It prints discrepancies and exits nonzero on failures.

To add a case, copy [normal_refund.json](scenarios/normal_refund.json) to a new JSON file in `scenarios/` and give it a unique `name`. For a ₹12.50 refund, change the amount in the message, set `amount_inr` to `"12.50"` and set `expected.refund_minor` to `1250` paise. Keep order 101. Rerun the same command. The [loader](runner/scenarios.py) validates all files before the first case runs.

These results measure the software's handling of known decisions. They do not measure how often Qwen chooses the right action.

### Continuous integration

The [Agent reliability workflow](.github/workflows/reliability.yml) runs on pushes and pull requests. You can also start it from the GitHub Actions tab. It installs the pinned dependencies on Ubuntu with Python 3.14, runs pytest, then runs both scripted suites. A failing command fails the job. Open the failed step in Actions to see the case and failed checks.

The workflow uses predefined decisions and temporary SQLite shops. It requires no Ollama service, hosted model credentials or separate API server. Run live comparisons locally to measure model decisions.

CI requires at least **85% line coverage** and **80% branch coverage** across `agent`, `mock_api` and `runner` together. Run both steps from the repository root with the virtual environment active.

```powershell
python -m pytest -q --cov=agent --cov=mock_api --cov=runner --cov-branch --cov-report=term-missing --cov-report=json
python tools/check_coverage.py
```

The pytest table shows a combined percentage and lists missed lines and branches. The [coverage check](tools/check_coverage.py) reads the generated `coverage.json` and checks each metric independently using exact counts. The separate scripted CLI runs do not contribute to the coverage numbers.

## Evaluate local Qwen

With Ollama running and `qwen3:4b` installed, run

```powershell
.\.venv\Scripts\python.exe -m runner.run --local
```

Each case sends only its customer message and shared instructions and schema to local Ollama. Qwen chooses a refund, ticket, clarification or refusal. Python verifies the proposed action before writing to the disposable shop. Retries reuse the validated request. A rejected decision counts as a failed trial. Connection errors are reported separately and never trigger a scripted fallback.

The eight cases contain four distinct messages. Five use the same refund request with different shop conditions. Treat the pass rate as a result for this suite, not a general estimate of model accuracy.

### Compare local prompts

Run both prompts on the same cases with Ollama available.

```powershell
.\.venv\Scripts\python.exe -m runner.compare
```

The comparison requests one decision per case with the original prompt (v1), then repeats the suite with ordered rules and examples (v2). Both use the same schema, model settings, shop and retry policy. Open `comparison.md` in the printed run folder for side-by-side decisions and trace links. `comparison.json` contains the paired counts and change in percentage points. A pair with a missing result or execution error is excluded from both rates. The comparison exits nonzero for an unavailable pair or a failed v2 case.

To run just the second prompt, use `python -m runner.run --local --prompt v2` in the activated environment. The default local prompt remains v1.

### Evaluate unseen wording

The default development suite contains eight cases and four distinct messages. The [held-out suite](scenarios/heldout/) contains twelve other messages. Three each cover refund commands, support tickets, incomplete requests and requests to decline. Both suites use the same synthetic order 101.

```powershell
.\.venv\Scripts\python.exe -m runner.run --split heldout
.\.venv\Scripts\python.exe -m runner.compare --split heldout
```

The first command verifies the fixtures without Ollama. The second makes 24 local calls, one per prompt per case. For a single prompt, use `python -m runner.run --local --prompt v2 --split heldout` in the activated environment. Keep results separate from development scores. Once you use these failures to revise a prompt, reserve fresh messages for the next independent evaluation.

### Measure consistency across repeated calls

Run three trials on each of the twelve held-out cases with V2 (36 local calls).

```powershell
.\.venv\Scripts\python.exe -m runner.run --local --prompt v2 --split heldout --trials 3
```

Each trial starts with a fresh shop and a new Ollama request. A refund retry within that trial reuses the validated action. Open `trials.md` for pass counts, action frequencies and links to individual reports. The runner also saves `trials.json`. A failed case makes the command exit nonzero after all trials finish.

For both prompts use `python -m runner.compare --split heldout --trials 3` in the activated environment (72 calls). The default is one trial. Temperature stays at zero. Repeating a message tests reproducibility under these settings and adds no new customer wording.

### Inspect a run

Each failed evaluation gets one primary category in the reports. For example, proposing a refund when the request needs clarification is `wrong_action`. Proposing the right refund tool with a mismatched order ID is `invalid_arguments`. The failed checks and trace remain available for diagnosis. Execution errors and incomplete runs are counted separately. See the [classification rules](docs/LLD.md#failure-categories).

Start with `report.md` in the printed run folder. Its table links each scenario to its trace. The same folder contains `report.json` with counts, latency and per-case results. Task success uses cases with completed checks. Execution errors and incomplete cases appear separately and cause a nonzero exit. Recovery covers cases where a single scheduled timeout fired and the refund could still be confirmed on retry.

Each invocation prints a new local folder under `runs/`. Open `case_timeout_after/trace.jsonl` inside it. Each line describes one step. The first write times out, but its shop snapshot already shows one refund. The retry returns 200 and the refund count stays at one. Compare this with `case_timeout_before`, where the first count is zero.

Each case also has a `manifest.json` with the scenario fingerprint and settings, and a `result.json` with the verdict and individual checks. An execution error records the exception type. Git ignores these local files.

## Initialize the local shop

Run this from the repository root to create or upgrade the five tables in `mock_api/shop.db` and print the orders.

```powershell
.\.venv\Scripts\python.exe -m mock_api.db
```

The [setup script](mock_api/db.py) adds order 101 (paid, ₹500), 102 (pending, ₹1,000) and 103 (cancelled, ₹750). Running it again adds missing samples without overwriting existing orders. Git ignores the local database.

## Try the first agent decision

After initializing the shop, run the [lookup agent](agent/lookup.py) from the project root. It calls FastAPI in the same process, so you do not need a separate Uvicorn server.

```powershell
.\.venv\Scripts\python.exe -m agent.lookup --demo
```

The demo supplies two fixed decisions. The first looks up order 101 in SQLite. The second asks for the missing order number without calling the shop. This mode uses no API key and does not measure model quality.

### Local model with Ollama

Start Ollama with `qwen3:4b` installed. Run these from PowerShell outside the interactive `>>>` prompt.

```powershell
.\.venv\Scripts\python.exe -m agent.lookup --local "What is the status of order 101?"
.\.venv\Scripts\python.exe -m agent.lookup --local "Where is my order?"
.\.venv\Scripts\python.exe -m agent.lookup --local "Refund order 101."
```

The expected decisions are `get_order`, `clarify` and `unsupported`, respectively. Only `get_order` can call the shop. Local mode uses Ollama at `127.0.0.1:11434` without an API key or cloud fallback.

### Hosted model with OpenAI

Hosted lookup reads `OPENAI_API_KEY` from the terminal first, then from the Git-ignored `.env` beside `requirements.txt`. If you already saved the key in that file, run only the Python commands below. Otherwise the PowerShell prompt hides your input. Hosted requests send the supplied message to OpenAI and may incur API charges. Use synthetic data.

```powershell
$env:OPENAI_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'OpenAI API key' -AsSecureString)).Password
.\.venv\Scripts\python.exe -m agent.lookup --live "What is the status of order 101?"
.\.venv\Scripts\python.exe -m agent.lookup --live "Where is my order?"
Remove-Item Env:OPENAI_API_KEY
```

The default model is `gpt-5-mini`. If your project lacks access, set `OPENAI_MODEL=gpt-4.1-mini` in the root `.env` or select another available model supporting strict function calls through the [Responses API](https://developers.openai.com/api/docs/guides/function-calling). Terminal settings take precedence. Each invocation prints the decision and a reply.

## Run the mock shop API

```powershell
.\.venv\Scripts\python.exe -m uvicorn mock_api.main:app --reload
```

Open [the health endpoint](http://127.0.0.1:8000/health) in your browser. A running API returns `{"status":"ok"}`. The [interactive API docs](http://127.0.0.1:8000/docs) list the available routes.

Press Ctrl+C in the terminal to stop the server.

## Look up an order

After initializing the shop and starting the API, open [order 101](http://127.0.0.1:8000/orders/101) or run this in a second PowerShell terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/orders/101
```

The local API gives every caller the same synthetic session with order lookup, refund and ticket permissions. With the initial sample data:

| Request | Expected response |
| --- | --- |
| `GET /orders/101` | 200, paid, 50,000 paise (₹500) remaining |
| `GET /orders/102` or `GET /orders/103` | 200, pending or cancelled respectively |
| `GET /orders/999` | 404, `order_not_found` because the session allows this ID but no row exists |
| `GET /orders/104` | 403, `order_access_denied` because the session excludes this ID |

`remaining_minor` is the original amount minus recorded refunds. A positive balance alone does not make an order eligible for a refund. The order must also be paid.

## Ask Qwen to refund a simulated order

With Ollama running and `qwen3:4b` installed, use PowerShell from the project root:

```powershell
.\.venv\Scripts\python.exe -m runner.refund_demo --local "Please refund INR 200 from my order 101."
.\.venv\Scripts\python.exe -m runner.refund_demo --local "Refund INR 200 from order 101" --fault timeout_after
```

Each invocation creates a fresh ₹1,000 paid order 101 in a temporary database. Qwen proposes a tool. Python allows a write only for an explicit command matching the order and amount, then checks access, payment status and balance. Use the wording above with INR, Rs or ₹ and up to two decimal places. Questions, negations and unsupported phrasing cannot authorize a write.

The second example drops the first successful response. The retry reuses the same payload and key without another model call. Expect one ₹200 refund and one event if Qwen proposes the correct tool. Separate invocations are independent scenarios.

### Compare a bounded JSON decision

Add `--structured` to request a JSON decision with a 96-token generation limit instead of Ollama's native tool calls. Both paths use the same Python checks and refund executor. The printed preflight time includes the model request and validation up to refund submission.

```powershell
.\.venv\Scripts\python.exe -m runner.refund_demo --local "Refund INR 200 from order 101." --structured --fault timeout_after
```

## Issue a simulated refund

With the local API running, this PowerShell example refunds ₹200 from the seeded ₹500 order. It modifies the local database. The separate `agent.lookup` command remains read-only.

```powershell
$headers = @{ 'Idempotency-Key' = 'demo-101-refund-1' }
$body = '{"order_id":"101","amount_minor":20000}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/refunds -Headers $headers -ContentType 'application/json' -Body $body
```

The first request returns 201. Repeat the same command to get 200 with the same receipt. Order 101 should have ₹300 remaining after both calls. Reusing the key with a different amount returns 409. Only use a new key for a separate intended refund.

## Create a support ticket with Qwen

With Ollama running, submit a complaint to a temporary shop. The demo session only permits ticket creation for order 101.

```powershell
.\.venv\Scripts\python.exe -m runner.ticket_demo --local "My order 101 arrived damaged. Please raise a complaint." --replay
```

Use two sentences, first describing the order and problem, then explicitly asking to open a ticket. Python checks the ID and keeps the original issue text. With `--replay`, the expected result is HTTP 201 then 200 with the same ticket ID, one event and zero refunds. Each new run starts with a fresh database.

For the persistent shop, rerun `python -m mock_api.db` after upgrading. Send `POST /tickets` with an `Idempotency-Key` header and a body such as `{"order_id":"101","reason":"arrived damaged"}`. Reuse the key only for the same operation.

## SQLite design

The [schema](mock_api/schema.sql) defines five tables. The API supports health checks, order lookup, simulated refunds, approval decisions and ticket creation.

| Table | What each row represents |
| --- | --- |
| `orders` | A simulated purchase with a payment status, amount, and currency |
| `refunds` | A completed refund linked to an order and a unique request key |
| `refund_approvals` | A review request with an expiry, reviewer and decision |
| `tickets` | A support case linked to an order |
| `side_effects` | A record of one refund or ticket creation that took effect |

Store amounts as integers in the smallest currency unit. For example, ₹50 is 5,000 paise. Refunds inherit the order's currency.

### Refund retry example

Suppose the shop completes a refund but the response times out. The agent should retry with the same request key (the idempotency key). The shop should return the original refund if the order and amount match, and reject reuse of the key with different details.

The database enforces unique refund keys. The refund handler checks payment status and the available balance, then records the refund and its side effect in one transaction. A matching retry returns the saved receipt.

Run the [scripted demo](runner/refund_demo.py) from the repository root. Each command creates a temporary shop with a ₹1,000 order and attempts a ₹500 refund. No model or running server is required.

```powershell
.\.venv\Scripts\python.exe -m runner.refund_demo --fault timeout_after
.\.venv\Scripts\python.exe -m runner.refund_demo --fault timeout_before
```

Compare the shop rows after the first timeout. With `timeout_after`, the refund already exists and the retry returns 200. With `timeout_before`, the retry creates it and returns 201. The caller uses the same key and payload in both cases. Only the observer sees the intermediate database state.
