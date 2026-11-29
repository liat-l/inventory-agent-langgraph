"""Notebook and application connection setup. Configuration is never a tool argument."""
import os
from urllib.parse import urlsplit

from .service import InventoryService

PROJECT_REF = "mbsqwyyhtteqnhbqozit"


def secret(name):
    value = os.getenv(name)
    if value:
        return value
    try:
        from google.colab import userdata
        value = userdata.get(name)
    except Exception:
        value = None
    if not value:
        raise RuntimeError(f"Configure {name} in your environment or Colab Secrets.")
    return value


def make_supabase_client(url, key):
    from supabase import ClientOptions, create_client
    target = urlsplit(url)
    if (target.scheme != "https" or target.netloc != f"{PROJECT_REF}.supabase.co"
            or target.path not in ("", "/") or target.query or target.fragment):
        raise ValueError("SUPABASE_URL must identify the selected inventory-agent project.")
    try:
        return create_client(url, key, options=ClientOptions(postgrest_client_timeout=15))
    except Exception:
        raise RuntimeError("Could not initialize the inventory-agent Supabase client.") from None


def connect_inventory():
    return InventoryService(make_supabase_client(secret("SUPABASE_URL"), secret("SUPABASE_KEY")))
