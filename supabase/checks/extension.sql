-- Run as the project database operator. All fixture changes are rolled back.
do $$
declare
  run uuid;
  order_id uuid;
  cancellation jsonb;
  replay jsonb;
  report jsonb;
begin
  begin
    run := inventory.reset_demo_seeded('disruption', 45);
    set local role service_role;
    order_id := (public.inventory_create_draft(run, 'west', gen_random_uuid(),
                  '[{"sku":"PAPER","units":100}]') ->> 'order_id')::uuid;
    perform public.inventory_send_order(run, order_id);
    reset role;

    if inventory.advance_clock_to(run, date '2026-03-02') <> date '2026-03-02' then
      raise exception 'Clock failed';
    end if;
    if (select units from inventory.sales_history where simulated_run_id = run and sku = 'PAPER')
        is distinct from 20
      or (select reported_lead_days from inventory.supplier_messages where simulated_run_id = run)
        is distinct from 10 then
      raise exception 'Sales or seeded delay failed';
    end if;
    set local role service_role;
    cancellation := public.inventory_cancel_order(run, order_id, 'Verified West delay and insufficient coverage');
    replay := public.inventory_cancel_order(run, order_id, 'Replay');
    if (cancellation ->> 'released_budget')::numeric is distinct from 560
      or (replay ->> 'released_budget')::numeric is distinct from 0
      or (public.inventory_snapshot() ->> 'remaining_budget')::numeric is distinct from 20000
      or not exists (select 1 from public.inventory_existing_orders(run) where status = 'cancelled')
      or exists (select 1 from public.inventory_scheduled_receipts(run, 'PAPER')) then
      raise exception 'Cancellation, repeat, budget or projection failed';
    end if;
    reset role;
    perform inventory.advance_clock_to(run, date '2026-03-04');
    if (select on_hand from inventory.stock where sku = 'PAPER') is distinct from 98
      or not exists (select 1 from inventory.order_cancellation_audit a where a.run_id = run) then
      raise exception 'Cancelled receipt exclusion or audit failed';
    end if;
    report := jsonb_build_object('paper_sale', 20, 'reported_lead_days', 10, 'cancelled', true,
      'released_budget', 560, 'replay_released_budget', 0, 'remaining_budget', 20000,
      'march_4_paper_on_hand', 98, 'audit_present', true);
    raise exception 'Rollback verification fixture' using errcode = 'P0901';
  exception when sqlstate 'P0901' then
    if exists (select 1 from inventory.demo_state where run_id = run)
      or exists (select 1 from inventory.order_cancellation_audit a where a.run_id = run) then
      raise exception 'Verification fixture was not rolled back';
    end if;
    perform set_config('inventory.extension_check', report::text, false);
  end;
end;
$$;
select current_setting('inventory.extension_check', true)::jsonb as extension_check;
