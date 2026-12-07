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

## Task 4 · Arrival-aware planning

- Reorder-point checks now distinguish on-hand quantities from arrivals inside the lead time and expose the projected first stockout. The planner calculates coverage for each date and reports deadline warnings and late incoming units.
- Added March 5 reorder, $300 deadline warning with both receipt dates, same-day and multiple-arrival coverage, and a PostgreSQL baseline regression against the actual disruption fixture.
- Instructor quantity/cost target **FAIL** against the existing fixture. The verified no-incoming baseline and revised plan choose West, 190 reams and $1,064. The migrated unit price is $5.60 with zero fees, so an actual quote for 520 is $2,912. Historical prices and the no-incoming heuristic were preserved.
- Supabase verified the migration 09 history entry `20261207195934`.
- Pytest reported 30 passed and 23 subtests passed on disposable PostgreSQL. The regenerated notebook passed validation.

## Task 5 · Cancellation

- Migration 10 adds order status, an audit snapshot that survives demo reset, once-only budget release, receipt exclusion and a narrow service-role RPC. Cancelled quantities remain charged against cumulative caps.
- Added the typed graph tool and explicit manager authorization for the exact order. Added tests for draft, unknown and received rejection, empty authorization and suspicious messages, rollback, budget, cap, audit and future deliveries, plus concurrent retries of the same clock destination.
- The combined test initially shared its database connection between checkpoint and RPC work, which produced intermittent transport errors. It now uses separate sessions as production does. A subsequent assertion compared a formatted dollar string to a Decimal and was corrected.
- The full suite reported 34 passed and 23 subtests passed with disposable PostgreSQL on both Python 3.12.10 and 3.13.5. Notebook generation and validation passed.
