begin;
set local role service_role;
select public.inventory_create_draft(run_id,'west',gen_random_uuid(),'[{"sku":"PAPER","units":700}]')
from inventory.demo_state;
select pg_advisory_xact_lock(864202603);
select pg_sleep(12);
rollback;
select 'passed: first draft rolled back' as lock_holder;
