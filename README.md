# Agent Reliability Workbench

How can a support agent recover when a shop processes a refund but the request times out? The goal is to check that the customer receives exactly one refund, even if the agent retries.

## Planned workflow

1. Simulate orders, refunds, and support tickets with FastAPI and SQLite.
2. Run a LangGraph agent against scenarios such as timeouts and duplicate requests.
3. Check the resulting shop records and report failures, latency, and model costs.

Use a scripted model for repeatable local runs and a hosted model for later comparisons.

## Local setup

The project is in initial setup. There is no application to run yet.

From the repository root in Windows PowerShell, create the environment once and check its Python version.

```powershell
python3.14 -m venv .venv
.\.venv\Scripts\python.exe --version
```

In VS Code, use **Python: Select Interpreter** to select `.venv\Scripts\python.exe`.
