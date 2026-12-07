"""Single-operator Gradio interface using the notebook's existing graph session."""
from contextlib import contextmanager
from threading import RLock
from uuid import UUID

from langchain_core.messages import AIMessage, HumanMessage

from .agent import (AgentInventoryService, _thread_config, build_inventory_graph, new_thread_id,
                    restore_conversation, run_turn, validate_openai_model)
from .connection import make_supabase_client, secret
from .persistence import (SCENARIO_NAMES, advance_notebook_clock, close_notebook_session,
                          open_supabase_checkpoints, reset_notebook_scenario)


@contextmanager
def open_agent():
    service = AgentInventoryService(make_supabase_client(secret("SUPABASE_URL"), secret("SUPABASE_KEY")))
    try:
        model = validate_openai_model(secret("OPENAI_MODEL"), secret("OPENAI_API_KEY"))
        connection, saver = open_supabase_checkpoints(secret("SUPABASE_DB_URI"))
        try:
            yield build_inventory_graph(service, model, saver), service, connection
        finally:
            close_notebook_session(connection)
    finally:
        service._client.postgrest.session.close()


class InventoryUI:
    def __init__(self, graph, service, connection):
        self.graph = graph
        self.service = service
        self.connection = connection
        self.lock = RLock()

    def view(self, thread):
        with self.lock:
            snapshot = self.service.list_inventory()
            try:
                _thread_config(snapshot["run_id"], thread)
            except ValueError:
                thread = new_thread_id(snapshot["run_id"])
            history = [
                {"role": "user" if isinstance(message, HumanMessage) else "assistant", "content": message.content}
                for message in restore_conversation(self.graph, self.service, thread)
                if isinstance(message, (HumanMessage, AIMessage)) and isinstance(message.content, str)
                and message.content
            ]
            summary = (
                f"**{snapshot['simulated_date']} · {snapshot['scenario']}**  \n"
                f"Initial budget: ${snapshot['budget']:,.2f} · Remaining: ${snapshot['remaining_budget']:,.2f} "
                f"· Committed: ${snapshot['budget'] - snapshot['remaining_budget']:,.2f}"
            )
            orders = [
                [order["order_id"], order["supplier_id"], order["status"], order["due_on"] or "",
                 ", ".join(f"{line['sku']} × {line['units']}" for line in order["lines"]),
                 f"${order['total']:,.2f}"]
                for order in snapshot["existing_orders"]
            ]
            return thread, history, summary, orders

    def send(self, thread, prompt, allow_orders, cancel_order_id=None):
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 8000:
            raise ValueError("Enter a message of 1–8000 characters.")
        with self.lock:
            thread, *_ = self.view(thread)
            run_turn(self.graph, self.service, thread, prompt.strip(), allow_orders=allow_orders,
                     cancel_order_id=cancel_order_id,
                     emit=lambda _: None)
            return self.view(thread)

    def reset(self, thread, scenario, confirmed, seed=0):
        if confirmed is not True or scenario not in SCENARIO_NAMES:
            raise ValueError("Select a scenario and confirm the reset.")
        with self.lock:
            reset_notebook_scenario(self.connection, scenario, seed)
            return self.view(thread)

    def advance(self, thread, days):
        if type(days) not in (int, float) or not 1 <= days <= 366 or int(days) != days:
            raise ValueError("Enter a whole number of days from 1 to 366.")
        with self.lock:
            run_id = self.service.list_inventory()["run_id"]
            advance_notebook_clock(self.connection, run_id, int(days))
            return self.view(thread)


def build_ui(graph, service, connection):
    import gradio as gr

    operator = InventoryUI(graph, service, connection)

    def invoke(action, *args):
        try:
            return action(*args)
        except Exception:
            raise gr.Error("The request could not be completed. Refresh and inspect the simulation before retrying.") from None

    def send(thread, prompt, allow_orders, cancel_order_id):
        if not prompt or not prompt.strip() or len(prompt) > 8000:
            raise gr.Error("Enter a message of 1–8000 characters.")
        try:
            approved = str(UUID(cancel_order_id.strip())) if cancel_order_id and cancel_order_id.strip() else None
        except ValueError:
            raise gr.Error("Enter a valid order UUID or leave the authorization field empty.") from None
        return (*invoke(operator.send, thread, prompt, allow_orders, approved), "", False, "")

    def reset(thread, scenario, confirmed, seed):
        if not confirmed:
            raise gr.Error("Confirm that the current simulation will be cleared.")
        if type(seed) not in (int, float) or not -(2**31) <= seed < 2**31 or int(seed) != seed:
            raise gr.Error("Enter a signed 32-bit whole number as the seed.")
        return (*invoke(operator.reset, thread, scenario, confirmed, int(seed)), False)

    def advance(thread, days):
        if type(days) not in (int, float) or not 1 <= days <= 366 or int(days) != days:
            raise gr.Error("Enter a whole number of days from 1 to 366.")
        return invoke(operator.advance, thread, days)

    with gr.Blocks(title="Inventory Agent", analytics_enabled=False) as app:
        thread = gr.BrowserState(storage_key="inventory-agent-thread")
        gr.Markdown("# Inventory Agent")
        with gr.Row():
            with gr.Column(scale=3):
                chat = gr.Chatbot(label="Conversation", sanitize_html=True)
                message = gr.Textbox(label="Message", placeholder="Ask about stock or replenishment")
                allow = gr.Checkbox(label="Authorize simulated order writes for this turn")
                cancel = gr.Textbox(label="Authorize cancellation for this order ID", placeholder="Optional order UUID")
                send_button = gr.Button("Send", variant="primary")
            with gr.Column(scale=2):
                summary = gr.Markdown()
                orders = gr.Dataframe(
                    headers=["Order", "Supplier", "Status", "Expected delivery", "Lines", "Cost"],
                    datatype=["str"] * 6, interactive=False, label="Current orders",
                )
                scenario = gr.Dropdown(SCENARIO_NAMES, value=SCENARIO_NAMES[0], label="Scenario")
                seed = gr.Number(value=0, label="Supplier message seed")
                confirm = gr.Checkbox(label="Confirm clearing the current simulation")
                reset_button = gr.Button("Reset scenario")
                days = gr.Number(value=1, label="Days to advance")
                advance_button = gr.Button("Advance clock")
                refresh_button = gr.Button("Refresh")
        view = [thread, chat, summary, orders]
        app.load(lambda thread: invoke(operator.view, thread), thread, view)
        refresh_button.click(lambda thread: invoke(operator.view, thread), thread, view)
        send_button.click(send, [thread, message, allow, cancel], [*view, message, allow, cancel])
        message.submit(send, [thread, message, allow, cancel], [*view, message, allow, cancel])
        reset_button.click(reset, [thread, scenario, confirm, seed], [*view, confirm])
        advance_button.click(advance, [thread, days], view)
    return app


def launch_ui(graph, service, connection, *, share=False, prevent_thread_lock=False):
    auth = None
    if share:
        password = secret("INVENTORY_UI_PASSWORD")
        if len(password) < 16:
            raise RuntimeError("Set a separate UI password of at least 16 characters.")
        auth = ("inventory-manager", password)
    return build_ui(graph, service, connection).launch(
        server_name="127.0.0.1", share=share, auth=auth, inline=False, show_error=False,
        prevent_thread_lock=prevent_thread_lock,
    )


if __name__ == "__main__":
    with open_agent() as session:
        launch_ui(*session)
