with demo_tables as (
  select c.oid, c.relrowsecurity
  from pg_class c join pg_namespace n on n.oid = c.relnamespace
  where n.nspname in ('inventory','inventory_checkpoints') and c.relkind = 'r'
), demo_functions as (
  select p.oid, n.nspname, p.proname, p.prosecdef
  from pg_proc p join pg_namespace n on n.oid = p.pronamespace
  where n.nspname = 'inventory' or (n.nspname = 'public' and p.proname in (
    'inventory_snapshot','inventory_sales','inventory_create_draft','inventory_send_order',
    'inventory_receive_due','inventory_log_decision','inventory_scheduled_receipts','inventory_existing_orders'
  ))
), client_roles(role_name) as (values ('anon'), ('authenticated'))
select
  (select count(*) from inventory.products) as products,
  (select count(*) from inventory.suppliers) as suppliers,
  (select count(*) from inventory.supplier_products) as offers,
  (select count(*) from (select sku from inventory.supplier_products group by sku having count(*) = 2) x) as dual_sourced,
  (select count(*) from inventory.sales_history) as daily_sales_rows,
  (select count(*) from (select sku from inventory.sales_history group by sku having count(*) = 180) x) as skus_with_180_rows,
  (select count(*) from inventory.supplier_messages) as supplier_messages,
  (select scenario from inventory.demo_state) as scenario_after_rollback,
  (select simulated_date from inventory.demo_state) as clock_after_rollback,
  (select count(*) from inventory.purchase_orders) as orders_after_rollback,
  (select count(*) from inventory_checkpoints.checkpoint_migrations) as checkpoint_versions,
  (select max(v) from inventory_checkpoints.checkpoint_migrations) as latest_checkpoint_version,
  (select count(*) from demo_tables) as tables,
  (select bool_and(relrowsecurity) from demo_tables) as all_rls_enabled,
  (select count(*) from demo_tables cross join client_roles
    where has_any_column_privilege(role_name, oid, 'SELECT,INSERT,UPDATE,REFERENCES')
       or has_table_privilege(role_name, oid, 'DELETE,TRUNCATE,TRIGGER')) as client_table_grants,
  (select count(*) from demo_functions cross join client_roles
    where has_function_privilege(role_name,oid,'EXECUTE')) as client_function_grants,
  (select count(*) from demo_functions where nspname = 'public' and not prosecdef
    and has_function_privilege('service_role',oid,'EXECUTE')) as service_invoker_rpcs,
  (select count(*) from demo_functions where proname in ('reset_demo','advance_clock')
    and has_function_privilege('service_role',oid,'EXECUTE')) as service_admin_grants,
  (select jsonb_agg(indexname order by indexname)
    from pg_indexes where schemaname in ('inventory','inventory_checkpoints')) as indexes;
