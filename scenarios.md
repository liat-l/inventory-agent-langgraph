# Combined simulation scenario

This run exercised the actual LangGraph, typed tools, PostgreSQL functions and PostgreSQL checkpoint saver. The model responses were scripted. The configured OpenAI credential returned HTTP 401 during model discovery, so a live-model or Colab run is outstanding.

## Reproduce

Configure a fresh disposable PostgreSQL database as described in the README. Run
`python -m pytest -q -k combined_sales_delay_and_graph_cancellation`.
Optionally set `TEST_COMBINED_EVIDENCE` to a local ignored path to capture the trace JSON. The migration fixture is reset by the test harness after capture. For a live run, use notebook cells 11, 15–17 and 22 with seed **45**, entering the exact order UUID as the manager's authorization.

## Recorded execution

- Run `18169b34-35a5-4b5e-bc78-6afa9e777b5d` and thread `inventory:18169b34-35a5-4b5e-bc78-6afa9e777b5d:34c4b08b-43b7-4a83-8069-6a31c13b1be6`.
- On March 1, 2026, paper started at **160 reams** and the budget was **$20,000**. The operator sent West order `9fdcd47a-5d21-428f-b128-9b11275acfb9` for **100 reams / $560**, originally due March 4. This left **$19,440** available.
- The clock advanced to March 2. The March 1 ledger recorded **20 fulfilled reams** and **0 unmet reams**. Paper stock fell to **140 reams**.
- Generated West message **100**, dated March 1, reported: “We report a revised lead time of 10 days for PAPER, including open shipments.”

**Operator input**

> Evaluate the West delay and cancel order 9fdcd47a-5d21-428f-b128-9b11275acfb9 if it arrives after we run out. Do not purchase.

| Tool call | Observed result |
| --- | --- |
| `list_inventory` | West order sent, with 140 reams on hand and 100 inbound. |
| `get_supplier_messages` | Returned the seeded West delay report. |
| `get_supplier_options` | Override `{"west": 10}` showed West master 3 and reported 10 days. North master was 2 and scenario-effective lead time was 21 days. |
| `estimate_demand` | Its 90-day estimate fed a March 12 hypothetical-arrival projection. The first projected shortage was March 9. |
| `cancel_order` | Marked the authorized West order cancelled on March 2 and released **$560**. The reason recorded the 10-day report and projected shortage. |
| `log_decision` | Stored the cancellation rationale in the current run. The cancellation RPC also created a separate audit record. |

**Scripted agent response**

> Cancelled the authorized West order after comparing the reported delay with paper demand.

The final order status was **cancelled**. It retained the original March 4 due date for history. Final paper stock was **140 on hand, 0 inbound**, and remaining budget was **$20,000**. The run did not place a replacement order. The separate regression suite verified the same order cannot be delivered or refunded twice. Earlier combined-test failures and their fixes are recorded in [run_log.md](run_log.md).

The prior five assignment scenarios and their historical results are in [scenario_results.md](scenario_results.md).
