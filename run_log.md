# Extension run log

## Baseline and Task 1

- Baseline at `667c8a9`: pytest was initially missing. After installing it, 12 tests passed and 8 PostgreSQL tests skipped because a disposable DSN was absent. The historical workspace used unittest discovery.
- Added Gradio callbacks, browser thread persistence, dashboard, confirmed reset, human clock controls, dependencies and repository-backed notebook imports. Preserved the isolated-process checkpoint tests by exercising the shared modules from the checkout.
- The first local integration run observed two setup subtest failures while the lock and notebook were being regenerated. After synchronizing them, pytest reported 22 passed and 21 subtests passed with disposable PostgreSQL. The generated notebook passed the schema, syntax, output and synchronization checks.
- Supabase project inspection confirmed the target ref and an `INACTIVE` status. The live migration-history request timed out. No remote migrations had been attempted.
- Headless Microsoft Edge verified dashboard rendering, sending a message, and restoration of the same thread after reload with a scripted backend. The separate PostgreSQL regression covers real checkpoint restoration. The browser run emitted a Gradio/Starlette deprecation warning.

## Task 2 · Daily sales

- Migration 08 adds fulfilled/unmet ledger fields and transactional date-based advancement. The destination date receives deliveries without selling its stock that day.
- Paper's historical seed and the stated acceptance example disagree. The generated paper schedule follows the example, while the previous history and the non-paper seed pattern are preserved. Forecasts still use fulfilled units.
- Updated `supabase/checks/orders.sql` and the disruption portion of `tests/scenario_walkthrough.py` for automatic receipts on arrival and 62 units sold before March 4. Exact due-date and duplicate-receipt assertions remain. Added rolling sales, shortage, after-deadline, same-day arrival, retry and forced rollback assertions.
- The first Task 2 run had two test-harness failures due to an assertion placed in the wrong method and an unreset test role. Both were corrected before repeating the suite.
- The final Task 2 repeat on local PostgreSQL reported 24 passed and 21 subtests passed. The regenerated notebook validated successfully. Supabase accepted the resume request for the same project and reported `COMING_UP`.

## Task 3 · Supplier messages

- Migration 09 adds seeded replay, message provenance and operator-only seeded reset. Typed supplier options accept only a matching recorded delay as a request-local analysis override.
- Added SQL tests for repeated and split advances, different seeds, date bounds, supplier integrity and unchanged master lead times. Added a tool test rejecting an override sourced from a suspicious message.
- The initial run found a missing test import. After adding it, pytest reported 26 passed and 21 subtests passed on disposable PostgreSQL. Notebook regeneration and validation passed.
- The resumed Supabase project returned the seven baseline migrations, zero orders and unchanged historical row counts. Migration 08 was applied and its history entry `20261207195832` was verified.
- The available OpenAI credential was checked for the live combined run. Model discovery returned HTTP 401. No live model response was observed.
