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

Use a scripted model for repeatable local runs and a hosted model for later comparisons.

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

For a live decision, use an OpenAI API key in your current PowerShell session. The following prompt hides your input. Live requests send the supplied message to OpenAI and may incur API charges. Use synthetic data.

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

The local demo gives every caller the same synthetic read-only session. With the initial sample data:

| Request | Expected response |
| --- | --- |
| `GET /orders/101` | 200, paid, 50,000 paise (₹500) remaining |
| `GET /orders/102` or `GET /orders/103` | 200, pending or cancelled respectively |
| `GET /orders/999` | 404, `order_not_found` because the session allows this ID but no row exists |
| `GET /orders/104` | 403, `order_access_denied` because the session excludes this ID |

`remaining_minor` is the original amount minus recorded refunds. A positive balance alone does not make an order eligible for a refund. The order must also be paid.

## SQLite design

The [schema](mock_api/schema.sql) defines four tables. The API supports health checks and order lookup.

| Table | What each row represents |
| --- | --- |
| `orders` | A simulated purchase with a payment status, amount, and currency |
| `refunds` | A completed refund linked to an order and a unique request key |
| `tickets` | A support case linked to an order |
| `side_effects` | A record of one refund or ticket creation that took effect |

Store amounts as integers in the smallest currency unit. For example, ₹50 is 5,000 paise. Refunds inherit the order's currency.

### Refund retry example

Suppose the shop completes a refund but the response times out. The agent should retry with the same request key (the idempotency key). The shop should return the original refund if the order and amount match, and reject reuse of the key with different details.

The database enforces unique refund keys. The refund handler will also need to check that the order is paid and that total refunds stay within the order amount. It should record the refund and its side effect in one transaction before simulating a timeout. A successful retry leaves one refund and one event for that request.
