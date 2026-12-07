"""Live session-pooler validation, checkpoint verification and notebook operations."""
from datetime import timedelta
from importlib.metadata import version

from langgraph.checkpoint.postgres import PostgresSaver
import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from .connection import PROJECT_REF, make_supabase_client, secret
from .agent import AgentInventoryService
from .service import _uuid

CHECKPOINT_PACKAGE = "3.1.1"
CHECKPOINT_VERSIONS = tuple(range(10))
NOTEBOOK_SESSION_LOCK = 3826112904
SCENARIO_NAMES = ("disruption", "anomaly", "consolidation", "budget", "injection")


def colab_secret(name):
    try:
        from google.colab import userdata

        value = userdata.get(name)
    except Exception:
        raise RuntimeError(f"Enable notebook access to {name} in the Colab Secrets panel.") from None
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f"Set {name} in Colab Secrets.")
    return value


def verify_supabase_http(service):
    """Read authorized RPCs via the deployed HTTP endpoint without displaying credentials."""
    try:
        result = service.list_inventory()
        if not isinstance(result["run_id"], str) or not result["products"]:
            raise ValueError("Invalid inventory response")
        _uuid(result["run_id"])
    except Exception:
        raise RuntimeError(
            "Hosted Supabase RPC verification failed. Check the project URL, server-only key and installed migrations."
        ) from None
    return {"scenario": result["scenario"], "active_skus": len(result["products"]),
            "existing_order_count": len(result["existing_orders"])}


def agent_service_from_colab():
    return AgentInventoryService(make_supabase_client(secret("SUPABASE_URL"), secret("SUPABASE_KEY")))


def _connect_checkpoints(dsn, *, sslmode=None):
    """Connect to a pre-migrated database. Local tests use this against a disposable PostgreSQL instance."""
    if version("langgraph-checkpoint-postgres") != CHECKPOINT_PACKAGE:
        raise RuntimeError("The installed checkpoint package does not match the frozen checkpoint migration.")
    conn = None
    try:
        settings = {"sslmode": sslmode} if sslmode else {}
        conn = psycopg.connect(dsn, connect_timeout=10, autocommit=True, row_factory=dict_row,
                               prepare_threshold=None, **settings)
        conn.execute("set search_path to inventory_checkpoints")
        conn.execute("set statement_timeout to '25s'")
        conn.execute("set lock_timeout to '8s'")
        versions = tuple(row["v"] for row in conn.execute(
            "select v from inventory_checkpoints.checkpoint_migrations order by v"
        ))
        if versions != CHECKPOINT_VERSIONS:
            raise RuntimeError("Checkpoint migration versions differ from the expected 0–9. Verify the deployed migration.")
        if conn.execute("select current_schema() as active_schema").fetchone()["active_schema"] != "inventory_checkpoints":
            raise RuntimeError("The checkpoint session does not have the expected search path.")
        return conn, PostgresSaver(conn)
    except psycopg.Error:
        if conn is not None:
            conn.close()
        raise RuntimeError(
            "Checkpoint connection or migration verification failed. Check network access, the SSL session-pooler URI "
            "and the pre-applied checkpoint schema."
        ) from None
    except Exception:
        if conn is not None:
            conn.close()
        raise


def open_supabase_checkpoints(dsn):
    try:
        config = conninfo_to_dict(dsn)
    except psycopg.Error:
        raise RuntimeError("SUPABASE_DB_URI is not a valid PostgreSQL connection URI.") from None
    host, user = config.get("host", ""), config.get("user", "")
    if (not dsn.startswith(("postgresql://", "postgres://"))
            or not host.endswith(".pooler.supabase.com") or "," in host or config.get("hostaddr")
            or not user.endswith(f".{PROJECT_REF}") or config.get("port") != "5432"
            or config.get("dbname") != "postgres"):
        raise RuntimeError("SUPABASE_DB_URI must target this project's session pooler on port 5432.")
    mode = config.get("sslmode", "require")
    if mode not in {"require", "verify-ca", "verify-full"}:
        raise RuntimeError("Use an SSL session-pooler URI with sslmode=require or a certificate-verifying mode.")
    conn, saver = _connect_checkpoints(dsn, sslmode=mode)
    try:
        locked = conn.execute("select pg_try_advisory_lock(%s::bigint) as locked",
                              (NOTEBOOK_SESSION_LOCK,)).fetchone()["locked"]
    except psycopg.Error:
        conn.close()
        raise RuntimeError("Could not acquire the project notebook session lock.") from None
    if not locked:
        conn.close()
        raise RuntimeError("Another inventory notebook session is open. Close it before continuing.")
    return conn, saver


def close_notebook_session(conn):
    if not conn.closed:
        try:
            conn.execute("select pg_advisory_unlock(%s::bigint)", (NOTEBOOK_SESSION_LOCK,))
        except psycopg.Error:
            pass  # The server releases session advisory locks on disconnect.
        finally:
            conn.close()


def reset_notebook_scenario(conn, scenario, seed=0):
    if scenario not in SCENARIO_NAMES:
        raise ValueError("Select a known scenario.")
    if type(seed) is not int or not -(2**31) <= seed < 2**31:
        raise ValueError("Seed must be a signed 32-bit integer.")
    try:
        return str(conn.execute("select inventory.reset_demo_seeded(%s::text, %s::integer) as run_id",
                                (scenario, seed)).fetchone()["run_id"])
    except psycopg.Error:
        raise RuntimeError("Reset did not return a result. Check the current run before retrying.") from None


def advance_notebook_clock(conn, run_id, days):
    if type(days) is not int or not 1 <= days <= 366:
        raise ValueError("Days must be an integer from 1 to 366.")
    try:
        current = conn.execute(
            "select simulated_date from inventory.demo_state where run_id = %s::uuid", (_uuid(run_id),)
        ).fetchone()
    except psycopg.Error:
        raise RuntimeError("Could not read the current simulation date.") from None
    if current is None:
        raise ValueError("The simulation run changed.")
    return advance_clock_to(conn, run_id, current["simulated_date"] + timedelta(days=days))


def advance_clock_to(conn, run_id, destination):
    try:
        return conn.execute("select inventory.advance_clock_to(%s::uuid, %s::date) as day",
                            (_uuid(run_id), destination)).fetchone()["day"]
    except psycopg.Error:
        raise RuntimeError("Advance failed or its result was lost. Check the clock before retrying.") from None


def simulated_sales(conn, run_id):
    try:
        return conn.execute(
            "select sku, sold_on, units, unmet_units from inventory.sales_history "
            "where simulated_run_id = %s::uuid order by sold_on, sku", (_uuid(run_id),),
        ).fetchall()
    except psycopg.Error:
        raise RuntimeError("Could not read the simulated sales ledger.") from None


def notebook_receive_due(service, run_id):
    try:
        return service._call("inventory_receive_due", p_run_id=_uuid(run_id))
    except Exception:
        raise RuntimeError("Receipt processing did not return a result. Inspect order status before retrying.") from None


def scenario_decisions(conn, run_id):
    try:
        return [row["rationale"] for row in conn.execute(
            "select rationale from inventory.agent_decisions where run_id = %s::uuid order by decided_on, decision_id",
            (_uuid(run_id),)
        )]
    except psycopg.Error:
        raise RuntimeError("Could not read the current run's decision log.") from None
