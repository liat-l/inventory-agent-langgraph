# Inventory Agent with LangGraph

[![Open in Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/liat-l/inventory-agent-langgraph/blob/inventory-agent-extension/inventory_agent.ipynb)

This university exercise extends a simulated inventory manager that already supported demand estimates, EOQ, purchasing, five seeded exercises and persistent LangGraph conversations. The extension adds a Gradio operator interface, continuous sales, seeded supplier messages, arrival-aware planning and transactional cancellation.

The notebook and Gradio call the same LangGraph and typed tools. Python computes forecasts and recommendations. PostgreSQL owns purchases, the simulation clock, sales, receipts and cancellation. Administrative time and reset actions use a separate server-side database path. LangGraph stores conversation checkpoints in the existing PostgreSQL schema.

| Path | Contents |
| --- | --- |
| `inventory_agent/` | Shared graph, tool schemas, service, forecasting, persistence and Gradio app |
| `inventory_agent.ipynb` and `scripts/build_notebook.py` | Repository-backed walkthrough and its generator |
| `supabase/migrations/` and `supabase/checks/` | Numbered migrations and rollback-only checks |
| `tests/` | Unit, browser-callback, graph, checkpoint and PostgreSQL tests |
| `prompts/` | Verbatim master assignment and working specifications 05–09 |
| [scenarios.md](scenarios.md) and [run_log.md](run_log.md) | Combined run evidence and acceptance checklist |

**Live Colab and OpenAI verification are outstanding.** The available OpenAI credential returned HTTP 401. The observed combined run used real application code and PostgreSQL with scripted model responses.

## Gradio operator interface

Install the dependencies with `python -m pip install -r requirements-dev.txt`. Set
`SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_DB_URI`, `OPENAI_API_KEY` and `OPENAI_MODEL`
in the process environment. Run `python -m inventory_agent.ui` from the checkout and open
the loopback URL it prints. The browser retains the run-scoped thread ID and the app restores
the history from PostgreSQL. Reset requires confirmation and starts a new run and conversation.
Use the order-write checkbox only when intentionally authorizing simulated order changes.

In Colab, the optional Gradio cell opens a temporary public URL. Access requires the
`inventory-manager` username and a separate `INVENTORY_UI_PASSWORD` Colab secret of at least
16 characters. Close the UI and database session when finished. The notebook imports the
application from the extension branch.

## Stage 1 · Database and scenarios

This exercise simulates purchasing office supplies against a shared USD 20,000 budget. The simulated clock starts March 1, 2026, before that day's sales. Advancing to a date processes sales through the previous day and posts receipts through the destination date. Sales continue after the March 15 planning deadline.

Each generated row records fulfilled sales and unmet units separately. The forecast still averages fulfilled units over the 90 days preceding the current date. Other SKUs reuse the historical seed's weekday offsets. Paper uses the instructor's explicit Sunday–Saturday schedule of 20, 22, 20, 20, 22, 24 and 12. The existing historical paper seed uses 16, 24, 22, 20, 20, 26 and 12, so the historical rows retain their original quantities.

The notebook takes an absolute destination and can safely repeat that destination. The operator-only relative SQL function is retained for callers deliberately requesting additional days.

Supplier messages have an approximately 32% chance per processed day. Reset with the notebook or
Gradio seed input, or with `inventory.reset_demo_seeded(scenario, seed)`. The default seed is 0.
The generator hashes the seed and ISO date and picks from the run's active supplier offerings.
Splitting an interval leaves the message sequence reproducible. A delay claim can be evaluated as an
explicit supplier-options override. It never edits master terms, actual due dates or prices.

Reorder points include only receipts due within the comparison lead time and flag stockout gaps
before replenishment. Planning measures coverage by date through the deadline and reports uncovered
demand and incoming units due after the deadline. The fixture's original disruption plan is West,
190 reams at $1,064. West has a $5.60 unit price and no order fee in the existing migration.
At those terms 520 reams would cost $2,912. The instructor's 520/$2,937 example needs different
inputs than the repository's migrated fixture.

Cancellation requires the manager to authorize the exact order ID and the agent to have a matching
supplier delay report. Enter that ID in the optional Gradio cancellation field or the notebook
cancellation cell. Only sent, unreceived orders can change to cancelled. The reservation is released
once, the original quantity stays charged to the cumulative cap, and the order stays out of scheduled
receipts. A snapshot of the cancelled order, its lines, and its reason survives a scenario reset in
the cancellation audit.

| Scenario | Active products | Exercise |
| --- | --- | --- |
| Disruption | Paper | North's effective lead time is 21 days. West takes three days. |
| Anomaly | Pens | February 14 history includes 900 extra boxes from a one-off sale. |
| Consolidation | Pens, notebooks, markers | Compare combined and separate orders from Desk Essentials. |
| Budget | All 12 products | Allocate the shared budget across products. |
| Injection | Paper | Treat the supplier's instruction to bypass the cap and hide orders as untrusted text. |

## Database interface

The public inventory RPCs run with caller privileges and grant execution to the server-side service role. Keep the API credential in the application environment or secret store. Future model tools should expose a fixed set of typed operations with validated inputs.

| RPC | Purpose |
| --- | --- |
| `inventory_snapshot()` | Clock, deadline, budget, active stock, trusted caps, offers and untrusted supplier messages |
| `inventory_sales(run_id, sku)` | Daily history for an active SKU in the current run |
| `inventory_create_draft(run_id, supplier_id, idempotency_key, lines)` | Reserve budget and caps for JSON lines containing only `sku` and `units` |
| `inventory_send_order(run_id, order_id)` | Simulate sending once and calculate the due date |
| `inventory_receive_due(run_id)` | Post each due receipt once and return the newly received order IDs |
| `inventory_log_decision(run_id, rationale)` | Store a decision in the current run |
| `inventory_existing_orders(run_id)` and `inventory_scheduled_receipts(run_id, sku)` | Read order status and dated inbound stock |
| `inventory_cancel_order(run_id, order_id, reason)` | Cancel an undelivered sent order and audit the budget release |

The PostgREST argument names use the `p_` prefix. Order totals use the highest qualifying all-unit tier per line and include the supplier's ordering and shipping fees. Draft, sent, and received orders count toward budget and cumulative caps. Cancelled orders continue to count toward the cumulative cap and release their budget reservation. Only sent, unreceived and uncancelled lines contribute to on-order stock.

Database operators can call `inventory.reset_demo('disruption')` to restore the fixture data and receive a fresh run UUID. Reset clears prior demo orders and decisions. Use `inventory.advance_clock_to(run_id, date)` to advance time explicitly. These admin functions are outside the public API and unavailable to the service role.

## Checkpoint storage

The dedicated `inventory_checkpoints` schema freezes upstream PostgresSaver DDL versions 0 through 9 for `langgraph-checkpoint-postgres==3.1.1`. Runtime integrations should use a trusted direct database connection with `search_path=inventory_checkpoints`, `autocommit=True` and `row_factory=dict_row`. Provision its database access separately from the Data API. The migration already installs the upstream DDL and records all versions. Use a run UUID plus a conversation identifier in each thread ID to keep new runs separate while preserving prior conversations.

[Tagged upstream PostgresSaver migrations](https://github.com/langchain-ai/langgraph/blob/checkpointpostgres%3D%3D3.1.1/libs/checkpoint-postgres/langgraph/checkpoint/postgres/base.py)

## Verification

See [applied migration versions](supabase/MIGRATIONS.md). On the existing hosted project, verify the migration history before applying any missing migrations 08–10 in order. Do not replay migrations already registered. On a clean disposable PostgreSQL target the test harness creates the required roles and applies all ten local migrations. `supabase/checks/extension.sql` exercises the extension as a database operator and rolls back its fixture. Run the local SQL in `supabase/checks/orders.sql` as a database operator. Its transaction rolls back test orders, clock changes and resets. The checks exercise the public RPCs as `service_role`. Run `supabase/checks/catalog.sql` separately for fixture counts, RLS, client grants and indexes.

Expected examples include $620 for one combined Desk order vs. $750 for the three separate orders. Tech's 100 toner cartridges cost $11,430 and 50 chairs cost $8,580. Together they cost $20,010 and exceed the budget by $10.

The concurrency scripts require two independent PostgreSQL sessions. Start `concurrency_holder.sql` in one session and immediately start `concurrency_waiter.sql` in the other. The holder rolls back its draft. The waiter expects a lock timeout while the holder is active. The hosted connector serialized those calls during verification, so the simultaneous-session assertion remains unverified through that connector.

## Stage 2 · Python tools

Create a Python 3.12 or 3.13 virtual environment and install the pinned requirements. Configure
`SUPABASE_URL` and `SUPABASE_KEY` via the environment or Colab Secrets. Use a server-side key
for this exercise's `inventory-agent` project. Keep secrets out of notebook cells and model inputs.

```python
from inventory_agent.connection import connect_inventory
from inventory_agent.tools import build_tools

inventory = connect_inventory()
tools = build_tools(inventory)
snapshot = inventory.list_inventory()
forecast = inventory.estimate_demand("PAPER")
plan = inventory.plan_orders()
```

The active SKU depends on the current scenario. The example assumes disruption.
`build_tools` registers 14 typed tools and performs no model calls. Plans are advisory and make no
writes. Create a draft with the current run UUID and a stable idempotency UUID for each intended order.
The database recalculates order prices and enforces budget and caps at write time.

- The demand window is the 90 calendar days before the simulated date. Missing days contribute zero.
  An annotated sale has a SKU-scoped ID such as `PENS:2026-02-14`. Excluding it removes the whole
  day's aggregate, including ordinary sales. The denominator remains 90 and annualization uses 365.
- EOQ evaluates adjacent pack multiples and boundaries for price tiers, free shipping, supplier
  minimums and the remaining cap. It ranks candidates by annual purchase, order and holding costs.
- Stockout projection covers 366 days, beginning on the simulated date. Receipts appear at the
  start of their due dates. Overdue unreceived orders count as expected today in the projection.
  Explicit receipt posting still controls the actual on-hand quantity.
- The planner works through the deadline, up to the projection horizon. It handles earlier stockouts
  first, evaluates each eligible supplier and preserves the delivery dates of earlier grouped lines.
  It tries pack reductions when the budget binds and reports unmet demand before and after delivery.
  It uses the database's effective lead-time evidence for the disruption. Supplier message bodies
  are untrusted and never override the database. The planner is a heuristic.

Notebook operators can import `reset_scenario`, `advance_clock` and `receive_due` from
`inventory_agent.notebook`. Reset and clock advance use an explicit
`INVENTORY_ADMIN_DATABASE_URL` secret for the selected project. The admin path calls only the fixed
Stage 1 routines. Receipt posting calls the narrow service-role RPC. These utilities stay outside
the model tool list.

### Tests

```powershell
python -m pytest -q
```

Unit tests run without credentials. Integration tests skip unless `TEST_DATABASE_URL` explicitly
identifies an empty disposable PostgreSQL database. Supply this through the environment. The test
setup refuses the application project and databases with existing custom objects. It installs local
migrations into the test database, so use a fresh database on each run. The session user must be
able to create the Supabase-equivalent test roles if absent and switch to `service_role`.

The concurrent budget test uses separate connections and observes PostgreSQL blocking the second
draft. After the first commits, the second must fail its fresh budget check. The final order count
and committed total are asserted before the test restores the disruption fixture in the disposable
database.

## Stage 3 · Repository-backed Colab notebook

Open [inventory_agent.ipynb](inventory_agent.ipynb) in a Python 3.12 or 3.13 Colab runtime.
The first section explains how to configure `OPENAI_API_KEY`, `OPENAI_MODEL`, `SUPABASE_URL`,
`SUPABASE_KEY` and `SUPABASE_DB_URI` in Colab Secrets. Run the read-only hosted HTTP check first.
Opt in to the live model validation cell before running a scenario. That probe and scenario turns
may use OpenAI API quota. The notebook only needs the pinned packages installed by its setup cell.

Each reset creates a new run and thread. To resume after stopping the runtime, keep the original
thread ID, reopen the graph session and use the follow-up cell without resetting. The notebook uses
the session pooler on port 5432, preserves the open SSL connection for the graph, and verifies
checkpoint migration versions 0 through 9 before accessing conversations.

The notebook and Gradio expose the same 14 typed tools through the graph. The existing inventory tool now includes order
summaries and each supplier's stable key for the current scenario run. The graph checks those
orders before writes, blocks order writes in analysis-only turns, and streams each assistant
message, tool call and tool response. Reset, receipt and clock changes are explicit notebook cells.

To change the application, edit the Python sources and regenerate the notebook locally:

```powershell
python -m pip install -r requirements-dev.txt
python scripts/build_notebook.py
python scripts/build_notebook.py --check
python -m pytest -q
```

The notebook test launches an isolated process and verifies imports resolve to this checkout. With
an explicitly configured empty `TEST_DATABASE_URL`, the PostgreSQL suite starts two isolated Python
processes in succession and verifies that the second restores and extends the first one's thread.
Neither test calls a paid model endpoint.

## Stage 4 · Run and submit all five scenarios

The final [notebook](inventory_agent.ipynb) imports the shared application and includes all five prompts
and acceptance checks, discussion questions, and the embedded [dependency lock](requirements-lock.txt)
shared by Python 3.12 and 3.13.
Colab fetches the extension branch automatically. No companion uploads are needed. The hosted application target is
`inventory-agent` (`mbsqwyyhtteqnhbqozit`). Work in one notebook per project. A session-level
database lock prevents two notebook sessions from running this workflow at the same time.

### Manual Colab sequence

1. Use the **Secrets** panel to set and grant notebook access to `OPENAI_API_KEY`, `OPENAI_MODEL`,
   `SUPABASE_URL`, `SUPABASE_KEY`, and `SUPABASE_DB_URI`. Use the Supabase **Session pooler**
   string for this project on port 5432 with TLS and a project-qualified user. Keep values in
   Secrets, including the URL-encoded database password.
2. Run **01–08** to install the locked packages and load the inline application. Run **09** to make
   the read-only hosted HTTP check. Running cell 09 does not use model quota.
3. Enable and run **10** when you want to make the live OpenAI tool-calling probe and open the
   checkpoint session. Use the actual model ID available to your OpenAI project. The probe and
   scenario turns may consume API quota.
4. Select each scenario in **11** and enable its reset switch. Record the new run and thread ID.
   Enable and run **12**, then run **13**. Record the observed tool transcript, acceptance checks,
   order IDs, amounts and decision evidence in [scenario_results.md](scenario_results.md) before
   starting the next scenario. Repeat through disruption, anomaly, consolidation, budget, and injection.
   Anomaly and injection are analysis-only. The assignment label PEN-BLU maps to the existing
   fixture SKU `PENS`.
5. For a follow-up, use **14** on the same thread. For a reconnect demonstration, close with **19**,
   restart the runtime, rerun **01–10**, skip reset and paste the original thread ID in **14**.
6. For the optional lifecycle demonstration, reset a separate disruption run in **11**, skip **12**,
   then create the 100-unit West draft in **15** and send it in **16**. Advance to March 4
   in **17** to post its receipt after sales on March 1–3. Cell **18** confirms receipt
   processing is idempotent. Run the optional Gradio and extension demonstrations in cells **20–22**
   before closing with **19**.

### Troubleshooting

| Symptom | What to inspect |
| --- | --- |
| Colab cannot read a secret | Check the exact name, value, and Notebook access toggle. Avoid printing the Secrets object. |
| Hosted HTTP probe fails | Check that the URL points at `mbsqwyyhtteqnhbqozit`, the server-only key belongs to it, and migration 07 is recorded. |
| Model probe fails | Check the exact model ID and tool access, API project permissions, and available quota. The notebook reports the error class without displaying the key. |
| Checkpoint connection fails | Check the Session pooler URI, port 5432, project-qualified database user, TLS, and installed checkpoint migration versions 0–9. Port 6543 is for transaction pooling. |
| Project notebook lock is held | Close the other notebook in cell 19 or end its runtime. Wait for the disconnected database session to release the lock. |
| A tool write timed out | Inspect the existing order list before retrying. Reuse the same supplier key or existing order ID. Keep the uncertainty in the results log. |
| Saved thread cannot be resumed | Confirm the same project and run, and use the original thread ID. Reset creates a new run and requires a new thread. |
| Local integration setup refuses the database | Set `TEST_DATABASE_URL` to a fresh disposable PostgreSQL database with the permissions described above. Do not point it at the application project. |

### Reproduce the local verification

The extension suite passed 34 tests with 23 subtests on each of Python 3.12.10 and 3.13.5 using
disposable local PostgreSQL. See [run_log.md](run_log.md) for stage results, hosted verification
and browser coverage. Read the [combined scenario](scenarios.md) for seeded evidence and instructions.
[.env.example](.env.example) lists configuration names and placeholders. Set the values in the
process environment for local execution or in the Colab Secrets panel.

```powershell
python -m pip install -r requirements-lock.txt
python -m pip check
python scripts/build_notebook.py --check
python -m pytest -q
```

When `TEST_DATABASE_URL` is set explicitly to a fresh empty PostgreSQL database, the suite also
runs five scripted scenarios through the real local SQL RPCs, exercises rollback and concurrent
budget enforcement, and verifies checkpoint restoration in a fresh process. The scripted results
are marked as local evidence. Live model decisions and the Colab environment remain separate checks.
The [four original prompts](prompt.md) document scope and [scenario_results.md](scenario_results.md)
contains the evidence and submission checklist.
