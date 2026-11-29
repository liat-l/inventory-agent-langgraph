-- Run before applying any migration. Stop if either demo schema or an intended RPC exists.
select nspname from pg_namespace where nspname in ('inventory', 'inventory_checkpoints');
select schemaname, tablename from pg_tables
where schemaname in ('public', 'inventory', 'inventory_checkpoints')
order by schemaname, tablename;
select p.oid::regprocedure as existing_rpc from pg_proc p join pg_namespace n on n.oid = p.pronamespace
where n.nspname = 'public' and p.proname in (
  'inventory_snapshot','inventory_sales','inventory_create_draft','inventory_send_order',
  'inventory_receive_due','inventory_log_decision'
);
