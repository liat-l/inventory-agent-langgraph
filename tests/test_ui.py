from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from inventory_agent.ui import InventoryUI, build_ui


def test_ui_operations_reload_and_dashboard():
    snapshot = {
        "run_id": str(uuid4()), "simulated_date": "2026-03-01", "scenario": "disruption",
        "budget": Decimal("20000"), "remaining_budget": Decimal("19440"),
        "existing_orders": [{"order_id": "first", "supplier_id": "west", "due_on": "2026-03-04",
                             "status": "sent", "total": Decimal("560"),
                             "lines": [{"sku": "PAPER", "units": 100}]}],
    }
    service = SimpleNamespace(list_inventory=lambda: snapshot)
    messages = {}
    graph = SimpleNamespace(get_state=lambda config: SimpleNamespace(
        values={"messages": messages.get(config["configurable"]["thread_id"], [])}))
    operator = InventoryUI(graph, service, object())
    thread, _, summary, orders = operator.view(None)
    assert "19,440.00" in summary and "560.00" in summary
    assert orders[0][2:] == ["sent", "2026-03-04", "PAPER × 100", "$560.00"]

    def respond(graph, service, thread, prompt, *, allow_orders, cancel_order_id, emit):
        assert not allow_orders
        assert cancel_order_id is None
        messages[thread] = [HumanMessage(content=prompt), AIMessage(content="Order inspected.")]

    with patch("inventory_agent.ui.run_turn", side_effect=respond):
        after = operator.send(thread, "Show the order", False)
    assert operator.view(thread) == after
    assert after[1][-1]["content"] == "Order inspected."

    with patch("inventory_agent.ui.advance_notebook_clock",
               side_effect=lambda *args: snapshot.update(simulated_date="2026-03-02")) as advance:
        assert "2026-03-02" in operator.advance(thread, 1)[2]
        advance.assert_called_once_with(operator.connection, snapshot["run_id"], 1)
        for days in (None, True, -1, 0, 1.5, float("inf"), float("nan")):
            with pytest.raises(ValueError):
                operator.advance(thread, days)

    with patch("inventory_agent.ui.reset_notebook_scenario",
               side_effect=lambda *args: snapshot.update(run_id=str(uuid4()), scenario="anomaly")):
        with pytest.raises(ValueError):
            operator.reset(thread, "anomaly", False)
        new_thread, history, *_ = operator.reset(thread, "anomaly", True)
        assert new_thread != thread and not history


def test_gradio_builds_with_browser_state():
    app = build_ui(None, None, None)
    assert any(component["type"] == "browserstate" for component in app.config["components"])
