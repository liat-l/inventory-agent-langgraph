# Task 05 · Gradio interface working specification

Extend the existing checkpointed LangGraph inventory agent with a Gradio operator interface. Reuse the production service, graph, run-scoped thread IDs, restoration, reset, and clock operations. Retain the current notebook workflows.

Provide chat, loading and sanitized errors, a live date/budget/order dashboard, confirmed scenario reset and positive whole-day clock advancement. Persist the thread in browser storage and replace it when the simulation run changes. Refresh state after each action. Require an explicit human order-write opt-in. Reset and clock controls must stay outside the model tool registry.

Load connection secrets server-side from the environment or Colab Secrets. Bind to loopback by default. Any Colab tunnel must require a separate UI login. Keep displayed output free of credentials.

Verify callbacks, refresh restoration, dashboard contents, confirmed reset, time and invalid inputs, and forbidden tools. Smoke-test the browser if available. Deliver the app, tests, dependency configuration, notebook launch cell, README instructions and observed results.
