# Applied migrations

Project `inventory-agent` (`mbsqwyyhtteqnhbqozit`), Frankfurt, Free plan.

| Supabase version | Local file |
| --- | --- |
| `20261129180345` | `supabase/migrations/01_inventory_schema.sql` |
| `20261129180657` | `supabase/migrations/02_inventory_fixtures.sql` |
| `20261129180706` | `supabase/migrations/03_inventory_api.sql` |
| `20261129180714` | `supabase/migrations/04_inventory_checkpoints.sql` |
| `20261129180759` | `supabase/migrations/05_inventory_po_lines_fk_index.sql` |
| `20261129182438` | `supabase/migrations/06_inventory_scheduled_receipts.sql` |
| `20261129183718` | `supabase/migrations/07_inventory_existing_orders.sql` |
| `20261207195832` | `supabase/migrations/08_inventory_daily_sales.sql` |
| `20261207195934` | `supabase/migrations/09_inventory_supplier_messages.sql` |
| `20261207200814` | `supabase/migrations/10_inventory_order_cancellation.sql` |

The extension migrations were verified in the existing project on December 7, 2026.
Run [extension.sql](checks/extension.sql) as the project operator to reproduce the
rollback-only check. Service-role cancellation and rejection of anonymous cancellation
were also verified in the function privileges. The service role cannot advance the clock.
