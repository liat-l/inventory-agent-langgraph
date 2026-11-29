"""Execute notebook code in an isolated process with a scripted model and only its inline application."""
import importlib.abc
import json
import os
from pathlib import Path
from types import SimpleNamespace
import sys
from unittest.mock import patch
from uuid import uuid4

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver


class BlockProjectImports(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "inventory_agent" or fullname.startswith("inventory_agent."):
            raise ImportError("Repository-local modules are unavailable in this test")


sys.meta_path.insert(0, BlockProjectImports())
notebook = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
scope = {"__name__": __name__}
for cell in notebook["cells"]:
    if cell["cell_type"] == "code":
        src = "".join(cell["source"])
        compile(src, cell["id"], "exec")
        assert not cell["outputs"] and cell["execution_count"] is None
        if "application" in cell["metadata"].get("tags", ()):
            exec(src, scope, scope)
assert not any(m == "inventory_agent" or m.startswith("inventory_agent.") for m in sys.modules)


class Script:
    def __init__(self, *responses):
        self.steps = iter(responses)

    def bind_tools(self, tools, **kwargs):
        assert len(tools) == 13
        assert not {"reset_scenario", "receive_due", "inventory_existing_orders", "advance_clock"}.intersection(
            tool.name for tool in tools
        )
        return self

    def invoke(self, messages):
        step = next(self.steps)
        return step(messages) if callable(step) else step


def call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": str(uuid4())}])


class SimulatedRpc:
    def __init__(self):
        self.run_id = str(uuid4())
        self.orders = []
        self.fail_after_insert = False
        self.draft_attempts = 0
        self.order_reads = 0

    def rpc(self, name, args):
        def execute():
            if name == "inventory_snapshot":
                data = {"run_id": self.run_id, "scenario": "disruption", "simulated_date": "2026-03-01",
                        "deadline": "2026-03-15", "currency": "USD", "budget": 20000, "remaining_budget": 20000,
                        "products": [{"sku": "PAPER", "on_hand": 160, "on_order": 0,
                                      "offers": [{"supplier_id": "west"}]}]}
            elif name == "inventory_existing_orders":
                self.order_reads += 1
                data = self.orders
            elif name == "inventory_create_draft":
                self.draft_attempts += 1
                assert self.order_reads > 0
                existing = next((row for row in self.orders if row["idempotency_key"] == args["p_idempotency_key"]), None)
                if existing and existing["lines"] != args["p_lines"]:
                    raise MockConflict
                data = existing or {"order_id": str(uuid4()), "supplier_id": args["p_supplier_id"],
                                    "idempotency_key": args["p_idempotency_key"], "lines": args["p_lines"],
                                    "status": "draft", "merchandise": 560, "ordering_fee": 0,
                                    "shipping_fee": 0, "total": 560}
                if not existing:
                    self.orders.append(data)
                if self.fail_after_insert:
                    self.fail_after_insert = False
                    raise TimeoutError("response lost")
            elif name == "inventory_send_order":
                data = next(row for row in self.orders if row["order_id"] == args["p_order_id"])
                data["status"] = "sent"
            else:
                raise AssertionError(name)
            return SimpleNamespace(data=data)

        return SimpleNamespace(execute=execute)


class MockConflict(Exception):
    code = "22023"
    message = "Idempotency key already used with a different payload"


rpc = SimulatedRpc()
service = scope["AgentInventoryService"](rpc)
thread = scope["new_thread_id"](rpc.run_id)
build_graph, run_turn = scope["build_inventory_graph"], scope["run_turn"]
restore = scope["restore_conversation"]
inventory = service.list_inventory()
key = inventory["supplier_order_keys"]["west"]
draft_args = {"run_id": rpc.run_id, "supplier_id": "west", "idempotency_key": key,
              "lines": [{"sku": "PAPER", "units": 100}]}


def assert_tool(messages, text):
    assert isinstance(messages[-1], ToolMessage), repr(messages[-1])
    assert text in messages[-1].content, repr(messages[-1])


def offline_turns(saver):
    outputs = []
    def analysis_end(messages):
        assert_tool(messages, "Order writes are disabled")
        return AIMessage(content="Analysis complete.")

    first = build_graph(service, Script(call("create_purchase_order", **draft_args), analysis_end), saver)
    run_turn(first, service, thread, "Analyze only.", emit=outputs.append)
    assert rpc.draft_attempts == 0 and not rpc.orders

    def wrong_key(messages):
        assert_tool(messages, key)
        return call("create_purchase_order", **{**draft_args, "idempotency_key": str(uuid4())})

    def lost_response(messages):
        assert_tool(messages, "Use the current stable key")
        rpc.fail_after_insert = True
        return call("create_purchase_order", **draft_args)

    def reconcile(messages):
        assert_tool(messages, "Write outcome may be unknown")
        return call("list_inventory")

    def send(messages):
        assert_tool(messages, rpc.orders[0]["order_id"])
        return call("send_purchase_order", run_id=rpc.run_id, order_id=rpc.orders[0]["order_id"])

    def attempt_changed_payload(messages):
        assert_tool(messages, '"total": "560.00"')
        return call("create_purchase_order", **{**draft_args, "lines": [{"sku": "PAPER", "units": 110}]})

    def final(messages):
        assert_tool(messages, "different payload")
        assert any("Analysis complete." == message.content for message in messages)
        return AIMessage(content="Simulated West order sent.")

    second = build_graph(service, Script(call("list_inventory"), wrong_key, lost_response, reconcile, send,
                                         attempt_changed_payload, final), saver)
    run_turn(second, service, thread, "Replenish paper.", allow_orders=True, emit=outputs.append)
    assert len(rpc.orders) == 1 and rpc.orders[0]["status"] == "sent"
    assert rpc.draft_attempts == 2
    assert sum(m.startswith("Tool call") for m in outputs) == sum(m.startswith("Tool result") for m in outputs) == 7
    assert "Agent: Simulated West order sent." in outputs
    assert len(restore(second, service, thread)) == 18
    return second


if sys.argv[2] == "offline":
    graph = offline_turns(InMemorySaver())
    rpc.run_id = str(uuid4())
    try:
        run_turn(graph, service, thread, "Old thread.", emit=lambda _: None)
    except ValueError as error:
        assert "reset requires a new thread" in str(error)
    else:
        raise AssertionError("Old thread was accepted after reset")

    with patch("langchain_openai.ChatOpenAI") as model_factory:
        model_factory.return_value.bind_tools.return_value.invoke.return_value = AIMessage(
            content="", tool_calls=[{"id": "probe", "name": "inventory_tool_probe", "args": {}}]
        )
        scope["validate_openai_model"]("configured-test-model", "offline-test-placeholder")
        assert not {"temperature", "parallel_tool_calls"}.intersection(model_factory.call_args.kwargs)
        model_factory.return_value.bind_tools.return_value.invoke.return_value = AIMessage(content="no tool")
        try:
            scope["validate_openai_model"]("configured-test-model", "offline-test-placeholder")
        except RuntimeError as error:
            assert "usable tool call" in str(error)
        else:
            raise AssertionError("Model with no tool call was accepted")
    print("Inline scripted graph passed.")
elif sys.argv[2] in {"postgres-seed", "postgres-resume"}:
    connect = scope["_connect_checkpoints"]
    state_file = Path("test-thread.json")
    conn, saver = connect(os.environ["TEST_DATABASE_URL"])
    try:
        if sys.argv[2] == "postgres-seed":
            offline_turns(saver)
            state_file.write_text(json.dumps({"run_id": rpc.run_id, "thread": thread}), encoding="utf-8")
            print("PostgreSQL checkpoints written by first process.")
        else:
            saved = json.loads(state_file.read_text(encoding="utf-8"))
            rpc.run_id, thread = saved["run_id"], saved["thread"]

            def follow_up(messages):
                assert any(message.content == "Simulated West order sent." for message in messages)
                return AIMessage(content="Restored the decision.")

            resumed = build_graph(service, Script(follow_up), saver)
            history = restore(resumed, service, thread)
            assert len(history) == 18
            run_turn(resumed, service, thread, "What was the decision?", emit=lambda _: None)
            assert len(restore(resumed, service, thread)) == 20
            assert restore(resumed, service, thread)[-1].content == "Restored the decision."
            assert restore(resumed, service, scope["new_thread_id"](rpc.run_id)) == []
            print("PostgreSQL checkpoint reconnect passed in a fresh process.")
    finally:
        conn.close()
else:
    raise AssertionError("Unexpected test mode")
