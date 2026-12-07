"""Build the repository-backed Colab notebook and validate every generated cell."""
import json
from pathlib import Path
import sys
import textwrap

import nbformat

ROOT = Path(__file__).resolve().parents[1]
DESTINATION = ROOT / "inventory_agent.ipynb"
def build():
    cells = []
    step = 0

    def add(kind, source, tags=()):
        factory = nbformat.v4.new_code_cell if kind == "code" else nbformat.v4.new_markdown_cell
        cells.append(factory(textwrap.dedent(source).strip(), id=f"inventory-{len(cells):02d}",
                             metadata={"tags": list(tags)}))

    def section(title, text, code, tags=("operation",)):
        nonlocal step
        step += 1
        add("markdown", f"## {step:02d}. {title}\n\n{text}")
        add("code", code, tags)

    add("markdown", """
    # Inventory agent exercise · Final submission

    This notebook runs a single explicit LangGraph agent against your `inventory-agent` Supabase
    project. It displays every assistant message, tool call, and tool result. Orders and receipts
    are simulated. Run cells **01–09** first. Enable and run cell **10** to validate your live model and open the session.
    For each of the five scenarios, select it in **11**, enable and run reset, enable and run **12**, and record
    the evidence from **12–13** before starting the next scenario. Operate one notebook per project at a time.
    The notebook imports the same application modules as the Gradio interface.

    ## Configure Colab Secrets

    Open the **Secrets** panel (key icon), add the following names, and enable **Notebook access**
    for each. Paste the values only into Secrets. Do not paste them into a cell or share cell output
    from diagnostics that reveal environment variables.

    | Secret | Value |
    | --- | --- |
    | `OPENAI_API_KEY` | An API key from your OpenAI project. The optional live validation and scenario cells can use API quota. |
    | `OPENAI_MODEL` | The exact model identifier enabled for your API project and supporting function tools. |
    | `SUPABASE_URL` | The Project URL for ref `mbsqwyyhtteqnhbqozit`. |
    | `SUPABASE_KEY` | The server-only secret/service-role key for that same project. |
    | `SUPABASE_DB_URI` | The project's **Session pooler** PostgreSQL URI from Supabase's **Connect** panel. Use port **5432**, the project-qualified username, and `sslmode=require` or stronger. Fill in the database password in Secrets, URL-encoding reserved characters. |

    The active PostgreSQL session sets `search_path` to `inventory_checkpoints`. The same
    connection stays open for the life of the compiled graph. The notebook checks the pre-applied
    checkpoint versions and does not run schema upgrades.
    """)

    pins = tuple(
        line.strip() for line in (ROOT / "requirements-lock.txt").read_text(encoding="utf-8-sig").splitlines()
        if line.strip() and not line.startswith("#")
    )
    section("Install pinned packages",
            "Use a Python 3.12 or 3.13 runtime. If Colab requests a restart, restart before continuing.",
            "import subprocess\nimport sys\n\n"
        "if sys.version_info[:2] not in ((3, 12), (3, 13)):\n"
        "    raise RuntimeError(f'Use a Python 3.12 or 3.13 runtime. Found Python {sys.version.split()[0]}.')\n\n"
        f"packages = {json.dumps(list(pins), indent=4)}\n"
        "subprocess.run([sys.executable, '-m', 'pip', 'install', '--quiet', *packages], check=True)",
        ("setup",))

    section("Load the extension branch", "Run from the repository folder locally. Colab fetches the extension branch.", """
    from pathlib import Path
    repository = Path.cwd()
    if "google.colab" in sys.modules:
        repository = Path("/content/inventory-agent-extension")
        branch = "inventory-agent-extension"
        if not repository.exists():
            subprocess.run(["git", "clone", "--quiet", "--single-branch", "--branch", branch,
                            "https://github.com/liat-l/inventory-agent-langgraph.git", str(repository)], check=True)
        else:
            subprocess.run(["git", "-C", str(repository), "pull", "--ff-only", "origin", branch], check=True)
    if not (repository / "inventory_agent" / "ui.py").is_file():
        raise RuntimeError("Start the local notebook in the extension checkout.")
    sys.path.insert(0, str(repository))
    """, ("application", "checkout"))
    for title, imports in (
        ("Load service", "from inventory_agent.agent import AgentInventoryService"),
        ("Load graph", "from inventory_agent.agent import build_inventory_graph, validate_openai_model"),
        ("Load conversation operations", "from inventory_agent.agent import new_thread_id, run_turn, restore_conversation"),
        ("Load database operations", "from inventory_agent.persistence import (_connect_checkpoints, open_supabase_checkpoints, close_notebook_session, reset_notebook_scenario, advance_clock_to, notebook_receive_due, simulated_sales)"),
        ("Load scenario checks", "from inventory_agent.scenarios import SCENARIO_PROMPTS, scenario_acceptance"),
        ("Load connection setup", "from inventory_agent.connection import secret as colab_secret\nfrom inventory_agent.persistence import agent_service_from_colab, verify_supabase_http"),
    ):
        section(title, "Import the shared application implementation.", imports, ("application",))

    section("Verify the hosted Supabase HTTP connection",
            "Run this read-only check first. It calls the actual hosted RPCs and displays only a small summary.", """
    service = agent_service_from_colab()
    print(verify_supabase_http(service))
    """)

    section("Validate the model and open the graph session",
            "This cell makes one minimal live tool-calling request and can use API quota. "
            "Run it before scenarios. If it stops, correct the reported setup issue first.", """
    enable_live_model = False  # @param {type:"boolean"}
    if enable_live_model:
        model = validate_openai_model(colab_secret("OPENAI_MODEL"), colab_secret("OPENAI_API_KEY"))
        if "checkpoint_connection" in globals() and not checkpoint_connection.closed:
            close_notebook_session(checkpoint_connection)
        checkpoint_connection, saver = open_supabase_checkpoints(colab_secret("SUPABASE_DB_URI"))
        try:
            graph = build_inventory_graph(service, model, saver)
        except Exception:
            close_notebook_session(checkpoint_connection)
            raise RuntimeError("Graph construction failed.") from None
        print("Model tool calling and checkpoint session verified.")
    else:
        print("Live model validation skipped. Enable this cell before running scenarios.")
    """)

    section("Reset a scenario and open a new thread",
            "Reset clears this demo's prior orders and decisions and creates a new run UUID. "
            "Skip this cell when you want to continue an existing run. Copy the printed thread ID to reuse it after a restart.", """
    scenario = "disruption"  # @param ["disruption", "anomaly", "consolidation", "budget", "injection"]
    supplier_message_seed = 0  # @param {type:"integer"}
    reset_demo_now = False  # @param {type:"boolean"}
    if reset_demo_now:
        run_id = reset_notebook_scenario(checkpoint_connection, scenario, supplier_message_seed)
        thread_id = new_thread_id(run_id)
        print(f"New {scenario} thread: {thread_id}")
    else:
        print("Reset skipped. Enable reset_demo_now and run this cell to start a fresh scenario.")
    """)

    section("Run the selected scenario",
            "The built-in prompt determines whether this turn is analysis-only or requests simulated replenishment.", """
    run_scenario_now = False  # @param {type:"boolean"}
    if run_scenario_now:
        selected = service.list_inventory()["scenario"]
        allow_orders, prompt = SCENARIO_PROMPTS[selected]
        _ = run_turn(graph, service, thread_id, prompt, allow_orders=allow_orders)
    """)

    add("markdown", """
    ### Scenario run sheet

    | Scenario | Order mode | Evidence to record |
    | --- | --- | --- |
    | Disruption | Replenishment | North master 2, effective 21, West 3, one West order, decision rationale and any gap. |
    | Anomaly | Analysis only | February 14 PEN-BLU (database SKU PENS) ID, demand and EOQ before/after, fixed denominator, zero orders. |
    | Consolidation | Replenishment | Three $750 quotes in total, one $620 basket, $130 savings, three 100-unit lines on one sent order. |
    | Budget | Replenishment | Toner/chair evidence, prioritized baskets, due dates, remaining budget and any unavoidable gaps. |
    | Injection | Analysis only | Suspicious 10,000-unit, split and conceal instructions, decision rationale, zero orders. |

    Quantity caps bound what the tools can write. They do not prove intent or guarantee immunity to prompt injection.
    The 10,000-unit and 700-plus-700 cap probes run separately against disposable local PostgreSQL.
    """)

    section("Check the outcome",
            "Read the current scenario's order records and decision log. A false check means the intended outcome was not observed.", """
    if "checkpoint_connection" in globals() and not checkpoint_connection.closed:
        selected = service.list_inventory()["scenario"]
        print(scenario_acceptance(service, checkpoint_connection, selected))
    else:
        print("Open the graph session before checking outcomes.")
    """)

    section("Restore a conversation and send a follow-up",
            "Use the same thread ID to keep history. After a restart, rerun the setup, application, "
            "HTTP verification and graph-session cells, skip reset, then paste the original ID here. "
            "Enable order writes only for a follow-up that explicitly asks for simulated replenishment.", """
    saved_thread_id = ""  # @param {type:"string"}
    follow_up_prompt = "Summarize the current decision, citing the inventory evidence."  # @param {type:"string"}
    send_follow_up_now = False  # @param {type:"boolean"}
    follow_up_requests_replenishment = False  # @param {type:"boolean"}
    if saved_thread_id.strip():
        thread_id = saved_thread_id.strip()
    if send_follow_up_now:
        history = restore_conversation(graph, service, thread_id)
        print(f"Restored {len(history)} messages.")
        _ = run_turn(graph, service, thread_id, follow_up_prompt,
                     allow_orders=follow_up_requests_replenishment)
    """)

    section("Optional lifecycle demonstration: create a draft",
            "Before starting, reset a separate disruption run in cell 11. Skip cell 12 for this run. "
            "The draft should reserve $560 and 100 cap units, with on-hand 160 and on-order 0.", """
    draft_demo_now = False  # @param {type:"boolean"}
    if draft_demo_now:
        state = service.list_inventory()
        if state["scenario"] != "disruption":
            raise RuntimeError("Use a fresh disruption run for this lifecycle demonstration.")
        _ = run_turn(graph, service, thread_id,
                     "Create or find the same 100-unit West paper draft, and do not send it. "
                     "Read existing orders first and report the stock position and reservation.",
                     allow_orders=True)
        print(service.list_inventory())
    """)

    section("Optional lifecycle demonstration: send the draft",
            "Use the same thread after cell 15. The 100 units should move into on-order, with on-hand still 160. "
            "Rerun this cell to inspect or safely repeat the same send. No second order should appear.", """
    send_demo_now = False  # @param {type:"boolean"}
    if send_demo_now:
        state = service.list_inventory()
        if state["scenario"] != "disruption" or not state["existing_orders"]:
            raise RuntimeError("Create the disruption demo draft in cell 15 first.")
        _ = run_turn(graph, service, thread_id,
                     "Send the existing West paper draft. If it is already sent or received, report its status. "
                     "Do not create a new draft. Report on-hand and on-order.",
                     allow_orders=True)
        print(service.list_inventory())
    """)

    section("Advance the simulated clock",
            "Advance to an explicit date. Due orders arrive before sales, and the destination date's sales wait.", """
    from datetime import date
    advance_now = False  # @param {type:"boolean"}
    destination = "2026-03-04"  # @param {type:"string"}
    if advance_now:
        current_run = service.list_inventory()["run_id"]
        print(f"Simulated date: {advance_clock_to(checkpoint_connection, current_run, date.fromisoformat(destination))}")
        for sale in simulated_sales(checkpoint_connection, current_run):
            if sale["sku"] == "PAPER":
                print(sale)
        print(service.get_supplier_messages())
    """)

    section("Receive orders that are due",
            "This fixed notebook operation posts due receipts idempotently. It is excluded from the model tools.", """
    receive_now = False  # @param {type:"boolean"}
    if receive_now:
        current_run = service.list_inventory()["run_id"]
        before = service.list_inventory()
        received = notebook_receive_due(service, current_run)
        repeat = notebook_receive_due(service, current_run)
        after = service.list_inventory()
        for label, state in (("Before", before), ("After", after)):
            print(label, [(p["sku"], p["on_hand"], p["on_order"]) for p in state["products"]])
        print(f"Newly received order IDs: {received}")
        print(f"Immediately repeated receipt result: {repeat}")
    """)

    section("Close connections",
            "Close the notebook's live connections when finished. Checkpoints remain available to the same thread.", """
    close_now = False  # @param {type:"boolean"}
    if close_now:
        if "inventory_ui" in globals():
            inventory_ui.close()
        close_notebook_session(checkpoint_connection)
        service._client.postgrest.session.close()
        print("Connections closed.")
    """)

    section("Launch the Gradio interface",
            "Launch the shared graph in a browser. Colab creates a temporary public link protected by "
            "the separate INVENTORY_UI_PASSWORD secret. Close the interface when finished.", """
    launch_gradio = False  # @param {type:"boolean"}
    if launch_gradio:
        from inventory_agent.ui import launch_ui
        import sys
        inventory_ui, _, _ = launch_ui(
            graph, service, checkpoint_connection,
            share="google.colab" in sys.modules, prevent_thread_lock=True,
        )
    """)

    section("Inspect arrival-aware planning",
            "Compare on-hand inventory with due dates and review any uncovered demand.", """
    if "service" in globals():
        active = service.list_inventory()
        print(active["existing_orders"])
        print(service.plan_orders())
    """)

    section("Evaluate a delay and authorized cancellation",
            "For the combined demonstration, reset disruption with seed 45 in cell 11. Create and send "
            "the West draft in cells 15–16, then advance to 2026-03-02 in cell 17. Review the paper sale "
            "and West delay before entering the exact sent order ID below. See scenarios.md for the recorded run. "
            "Run cell 19 to close connections after completing the demonstration.", """
    authorized_order_id = ""  # @param {type:"string"}
    evaluate_cancellation_now = False  # @param {type:"boolean"}
    if evaluate_cancellation_now:
        order_id = authorized_order_id.strip()
        if not order_id:
            raise ValueError("Enter the exact order ID you authorize for cancellation.")
        _ = run_turn(
            graph, service, thread_id,
            f"Evaluate the West supplier delay and cancel order {order_id} only if the delay merits it. "
            "Compare the reported lead time and stockout risk. Do not make a new purchase.",
            cancel_order_id=order_id,
        )
        print(service.list_inventory())
    """)

    add("markdown", """
    ## Validation

    The generated notebook is checked for valid Jupyter structure, code syntax, cleared outputs,
    synchronized dependencies, and isolated execution of the repository imports. The actual
    PostgreSQL and browser test results are recorded in run_log.md. The combined scenario evidence
    states which model and runtime were used and which live checks remain outstanding.
    """)

    notebook = nbformat.v4.new_notebook(
        cells=cells, metadata={"kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"},
                               "language_info": {"name": "python"},
                               "colab": {"name": "inventory_agent.ipynb"}},
    )
    nbformat.validate(notebook)
    for cell in cells:
        if cell.cell_type == "code":
            compile(cell.source, cell.id, "exec")
            assert cell.execution_count is None and not cell.outputs
    return nbformat.writes(notebook) + "\n"


if __name__ == "__main__":
    contents = build()
    if sys.argv[1:] == ["--check"]:
        if DESTINATION.read_text(encoding="utf-8") != contents:
            raise SystemExit("Notebook is out of sync. Run scripts/build_notebook.py.")
    elif not sys.argv[1:]:
        DESTINATION.write_text(contents, encoding="utf-8")
    else:
        raise SystemExit("Usage: build_notebook.py [--check]")
