alter table inventory.sales_history
  add column simulated_run_id uuid,
  add column unmet_units integer not null default 0 check (unmet_units >= 0);

create function inventory.advance_clock_to(p_run_id uuid, p_target date)
returns date
language plpgsql security invoker set search_path = ''
as $$
declare
  state inventory.demo_state;
  sale_day date;
begin
  state := inventory.lock_run(p_run_id);
  if p_target is null or not pg_catalog.isfinite(p_target) or p_target < state.simulated_date
      or p_target - state.simulated_date > 366 then
    raise exception 'Select a destination within the next 366 days' using errcode = '22023';
  end if;
  if p_target = state.simulated_date then
    return p_target;
  end if;
  sale_day := state.simulated_date;
  while sale_day < p_target loop
    perform public.inventory_receive_due(p_run_id);
    with demand as (
      select p.sku, s.on_hand,
        case when p.sku = 'PAPER' then
          -- The extension's explicitly specified paper schedule differs from the historical fixture.
          (array[20,22,20,20,22,24,12])[extract(dow from sale_day)::integer + 1]
        else greatest(0, p.daily_demand +
          (array[-2,1,0,0,0,2,-1])[extract(dow from sale_day)::integer + 1]) end as requested
      from inventory.products p join inventory.stock s using (sku)
    ), recorded as (
      insert into inventory.sales_history(sku, sold_on, units, simulated_run_id, unmet_units)
      select sku, sale_day, least(on_hand, requested), p_run_id, greatest(0, requested - on_hand)
      from demand
      returning sku, units
    )
    update inventory.stock s set on_hand = s.on_hand - r.units from recorded r where s.sku = r.sku;
    sale_day := sale_day + 1;
    update inventory.demo_state set simulated_date = sale_day where singleton;
  end loop;
  perform public.inventory_receive_due(p_run_id);
  return p_target;
end;
$$;

create or replace function inventory.advance_clock(p_run_id uuid, p_days integer)
returns date
language plpgsql security invoker set search_path = ''
as $$
declare
  state inventory.demo_state;
begin
  if p_days is null or p_days not between 1 and 366 then
    raise exception 'Clock advance must be 1 to 366 days' using errcode = '22023';
  end if;
  state := inventory.lock_run(p_run_id);
  return inventory.advance_clock_to(p_run_id, state.simulated_date + p_days);
end;
$$;

revoke all on function inventory.advance_clock_to(uuid,date)
  from public, anon, authenticated, service_role;
