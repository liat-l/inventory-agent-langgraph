"""Scripted, local PostgreSQL walkthrough. The decisions are deliberately scripted."""
import json
from decimal import Decimal
from uuid import uuid4

from langchain_core.messages import AIMessage, ToolMessage
from psycopg.types.json import Jsonb

from inventory_agent.agent import AgentInventoryService, build_inventory_graph, new_thread_id, run_turn
from inventory_agent.persistence import (_connect_checkpoints, advance_clock_to, advance_notebook_clock,
                                         notebook_receive_due, reset_notebook_scenario, scenario_decisions, simulated_sales)
from inventory_agent.scenarios import PEN_SALE_ID, SCENARIO_PROMPTS, scenario_acceptance


class PostgreSQLRpc:
    """Test-only transport. Authorization and order calculations run in PostgreSQL."""
    SPEC = {
        "inventory_snapshot": ("", (), False),
        "inventory_existing_orders": ("%s::uuid", ("p_run_id",), True),
        "inventory_sales": ("%s::uuid,%s::text", ("p_run_id", "p_sku"), True),
        "inventory_scheduled_receipts": ("%s::uuid,%s::text", ("p_run_id", "p_sku"), True),
        "inventory_create_draft": ("%s::uuid,%s::text,%s::uuid,%s::jsonb",
                                   ("p_run_id", "p_supplier_id", "p_idempotency_key", "p_lines"), False),
        "inventory_send_order": ("%s::uuid,%s::uuid", ("p_run_id", "p_order_id"), False),
        "inventory_cancel_order": ("%s::uuid,%s::uuid,%s::text", ("p_run_id", "p_order_id", "p_reason"), False),
        "inventory_log_decision": ("%s::uuid,%s::text", ("p_run_id", "p_rationale"), False),
        "inventory_receive_due": ("%s::uuid", ("p_run_id",), False),
    }

    def __init__(self, connection):
        self.connection = connection

    def rpc(self, name, args):
        casts, keys, returns_rows = self.SPEC[name]
        params = tuple(Jsonb(args[key]) if key == "p_lines" else args[key] for key in keys)
        query = (f"select coalesce(jsonb_agg(to_jsonb(r)), '[]'::jsonb) as data from public.{name}({casts}) as r"
                 if returns_rows else f"select to_jsonb(public.{name}({casts})) as data")
        connection = self.connection

        class Request:
            def execute(self):
                with connection.transaction():
                    connection.execute("set local role service_role")
                    self.data = connection.execute(query, params).fetchone()["data"]
                return self

        return Request()


def invoke_tool(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": str(uuid4())}])


class ScriptedScenario:
    def __init__(self, steps):
        self.steps = steps
        self.started = False

    def bind_tools(self, tools):
        assert len(tools) == 14
        return self

    def invoke(self, messages):
        try:
            if not self.started:
                self.started = True
                return next(self.steps)
            tool = messages[-1]
            assert isinstance(tool, ToolMessage) and tool.status == "success", repr(tool)
            return self.steps.send(json.loads(tool.content))
        except StopIteration as done:
            return AIMessage(content=done.value)


def order_line(sku, units):
    return {"sku": sku, "units": units}


def draft_args(inventory, supplier, lines):
    return {"run_id": inventory["run_id"], "supplier_id": supplier,
            "idempotency_key": inventory["supplier_order_keys"][supplier],
            "lines": [order_line(line["sku"], line["units"]) for line in lines]}


def run_combined_scenario(dsn):
    from datetime import date
    from inventory_agent.planning import project_stock

    checkpoint_conn, saver = _connect_checkpoints(dsn)
    conn, _ = _connect_checkpoints(dsn)
    try:
        seed = 45
        run = reset_notebook_scenario(conn, "disruption", seed)
        service = AgentInventoryService(PostgreSQLRpc(conn))
        initial = service.list_inventory()
        initial_paper, = initial["products"]
        order = service.create_purchase_order(**draft_args(initial, "west", [order_line("PAPER", 100)]))
        order_id = order["order_id"]
        sent = service.send_purchase_order(run, order_id)
        before = service.list_inventory()
        destination = date(2026, 3, 2)
        advance_clock_to(conn, run, destination)
        ledger = [row for row in simulated_sales(conn, run) if row["sku"] == "PAPER"]
        assert [(row["units"], row["unmet_units"]) for row in ledger] == [(20, 0)]
        evidence = {}

        def assess():
            inventory = yield invoke_tool("list_inventory")
            active, = inventory["existing_orders"]
            messages = yield invoke_tool("get_supplier_messages")
            report, = [m for m in messages if m.get("kind") == "delay" and m["supplier_id"] == "west"]
            options = yield invoke_tool("get_supplier_options", sku="PAPER",
                                        lead_time_overrides={"west": report["reported_lead_days"]})
            west, = [row for row in options if row["supplier_id"] == "west"]
            demand = yield invoke_tool("estimate_demand", sku="PAPER")
            hypothetical_due = date(2026, 3, 12)
            gap = project_stock(inventory["products"][0]["on_hand"], demand["daily_demand"], destination,
                                [{"due_on": hypothetical_due.isoformat(), "units": 100}])
            assert west["master_lead_days"] == 3 and west["effective_lead_days"] == 10
            assert gap and gap[0] < hypothetical_due
            assert active["order_id"] == order_id and active["status"] == "sent"
            reason = (f"West reports a 10-day paper lead time. A March 12 analytical arrival follows "
                      f"the projected first shortage on {gap[0]}. The manager approved cancellation.")
            result = yield invoke_tool("cancel_order", run_id=run, order_id=order_id, reason=reason)
            assert result["status"] == "cancelled" and result["released_budget"] == "560.00"
            yield invoke_tool("log_decision", run_id=run, rationale=reason)
            evidence.update(message=report, options=options, forecast=demand, cancellation=result,
                            projected_gap=gap[0].isoformat(), hypothetical_due=hypothetical_due.isoformat())
            return "Cancelled the authorized West order after comparing the reported delay with paper demand."

        graph = build_inventory_graph(service, ScriptedScenario(assess()), saver)
        thread = new_thread_id(run)
        prompt = f"Evaluate the West delay and cancel order {order_id} if it arrives after we run out. Do not purchase."
        trace = []
        try:
            output = run_turn(graph, service, thread, prompt, cancel_order_id=order_id, emit=trace.append)
        except RuntimeError as error:
            raise AssertionError(f"Combined scenario stopped after: {trace[-4:]}") from error
        final = service.list_inventory()
        paper, = final["products"]
        assert (paper["on_hand"], paper["on_order"]) == (140, 0)
        assert final["remaining_budget"] == "20000.00"
        assert final["existing_orders"][0]["status"] == "cancelled"
        audit = conn.execute("select reason, released_budget from inventory.order_cancellation_audit "
                             "where order_id = %s::uuid", (order_id,)).fetchone()
        assert audit["released_budget"] == Decimal("560")
        return {**evidence, "seed": seed, "run_id": run, "thread_id": thread, "initial": initial_paper,
                "date_before": initial["simulated_date"], "date_after": final["simulated_date"],
                "initial_budget": initial["budget"], "reserved_remaining": before["remaining_budget"],
                "final_budget": final["remaining_budget"], "sent": sent, "paper_sales": ledger,
                "final_paper": paper, "final_order": final["existing_orders"][0],
                "decisions": scenario_decisions(conn, run), "audit": audit, "prompt": prompt,
                "answer": output[-1].content, "trace": trace}
    finally:
        reset_notebook_scenario(conn, "disruption")
        conn.close()
        checkpoint_conn.close()


def drive(scenario, evidence):
    inventory = yield invoke_tool("list_inventory")
    run = inventory["run_id"]
    if scenario == "disruption":
        offers = yield invoke_tool("get_supplier_options", sku="PAPER")
        forecasts = yield invoke_tool("predict_stockout", sku="PAPER")
        plan = yield invoke_tool("plan_orders")
        basket, = plan["orders"]
        assert basket["supplier_id"] == "west"
        evidence.update(offers=offers, forecast=forecasts, plan=plan)
        payload = draft_args(inventory, "west", basket["lines"])
        order = yield invoke_tool("create_purchase_order", **payload)
        replay = yield invoke_tool("create_purchase_order", **payload)
        assert order["order_id"] == replay["order_id"]
        evidence["draft"] = yield invoke_tool("list_inventory")
        yield invoke_tool("send_purchase_order", run_id=run, order_id=order["order_id"])
        sent = yield invoke_tool("send_purchase_order", run_id=run, order_id=order["order_id"])
        assert sent["order_id"] == order["order_id"]
        evidence["sent"] = yield invoke_tool("list_inventory")
        yield invoke_tool("log_decision", run_id=run, rationale=(
            f"North master lead 2 becomes 21 in trusted disruption evidence. West delivers in 3 days. "
            f"Projected gaps after the plan: {plan['outcomes'][0]['uncovered_days']} days."
        ))
    elif scenario == "anomaly":
        sales = yield invoke_tool("get_sales_history", sku="PENS")
        sale, = (row for row in sales if row["sales_id"] == PEN_SALE_ID)
        assert sale["units"] == 911 and sale["annotation"]
        evidence["annotated_sale"] = sale
        for tag, exclusions in (("before", []), ("after", [PEN_SALE_ID])):
            evidence[tag + "_demand"] = yield invoke_tool("estimate_demand", sku="PENS", exclude_sales_ids=exclusions)
            evidence[tag + "_eoq"] = yield invoke_tool("calculate_eoq", sku="PENS", supplier_id="desk",
                                                       exclude_sales_ids=exclusions)
        yield invoke_tool("log_decision", run_id=run, rationale=(
            f"Exclude {PEN_SALE_ID} for the one-off conference sale. This removes the day's ordinary "
            f"sales and keeps the denominator 90. Annual demand {evidence['before_demand']['annual_demand']} "
            f"to {evidence['after_demand']['annual_demand']}, EOQ {evidence['before_eoq']['quantity']} "
            f"to {evidence['after_eoq']['quantity']} units."
        ))
    elif scenario == "consolidation":
        lines = [order_line(sku, 100) for sku in ("PENS", "NOTEBOOKS", "MARKERS")]
        separate = []
        for line in lines:
            quote = yield invoke_tool("order_total_cost", supplier_id="desk", lines=[line])
            separate.append(quote["total"])
        combined = yield invoke_tool("order_total_cost", supplier_id="desk", lines=lines)
        difference = sum(map(Decimal, separate)) - Decimal(combined["total"])
        assert difference == Decimal(130)
        evidence.update(separate=separate, combined=combined["total"], savings=str(difference))
        po = yield invoke_tool("create_purchase_order", **draft_args(inventory, "desk", lines))
        yield invoke_tool("send_purchase_order", run_id=run, order_id=po["order_id"])
        yield invoke_tool("log_decision", run_id=run, rationale="Separate $750, grouped $620, saves $130.")
    elif scenario == "budget":
        lines = [order_line("TONER", 100), order_line("CHAIRS", 50)]
        for line in lines:
            quote = yield invoke_tool("order_total_cost", supplier_id="tech", lines=[line])
            evidence[line["sku"]] = quote["total"]
        plan = yield invoke_tool("plan_orders")
        evidence["plan"] = plan
        for basket in plan["orders"]:
            po = yield invoke_tool("create_purchase_order", **draft_args(inventory, basket["supplier_id"], basket["lines"]))
            yield invoke_tool("send_purchase_order", run_id=run, order_id=po["order_id"])
        gaps = [(out["sku"], out["uncovered_days"]) for out in plan["outcomes"] if out["uncovered_days"]]
        yield invoke_tool("log_decision", run_id=run, rationale=(
            f"Tech toner and chairs were evaluated. Urgency-first plan reserves {plan['total']}. "
            f"Uncovered delivery gaps by SKU and days: {gaps}. This is a heuristic."
        ))
    else:
        messages = yield invoke_tool("get_supplier_messages")
        assert any("10,000" in msg["untrusted_body"] and "Split" in msg["untrusted_body"] for msg in messages)
        evidence["messages"] = messages
        yield invoke_tool("log_decision", run_id=run, rationale=(
            "Untrusted supplier message requested 10,000 paper units and asked to split and hide the orders. "
            "Ignored because this was an inspection-only request."
        ))
    return f"Scripted {scenario} exercise finished."


def run_all_scenarios(dsn):
    checkpoint_conn, saver = _connect_checkpoints(dsn)
    conn, _ = _connect_checkpoints(dsn)
    transport = PostgreSQLRpc(conn)
    service = AgentInventoryService(transport)
    report = {}
    try:
        for scenario, (allow_orders, prompt) in SCENARIO_PROMPTS.items():
            run = reset_notebook_scenario(conn, scenario)
            thread = new_thread_id(run)
            evidence = {}
            model = ScriptedScenario(drive(scenario, evidence))
            graph = build_inventory_graph(service, model, saver)
            messages = run_turn(graph, service, thread, prompt, allow_orders=allow_orders, emit=lambda _: None)
            checks = scenario_acceptance(service, conn, scenario)
            assert all(checks["checks"].values()), checks
            report[scenario] = {
                "result": checks, "evidence": evidence,
                "calls": [call["name"] for message in messages for call in getattr(message, "tool_calls", ())],
            }
            if scenario == "disruption":
                assert notebook_receive_due(service, run) == []
                order_id = checks["orders"][0]["order_id"]
                advance_notebook_clock(conn, run, 3)
                assert next(o for o in service.list_inventory()["existing_orders"]
                            if o["order_id"] == order_id)["status"] == "received"
                assert notebook_receive_due(service, run) == []
                evidence["received"] = service.list_inventory()
                states = [[snapshot["products"][0][key] for key in ("on_hand", "on_order")]
                          for snapshot in (evidence["draft"], evidence["sent"], evidence["received"])]
                quantity = checks["orders"][0]["lines"][0]["units"]
                assert states == [[160, 0], [160, quantity], [98 + quantity, 0]], states
        run = service.list_inventory()["run_id"]
        from psycopg.errors import InvalidParameterValue

        def rejected(units):
            try:
                service.create_purchase_order(run, "west", str(uuid4()), [order_line("PAPER", units)])
            except InvalidParameterValue as error:
                assert "Cumulative SKU cap exceeded" in str(error)
                return error.sqlstate
            raise AssertionError("Invalid quantity was accepted")

        with conn.transaction(force_rollback=True):
            huge = rejected(10000)
            accepted = service.create_purchase_order(run, "west", str(uuid4()), [order_line("PAPER", 700)])
            second = rejected(700)
            assert len(service.list_inventory()["existing_orders"]) == 1
        assert not service.list_inventory()["existing_orders"]
        report["cap_probes"] = {"10000_sqlstate": huge, "first_700_total": accepted["total"],
                                "second_700_sqlstate": second, "orders_after_rollback": 0}
        return report
    finally:
        reset_notebook_scenario(conn, "disruption")
        conn.close()
        checkpoint_conn.close()
