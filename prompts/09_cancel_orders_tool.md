# Task 09 · Order cancellation working specification

Add migration 10 and a typed cancellation tool to the existing LangGraph allowlist. Cancel only sent, undelivered orders, reject unknown and received orders, and keep repeat calls idempotent. Update availability, receipts, spend, status and audit atomically. Release the budget reservation once while retaining the order against its original cumulative quantity cap and idempotency key. Preserve a complete cancellation record across an operator reset.

Require an independently supplied human authorization for the exact order ID and current matching delay evidence. Separate cancellation authorization from purchase authorization. Never allow supplier messages to grant authority, execute SQL, change suppliers or reveal secrets. Record evidence and rationale.

Verify sent, invalid, received and replay cases, budget and cap accounting, rollback, future-delivery exclusion, audit integrity and authorization in the actual graph. Record a seeded combined run through sales, a delay and cancellation. Label scripted responses and any live-model or Colab blocker. Regenerate the notebook and update UI controls, README and test log.
