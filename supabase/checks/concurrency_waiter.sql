begin;
set local role service_role;
do $$
begin
  for attempt in 1..60 loop
    if not exists (select 1 from pg_locks where locktype = 'advisory' and classid = 0
                  and objid = 864202603 and objsubid = 1 and granted) then
      perform pg_sleep(0.2);
    else
      perform set_config('lock_timeout', '1s', true);
      begin
        perform public.inventory_create_draft(run_id,'west',gen_random_uuid(),'[{"sku":"PAPER","units":700}]')
        from inventory.demo_state;
        raise exception 'Concurrent draft was not blocked';
      exception when lock_not_available then
        return;
      end;
    end if;
  end loop;
  raise exception 'Lock holder did not overlap';
end;
$$;
rollback;
select 'passed: concurrent draft waited on the run lock' as lock_waiter;
