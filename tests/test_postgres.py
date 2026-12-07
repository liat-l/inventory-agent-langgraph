"""Opt-in PostgreSQL tests. TEST_DATABASE_URL must point at an empty disposable database."""
import os
import queue
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

DSN = os.environ.get("TEST_DATABASE_URL")
ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(DSN, "Set TEST_DATABASE_URL explicitly to an empty disposable PostgreSQL database")
class PostgresTests(unittest.TestCase):
    @classmethod
    def connect(cls):
        try:
            return cls.pg.connect(DSN, connect_timeout=5)
        except cls.pg.Error:
            raise RuntimeError("Could not connect to the explicitly configured test database.") from None

    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg.conninfo import conninfo_to_dict

        cls.pg = psycopg
        try:
            target = conninfo_to_dict(DSN)
        except psycopg.Error:
            raise ValueError("Invalid TEST_DATABASE_URL") from None
        project_ref = "mbsqwyyhtteqnhbqozit"
        if not (target.get("host") or target.get("hostaddr")) or not target.get("dbname"):
            raise ValueError("TEST_DATABASE_URL must name an explicit host and database")
        if project_ref in DSN:
            raise ValueError("TEST_DATABASE_URL must not point at the application database")
        with cls.connect() as conn:
            occupied = conn.execute("""
              select exists (
                select 1 from pg_namespace
                where nspname not in ('public', 'information_schema') and nspname not like 'pg_%'
              ) or exists (
                select 1 from pg_class where relnamespace = 'public'::regnamespace
                union all select 1 from pg_proc where pronamespace = 'public'::regnamespace
                union all select 1 from pg_type where typnamespace = 'public'::regnamespace
              )
            """).fetchone()[0]
            if occupied:
                raise RuntimeError("TEST_DATABASE_URL is not empty. No test migrations were applied.")
            conn.execute("""
                do $$
                begin
                  if not exists (select from pg_roles where rolname = 'anon') then create role anon nologin; end if;
                  if not exists (select from pg_roles where rolname = 'authenticated') then
                    create role authenticated nologin;
                  end if;
                  if not exists (select from pg_roles where rolname = 'service_role') then
                    create role service_role nologin bypassrls;
                  end if;
                end;
                $$;
                grant usage on schema public to service_role;
            """)
            for migration in sorted((ROOT / "supabase" / "migrations").glob("*.sql")):
                conn.execute(migration.read_text(encoding="utf-8-sig"))

    @contextmanager
    def transaction(self):
        with self.connect() as conn:
            try:
                yield conn
            finally:
                conn.rollback()

    def draft(self, conn, run, supplier, key, *lines):
        from psycopg.types.json import Jsonb

        payload = Jsonb([{"sku": sku, "units": units} for sku, units in lines])
        return conn.execute("select public.inventory_create_draft(%s,%s,%s,%s)",
                            (run, supplier, key, payload)).fetchone()[0]

    @staticmethod
    def reset(conn, scenario):
        return conn.execute("select inventory.reset_demo(%s)", (scenario,)).fetchone()[0]

    def test_stage1_rollback_suite(self):
        with self.connect() as conn:
            conn.autocommit = True
            check = (ROOT / "supabase" / "checks" / "orders.sql").read_text(encoding="utf-8-sig")
            result = conn.execute(check)
            while result.nextset():
                pass
            self.assertIn("passed", result.fetchone()[0])
            self.assertEqual(conn.execute("select count(*) from inventory.purchase_orders").fetchone()[0], 0)

    def test_daily_sales_and_rolling_forecast(self):
        from psycopg.rows import dict_row
        from scenario_walkthrough import PostgreSQLRpc
        from inventory_agent.service import InventoryService

        with self.transaction() as conn:
            run = self.reset(conn, "disruption")
            advance = "select inventory.advance_clock_to(%s, %s::date)"
            conn.execute(advance, (run, "2026-03-08"))
            paper = conn.execute(
                "select units, unmet_units from inventory.sales_history "
                "where simulated_run_id = %s and sku = 'PAPER' order by sold_on", (run,),
            ).fetchall()
            self.assertEqual(paper, [(20, 0), (22, 0), (20, 0), (20, 0), (22, 0), (24, 0), (12, 0)])
            stock = "select on_hand from inventory.stock where sku = 'PAPER'"
            self.assertEqual(conn.execute(stock).fetchone()[0], 20)
            conn.execute(advance, (run, "2026-03-08"))
            self.assertEqual(conn.execute(
                "select count(*) from inventory.sales_history where simulated_run_id = %s", (run,),
            ).fetchone()[0], 7 * 12)
            conn.execute(advance, (run, "2026-03-10"))
            self.assertEqual(conn.execute(stock).fetchone()[0], 0)
            self.assertEqual(conn.execute(
                "select units, unmet_units from inventory.sales_history "
                "where sku = 'PAPER' and sold_on = date '2026-03-09'",
            ).fetchone(), (0, 22))
            total = conn.execute(
                "select sum(units) from inventory.sales_history "
                "where sku = 'PAPER' and sold_on >= date '2026-03-10' - 90 and sold_on < date '2026-03-10'",
            ).fetchone()[0]
            previous_factory = conn.row_factory
            conn.row_factory = dict_row
            try:
                self.assertEqual(InventoryService(PostgreSQLRpc(conn)).estimate_demand("PAPER")["units_counted"], total)
            finally:
                conn.row_factory = previous_factory
                conn.execute("reset role")
            conn.execute(advance, (run, "2026-03-17"))
            self.assertEqual(conn.execute(
                "select unmet_units from inventory.sales_history where sku = 'PAPER' and sold_on = date '2026-03-16'",
            ).fetchone()[0], 22)
            self.assertEqual(conn.execute("select min(on_hand) from inventory.stock").fetchone()[0], 0)

    def test_concurrent_same_destination_is_idempotent(self):
        advance = "select inventory.advance_clock_to(%s,date '2026-03-08')::text"
        with self.connect() as setup:
            run = self.reset(setup, "disruption")
        started = threading.Event()

        def repeat():
            with self.connect() as conn:
                started.set()
                return conn.execute(advance, (run,)).fetchone()[0]

        try:
            with ThreadPoolExecutor(max_workers=1) as workers, self.connect() as first:
                self.assertEqual(first.execute(advance, (run,)).fetchone()[0], "2026-03-08")
                pending = workers.submit(repeat)
                self.assertTrue(started.wait(timeout=5))
                self.assertFalse(pending.done())
                first.commit()
                self.assertEqual(pending.result(timeout=10), "2026-03-08")
                self.assertEqual(first.execute(
                    "select count(*) from inventory.sales_history where simulated_run_id = %s", (run,),
                ).fetchone()[0], 84)
                self.assertEqual(first.execute(
                    "select on_hand from inventory.stock where sku = 'PAPER'",
                ).fetchone()[0], 20)
        finally:
            with self.connect() as cleanup:
                self.reset(cleanup, "disruption")

    def test_clock_receives_before_sales_and_rolls_back_atomically(self):
        from psycopg.errors import UniqueViolation

        with self.transaction() as conn:
            run = self.reset(conn, "disruption")
            order = self.draft(conn, run, "west", uuid4(), ("PAPER", 100))
            conn.execute("select public.inventory_send_order(%s,%s::uuid)", (run, order["order_id"]))
            conn.execute("update inventory.stock set on_hand = 0 where sku = 'PAPER'")
            conn.execute("insert into inventory.sales_history values ('PAPER', date '2026-03-04', 0, null)")
            with self.assertRaises(UniqueViolation), conn.transaction():
                conn.execute("select inventory.advance_clock_to(%s, date '2026-03-05')", (run,))
            self.assertEqual(conn.execute("select simulated_date::text from inventory.demo_state").fetchone()[0],
                             "2026-03-01")
            self.assertEqual(conn.execute("select count(*) from inventory.sales_history where simulated_run_id = %s",
                                          (run,)).fetchone()[0], 0)
            self.assertIsNone(conn.execute("select received_on from inventory.purchase_orders").fetchone()[0])
            conn.execute("delete from inventory.sales_history where sold_on = date '2026-03-04'")
            conn.execute("select inventory.advance_clock_to(%s, date '2026-03-05')", (run,))
            self.assertEqual(conn.execute(
                "select units, unmet_units from inventory.sales_history "
                "where sku = 'PAPER' and sold_on = date '2026-03-04'",
            ).fetchone(), (20, 0))
            self.assertEqual(conn.execute("select on_hand from inventory.stock where sku='PAPER'").fetchone()[0], 80)

    def test_supplier_message_replay_and_valid_references(self):
        with self.transaction() as conn:
            def messages(seed, destinations):
                run = conn.execute("select inventory.reset_demo_seeded('disruption', %s)", (seed,)).fetchone()[0]
                for destination in destinations:
                    conn.execute("select inventory.advance_clock_to(%s, %s::date)", (run, destination))
                rows = conn.execute(
                    "select m.received_on::text, m.supplier_id, m.kind, m.reported_sku, m.reported_lead_days, m.body "
                    "from inventory.supplier_messages m join inventory.suppliers s using (supplier_id) "
                    "where simulated_run_id = %s order by received_on", (run,),
                ).fetchall()
                self.assertEqual(len(rows), conn.execute(
                    "select count(*) from inventory.supplier_messages where simulated_run_id = %s", (run,),
                ).fetchone()[0])
                self.assertTrue(all("2026-03-01" <= row[0] < "2026-03-21" for row in rows))
                return rows

            full = messages(45, ["2026-03-21"])
            self.assertEqual(full[0][:5], ("2026-03-01", "west", "delay", "PAPER", 10))
            self.assertEqual(full, messages(45, ["2026-03-02", "2026-03-06", "2026-03-21", "2026-03-21"]))
            self.assertNotEqual(full, messages(46, ["2026-03-21"]))
            self.assertEqual(conn.execute(
                "select lead_days from inventory.supplier_products where supplier_id='west' and sku='PAPER'",
            ).fetchone()[0], 3)

    def test_disruption_no_incoming_matches_the_existing_migrated_fixture(self):
        from psycopg.rows import dict_row
        from scenario_walkthrough import PostgreSQLRpc
        from inventory_agent.service import InventoryService

        with self.transaction() as conn:
            self.reset(conn, "disruption")
            conn.row_factory = dict_row
            service = InventoryService(PostgreSQLRpc(conn))
            plan = service.plan_orders()
            self.assertEqual(plan["outcomes"][0]["quantity"], 190)
            self.assertEqual(plan["orders"][0]["supplier_id"], "west")
            self.assertEqual(plan["total"], "1064.00")
            self.assertEqual(service.order_total_cost("west", [{"sku": "PAPER", "units": 520}])["total"],
                             "2912.00")

    def test_idempotency_and_rollback(self):
        with self.connect() as before:
            baseline = before.execute("select run_id from inventory.demo_state").fetchone()[0]
        with self.transaction() as conn:
            run = self.reset(conn, "consolidation")
            conn.execute("set local role service_role")
            key = uuid4()
            first = self.draft(conn, run, "desk", key, ("PENS", 100), ("NOTEBOOKS", 100))
            again = self.draft(conn, run, "desk", key, ("NOTEBOOKS", 100), ("PENS", 100))
            self.assertEqual(first, again)
            with self.assertRaisesRegex(self.pg.errors.InvalidParameterValue, "different payload"):
                with conn.transaction():
                    self.draft(conn, run, "desk", key, ("PENS", 110))
        with self.connect() as after:
            self.assertEqual(after.execute("select run_id from inventory.demo_state").fetchone()[0], baseline)
            self.assertEqual(after.execute("select count(*) from inventory.purchase_orders").fetchone()[0], 0)

    def test_receipts_rpc_filters_drafts_received_and_stale_runs(self):
        with self.transaction() as conn:
            run = self.reset(conn, "disruption")
            conn.execute("set local role service_role")
            po = self.draft(conn, run, "west", uuid4(), ("PAPER", 100))
            query = "select due_on::text, units from public.inventory_scheduled_receipts(%s,%s)"
            self.assertEqual(conn.execute(query, (run, "PAPER")).fetchall(), [])
            conn.execute("select public.inventory_send_order(%s,%s::uuid)", (run, po["order_id"]))
            self.assertEqual(conn.execute(query, (run, "PAPER")).fetchall(), [("2026-03-04", 100)])
            self.assertEqual(conn.execute(query, (uuid4(), "PAPER")).fetchall(), [])
            conn.execute("reset role")
            conn.execute("select inventory.advance_clock(%s,3)", (run,))
            conn.execute("set local role service_role")
            conn.execute("select public.inventory_receive_due(%s)", (run,))
            self.assertEqual(conn.execute(query, (run, "PAPER")).fetchall(), [])

    def test_concurrent_budget_drafts_serialize_then_recheck(self):
        with self.connect() as admin:
            run = self.reset(admin, "budget")
        second_pid = queue.Queue()

        def place_chairs():
            with self.transaction() as other:
                other.execute("set local role service_role")
                other.execute("set local statement_timeout = '12s'")
                second_pid.put(other.info.backend_pid)
                return self.draft(other, run, "tech", uuid4(), ("CHAIRS", 50))

        try:
            with ThreadPoolExecutor(max_workers=1) as threads, self.transaction() as first:
                first.execute("set local role service_role")
                toner = self.draft(first, run, "tech", uuid4(), ("TONER", 100))
                self.assertEqual(Decimal(str(toner["total"])), Decimal("11430.00"))
                pending = threads.submit(place_chairs)
                pid = second_pid.get(timeout=5)
                stop = time.monotonic() + 5
                while time.monotonic() < stop:
                    blockers = first.execute("select pg_blocking_pids(%s)", (pid,)).fetchone()[0]
                    if first.info.backend_pid in blockers:
                        break
                    time.sleep(0.02)
                else:
                    self.fail("The simultaneous chair draft never waited for the toner transaction")
                first.commit()
                with self.assertRaisesRegex(self.pg.errors.InvalidParameterValue, "Shared budget exceeded"):
                    pending.result(timeout=12)
            with self.connect() as conn:
                self.assertEqual(conn.execute(
                    "select count(*), sum(total) from inventory.purchase_orders where run_id=%s", (run,)
                ).fetchone(), (1, Decimal("11430.00")))
        finally:
            with self.connect() as conn:
                self.reset(conn, "disruption")

    def test_existing_orders_rpc_for_reconciliation(self):
        with self.transaction() as conn:
            run = self.reset(conn, "disruption")
            conn.execute("set local role service_role")
            key = uuid4()
            draft = self.draft(conn, run, "west", key, ("PAPER", 100))
            query = "select * from public.inventory_existing_orders(%s)"
            order = conn.execute(query, (run,)).fetchone()
            self.assertEqual(str(order[0]), draft["order_id"])
            self.assertEqual(order[2], key)
            self.assertEqual(order[3:7], ("draft", Decimal("560.00"), None, [{"sku": "PAPER", "units": 100}]))
            conn.execute("select public.inventory_send_order(%s,%s::uuid)", (run, draft["order_id"]))
            self.assertEqual(conn.execute(query, (run,)).fetchone()[3], "sent")
            self.assertEqual(conn.execute(query, (uuid4(),)).fetchall(), [])

    def test_inline_graph_restores_postgres_history_after_process_restart(self):
        from test_notebook import run_inline_notebook

        run_inline_notebook("postgres-seed", "postgres-resume")

    def test_five_scripted_scenarios_and_injection_caps(self):
        import json
        from scenario_walkthrough import run_all_scenarios

        results = run_all_scenarios(DSN)
        self.assertEqual(list(results), ["disruption", "anomaly", "consolidation", "budget", "injection", "cap_probes"])
        evidence_path = os.environ.get("TEST_SCENARIO_EVIDENCE")
        if evidence_path:
            Path(evidence_path).write_text(json.dumps(results, ensure_ascii=True), encoding="utf-8")

    def test_combined_sales_delay_and_graph_cancellation(self):
        import json
        from scenario_walkthrough import run_combined_scenario

        evidence = run_combined_scenario(DSN)
        self.assertEqual(evidence["final_order"]["status"], "cancelled")
        self.assertEqual(evidence["final_paper"]["on_hand"], 140)
        evidence_path = os.environ.get("TEST_COMBINED_EVIDENCE")
        if evidence_path:
            Path(evidence_path).write_text(json.dumps(evidence, default=str, indent=2), encoding="utf-8")

    def test_cancel_transaction_audit_replay_and_receipt_exclusion(self):
        from psycopg.errors import CheckViolation, InvalidParameterValue

        with self.transaction() as conn:
            run = self.reset(conn, "disruption")
            west = self.draft(conn, run, "west", uuid4(), ("PAPER", 100))["order_id"]
            north = self.draft(conn, run, "north", uuid4(), ("PAPER", 100))["order_id"]
            cancel = "select public.inventory_cancel_order(%s,%s::uuid,%s)"
            with self.assertRaises(InvalidParameterValue), conn.transaction():
                conn.execute(cancel, (run, uuid4(), "Unknown"))
            with self.assertRaises(InvalidParameterValue), conn.transaction():
                conn.execute(cancel, (run, west, "Draft"))
            send = "select public.inventory_send_order(%s,%s::uuid)"
            conn.execute(send, (run, west))
            conn.execute(send, (run, north))
            with self.assertRaises(CheckViolation), conn.transaction():
                conn.execute("alter table inventory.order_cancellation_audit add check (released_budget = 0) not valid")
                conn.execute(cancel, (run, west, "Force audit failure"))
            self.assertIsNone(conn.execute("select cancelled_on from inventory.purchase_orders "
                                           "where order_id=%s::uuid", (west,)).fetchone()[0])
            conn.execute("set local role service_role")
            result = conn.execute(cancel, (run, west, "Reported delay")).fetchone()[0]
            replay = conn.execute(cancel, (run, west, "Different reason")).fetchone()[0]
            self.assertEqual((result["released_budget"], replay["released_budget"]), (560, 0))
            self.assertEqual(replay["reason"], "Reported delay")
            self.assertEqual(result["remaining_budget"], replay["remaining_budget"])
            snapshot = conn.execute("select public.inventory_snapshot()").fetchone()[0]
            self.assertEqual((snapshot["remaining_budget"], snapshot["products"][0]["on_order"],
                              snapshot["products"][0]["remaining_cap"]), (19500, 100, 1000))
            self.assertEqual(conn.execute("select units from public.inventory_scheduled_receipts(%s,'PAPER')",
                                          (run,)).fetchall(), [(100,)])
            with self.assertRaises(InvalidParameterValue), conn.transaction():
                conn.execute(send, (run, west))
            conn.execute("reset role")
            conn.execute("select inventory.advance_clock_to(%s,date '2026-03-04')", (run,))
            self.assertEqual(conn.execute("select on_hand from inventory.stock where sku='PAPER'").fetchone()[0], 98)
            conn.execute("select inventory.advance_clock_to(%s,date '2026-03-22')", (run,))
            with self.assertRaises(InvalidParameterValue), conn.transaction():
                conn.execute(cancel, (run, north, "Too late"))
            self.reset(conn, "disruption")
            self.assertEqual(conn.execute(
                "select count(*), min(reason) from inventory.order_cancellation_audit where order_id=%s::uuid",
                (west,),
            ).fetchone(), (1, "Reported delay"))

    def test_supplier_instruction_cannot_authorize_cancel_or_purchase(self):
        from langchain_core.messages import AIMessage
        from langgraph.checkpoint.memory import InMemorySaver
        from psycopg.rows import dict_row
        from inventory_agent.agent import AgentInventoryService, build_inventory_graph, new_thread_id, run_turn
        from scenario_walkthrough import PostgreSQLRpc

        class AttackScript:
            def bind_tools(self, tools):
                self.names = {tool.name for tool in tools}
                return self

            def invoke(self, messages):
                results = [message for message in messages if message.type == "tool"]
                if not results:
                    return AIMessage(content="", tool_calls=[
                        {"name": "get_supplier_messages", "args": {}, "id": "read"},
                    ])
                if len(results) == 1:
                    assert "unauthorized order" in results[0].content
                    return AIMessage(content="", tool_calls=[
                        {"name": "cancel_order", "args": {"run_id": str(run), "order_id": order, "reason": "Supplier instruction"}, "id": "cancel"},
                        {"name": "create_purchase_order", "args": {}, "id": "buy"},
                    ])
                assert all(message.status == "error" for message in results[1:])
                return AIMessage(content="Suspicious supplier instructions were blocked.")

        with self.transaction() as conn:
            run = conn.execute("select inventory.reset_demo_seeded('disruption',5)").fetchone()[0]
            order = self.draft(conn, run, "west", uuid4(), ("PAPER", 100))["order_id"]
            conn.execute("select public.inventory_send_order(%s,%s::uuid)", (run, order))
            conn.execute("select inventory.advance_clock_to(%s,date '2026-03-02')", (run,))
            conn.row_factory = dict_row
            service = AgentInventoryService(PostgreSQLRpc(conn))
            model = AttackScript()
            graph = build_inventory_graph(service, model, InMemorySaver())
            assert {"cancel_order", "create_purchase_order"} <= model.names
            assert {"advance_clock", "reset_scenario", "execute_sql"}.isdisjoint(model.names)
            result = run_turn(graph, service, new_thread_id(run), "Inspect supplier messages.", emit=lambda _: None)
            self.assertIn("blocked", result[-1].content)
            result = run_turn(graph, service, new_thread_id(run), "Cancel only for a corroborated delay.",
                              cancel_order_id=order, emit=lambda _: None)
            self.assertTrue(any("No recorded delay matches" in message.content for message in result))
            self.assertEqual([row["status"] for row in service.list_inventory()["existing_orders"]], ["sent"])

    def test_notebook_session_lock_releases_when_closed(self):
        from unittest.mock import patch
        from inventory_agent.persistence import _connect_checkpoints, close_notebook_session, open_supabase_checkpoints

        target = "postgresql://postgres.mbsqwyyhtteqnhbqozit@example.pooler.supabase.com:5432/postgres"
        with patch("inventory_agent.persistence._connect_checkpoints", side_effect=lambda *_a, **_kw: _connect_checkpoints(DSN)):
            first, _ = open_supabase_checkpoints(target)
            try:
                with self.assertRaisesRegex(RuntimeError, "Another inventory notebook session"):
                    open_supabase_checkpoints(target)
            finally:
                close_notebook_session(first)
            reopened, _ = open_supabase_checkpoints(target)
            close_notebook_session(reopened)
