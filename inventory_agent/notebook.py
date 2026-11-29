"""Operator-only utilities. Keep these functions out of the model tool registry."""
from .connection import PROJECT_REF, secret
from .service import _uuid

SCENARIOS = ("disruption", "anomaly", "consolidation", "budget", "injection")


def _admin_call(statement, params):
    from psycopg import Error, connect
    from psycopg.conninfo import conninfo_to_dict

    dsn = secret("INVENTORY_ADMIN_DATABASE_URL")
    try:
        config = conninfo_to_dict(dsn)
    except Error:
        raise ValueError("Invalid inventory admin database configuration.") from None
    host, user = config.get("host", ""), config.get("user", "")
    direct = host == f"db.{PROJECT_REF}.supabase.co"
    pooled = host.endswith(".pooler.supabase.com") and user.endswith(f".{PROJECT_REF}")
    if not (direct or pooled) or config.get("hostaddr"):
        raise ValueError("Admin connection must target the selected inventory-agent project.")
    try:
        with connect(dsn, sslmode="require", connect_timeout=10) as conn:
            return conn.execute(statement, params).fetchone()[0]
    except Error:
        raise RuntimeError("The inventory admin database operation failed.") from None


def reset_scenario(scenario):
    if scenario not in SCENARIOS:
        raise ValueError("Unknown scenario")
    return str(_admin_call("select inventory.reset_demo(%s::text)", (scenario,)))


def advance_clock(run_id, days):
    if type(days) is not int or days < 1:
        raise ValueError("Days must be a positive integer")
    return _admin_call("select inventory.advance_clock(%s::uuid, %s::integer)", (_uuid(run_id), days))


def receive_due(service, run_id):
    return service._call("inventory_receive_due", p_run_id=_uuid(run_id))
