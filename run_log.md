# Extension run log

## Baseline and Task 1

- Baseline at `667c8a9`: pytest was initially missing. After installing it, 12 tests passed and 8 PostgreSQL tests skipped because a disposable DSN was absent. The historical workspace used unittest discovery.
- Added Gradio callbacks, browser thread persistence, dashboard, confirmed reset, human clock controls, dependencies and repository-backed notebook imports. Preserved the isolated-process checkpoint tests by exercising the shared modules from the checkout.
- The first local integration run observed two setup subtest failures while the lock and notebook were being regenerated. After synchronizing them, pytest reported 22 passed and 21 subtests passed with disposable PostgreSQL. The generated notebook passed the schema, syntax, output and synchronization checks.
- Supabase project inspection confirmed the target ref and an `INACTIVE` status. The live migration-history request timed out. No remote migrations had been attempted.
