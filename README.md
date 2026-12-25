# Agent Reliability Workbench

How can a support agent recover when a shop processes a refund but the request times out? The goal is to check that the customer receives exactly one refund, even if the agent retries.

## Design documents

| Document | When to use it |
| --- | --- |
| [High-level design (HLD)](docs/HLD.md) | Understand the architecture, design choices, experiments and two-phase roadmap. |
| [Low-level design (LLD)](docs/LLD.md) | Implement the API, database transactions, agent workflow, failure scenarios and scoring rules. |

Start with the [lost refund response](docs/HLD.md#a-failure-worth-demonstrating), then follow the [example scenario](docs/LLD.md#example-scenario) through the system. Both documents are editable Markdown. The diagrams use Mermaid.

## Planned workflow

1. Simulate orders, refunds, and support tickets with FastAPI and SQLite.
2. Run a LangGraph agent against scenarios such as timeouts and duplicate requests.
3. Check the resulting shop records and report failures, latency, and model costs.

Use scripted decisions for repeatable runs and local or hosted models for comparisons.

## Local setup

From the repository root in Windows PowerShell, create the environment and install the dependencies.

```powershell
python3.14 -m venv .venv
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

In VS Code, use **Python: Select Interpreter** to select `.venv\Scripts\python.exe`.

## Initialize the local shop

Run this from the repository root to create the four tables in `mock_api/shop.db` and print the orders.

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

Use an OpenAI API key in your current PowerShell session. The following prompt hides your input. Hosted requests send the supplied message to OpenAI and may incur API charges. Use synthetic data.

```powershell
$env:OPENAI_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'OpenAI API key' -AsSecureString)).Password
.\.venv\Scripts\python.exe -m agent.lookup --live "What is the status of order 101?"
.\.venv\Scripts\python.exe -m agent.lookup --live "Where is my order?"
Remove-Item Env:OPENAI_API_KEY
```

The default model is `gpt-5-mini`. Set `OPENAI_MODEL` to change it to another model supporting strict function calls through the [Responses API](https://developers.openai.com/api/docs/guides/function-calling). Each invocation prints the decision and a reply. There is no conversation memory yet.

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

The local demo gives every caller the same synthetic session with order read and refund write permissions. With the initial sample data:

| Request | Expected response |
| --- | --- |
| `GET /orders/101` | 200, paid, 50,000 paise (₹500) remaining |
| `GET /orders/102` or `GET /orders/103` | 200, pending or cancelled respectively |
| `GET /orders/999` | 404, `order_not_found` because the session allows this ID but no row exists |
| `GET /orders/104` | 403, `order_access_denied` because the session excludes this ID |

`remaining_minor` is the original amount minus recorded refunds. A positive balance alone does not make an order eligible for a refund. The order must also be paid.

## Issue a simulated refund

With the local API running, this PowerShell example refunds ₹200 from the seeded ₹500 order. It modifies the local database. The AI agent still supports lookup only.

```powershell
$headers = @{ 'Idempotency-Key' = 'demo-101-refund-1' }
$body = '{"order_id":"101","amount_minor":20000}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/refunds -Headers $headers -ContentType 'application/json' -Body $body
```

The first request returns 201. Repeat the same command to get 200 with the same receipt. Order 101 should have ₹300 remaining after both calls. Reusing the key with a different amount returns 409. Only use a new key for a separate intended refund.

## SQLite design

The [schema](mock_api/schema.sql) defines four tables. The API supports health checks, order lookup and simulated refunds.

| Table | What each row represents |
| --- | --- |
| `orders` | A simulated purchase with a payment status, amount, and currency |
| `refunds` | A completed refund linked to an order and a unique request key |
| `tickets` | A support case linked to an order |
| `side_effects` | A record of one refund or ticket creation that took effect |

Store amounts as integers in the smallest currency unit. For example, ₹50 is 5,000 paise. Refunds inherit the order's currency.

### Refund retry example

Suppose the shop completes a refund but the response times out. The agent should retry with the same request key (the idempotency key). The shop should return the original refund if the order and amount match, and reject reuse of the key with different details.

The database enforces unique refund keys. The refund handler checks payment status and the available balance, then records the refund and its side effect in one transaction. A matching retry returns the saved receipt. Simulating a lost response is a future step.
