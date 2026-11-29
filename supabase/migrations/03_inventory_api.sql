-- Internal helper. The lock is shared by all changes to a run.
create function inventory.lock_run(p_run_id uuid)
returns inventory.demo_state
language plpgsql security invoker set search_path = ''
as $$
declare
  state inventory.demo_state;
begin
  select * into state from inventory.demo_state where singleton for update;
  if not found or state.run_id is distinct from p_run_id then
    raise exception 'Stale or unknown run' using errcode = '22023';
  end if;
  return state;
end;
$$;

create function public.inventory_snapshot()
returns jsonb
language sql stable security invoker set search_path = ''
as $$
  select jsonb_build_object(
    'run_id', d.run_id, 'scenario', d.scenario, 'simulated_date', d.simulated_date,
    'deadline', d.deadline, 'currency', d.currency, 'budget', d.budget,
    'remaining_budget', d.budget - coalesce(
      (select sum(o.total) from inventory.purchase_orders o where o.run_id = d.run_id),0),
    'products', (
      select jsonb_agg(jsonb_build_object(
        'sku', p.sku, 'name', p.name, 'unit', p.unit_label, 'daily_demand', p.daily_demand,
        'safety_stock', p.safety_stock, 'on_hand', st.on_hand,
        'cumulative_cap', a.cumulative_cap,
        'remaining_cap', a.cumulative_cap - coalesce(booked.total_units,0),
        'on_order', coalesce(booked.inbound_units,0),
        'offers', (
          select jsonb_agg(jsonb_build_object(
            'supplier_id', s.supplier_id, 'supplier_name', s.name, 'unit_price', sp.unit_price,
            'master_lead_days', sp.lead_days,
            'effective_lead_days', case when d.scenario = 'disruption'
              and p.sku = 'PAPER' and s.supplier_id = 'north' then 21 else sp.lead_days end,
            'pack', sp.pack, 'moq', sp.moq, 'ordering_fee', s.ordering_fee,
            'shipping_fee', s.shipping_fee, 'free_shipping_at', s.free_shipping_at,
            'minimum_merchandise', s.minimum_merchandise,
            'price_breaks', coalesce((
              select jsonb_agg(jsonb_build_object('minimum_units', b.minimum_units,
                                                  'unit_price', b.unit_price) order by b.minimum_units)
              from inventory.price_breaks b where b.supplier_id = s.supplier_id and b.sku = p.sku
            ), '[]'::jsonb)
          ) order by s.supplier_id)
          from inventory.supplier_products sp join inventory.suppliers s using (supplier_id)
          where sp.sku = p.sku
        )
      ) order by p.sku)
      from inventory.scenario_products a
      join inventory.products p using (sku)
      join inventory.stock st using (sku)
      cross join lateral (
        select sum(l.units) as total_units,
               sum(l.units) filter (where o.sent_on is not null and o.received_on is null) as inbound_units
        from inventory.po_lines l join inventory.purchase_orders o using (order_id)
        where l.sku = p.sku and o.run_id = d.run_id
      ) booked
      where a.run_id = d.run_id
    ),
    'supplier_messages', coalesce((
      select jsonb_agg(jsonb_build_object('supplier_id', m.supplier_id, 'received_on', m.received_on,
                                        'untrusted_body', m.body) order by m.message_id)
      from inventory.supplier_messages m
      where m.scenario = d.scenario and m.received_on <= d.simulated_date
    ), '[]'::jsonb)
  ) from inventory.demo_state d where d.singleton;
$$;

create function public.inventory_sales(p_run_id uuid, p_sku text)
returns table(sold_on date, units integer, annotation text)
language sql stable security invoker set search_path = ''
as $$
  select h.sold_on, h.units, h.annotation
  from inventory.sales_history h
  join inventory.scenario_products a using (sku)
  where a.run_id = p_run_id and a.sku = p_sku
  order by h.sold_on;
$$;

create function public.inventory_create_draft(
  p_run_id uuid, p_supplier_id text, p_idempotency_key uuid, p_lines jsonb
)
returns jsonb
language plpgsql security invoker set search_path = ''
as $$
declare
  state inventory.demo_state;
  supplier inventory.suppliers;
  po inventory.purchase_orders;
  request_line jsonb;
  canonical_lines jsonb;
  quantity numeric;
  sized_lines integer;
  priced_lines jsonb;
  merchandise_total numeric;
  shipping_total numeric;
  effective_lead integer;
begin
  state := inventory.lock_run(p_run_id);
  if p_supplier_id is null or p_idempotency_key is null or jsonb_typeof(p_lines) is distinct from 'array' then
    raise exception 'Supplier, key and lines are required' using errcode = '22023';
  end if;
  sized_lines := jsonb_array_length(p_lines);
  if sized_lines not between 1 and 12 then
    raise exception 'Expected 1 to 12 lines' using errcode = '22023';
  end if;

  for request_line in select value from jsonb_array_elements(p_lines) loop
    if jsonb_typeof(request_line) <> 'object'
       or jsonb_typeof(request_line->'sku') is distinct from 'string'
       or jsonb_typeof(request_line->'units') is distinct from 'number' then
      raise exception 'Each line requires a SKU and numeric units' using errcode = '22023';
    end if;
    if (request_line - 'sku' - 'units') <> '{}'::jsonb then
      raise exception 'Each line accepts only sku and units' using errcode = '22023';
    end if;
    quantity := (request_line->>'units')::numeric;
    if quantity <> trunc(quantity) or quantity not between 1 and 2147483647 then
      raise exception 'Units must be positive integers' using errcode = '22023';
    end if;
  end loop;

  if (select count(distinct item->>'sku') from jsonb_array_elements(p_lines) as t(item)) <> sized_lines then
    raise exception 'Duplicate SKU' using errcode = '22023';
  end if;

  select jsonb_agg(jsonb_build_object('sku', item->>'sku', 'units', (item->>'units')::numeric::integer)
                   order by item->>'sku')
  into canonical_lines from jsonb_array_elements(p_lines) as t(item);
  select * into po from inventory.purchase_orders o
  where o.run_id = p_run_id and o.idempotency_key = p_idempotency_key;
  if found then
    if po.supplier_id <> p_supplier_id or po.request_lines <> canonical_lines then
      raise exception 'Idempotency key already used with a different payload' using errcode = '22023';
    end if;
    return to_jsonb(po) - 'request_lines';
  end if;

  select * into supplier from inventory.suppliers where supplier_id = p_supplier_id;
  if not found then
    raise exception 'Unknown supplier' using errcode = '22023';
  end if;

  if exists (
    select 1 from jsonb_to_recordset(canonical_lines) as r(sku text, units integer)
    left join inventory.scenario_products a on a.run_id = p_run_id and a.sku = r.sku
    left join inventory.supplier_products sp on sp.supplier_id = p_supplier_id and sp.sku = r.sku
    where a.sku is null or sp.sku is null or r.units < sp.moq or r.units % sp.pack <> 0
  ) then
    raise exception 'Inactive SKU, missing offer, or invalid pack/MOQ' using errcode = '22023';
  end if;

  if exists (
    select 1 from jsonb_to_recordset(canonical_lines) as r(sku text, units integer)
    join inventory.scenario_products a on a.run_id = p_run_id and a.sku = r.sku
    where r.units + coalesce((
      select sum(l.units) from inventory.po_lines l join inventory.purchase_orders o using (order_id)
      where o.run_id = p_run_id and l.sku = r.sku
    ),0) > a.cumulative_cap
  ) then
    raise exception 'Cumulative SKU cap exceeded' using errcode = '22023';
  end if;

  select jsonb_agg(jsonb_build_object('sku', r.sku, 'units', r.units, 'unit_price', prices.unit_price)),
         sum(r.units * prices.unit_price),
         max(case when state.scenario = 'disruption' and p_supplier_id = 'north' and r.sku = 'PAPER'
                  then 21 else sp.lead_days end)
  into priced_lines, merchandise_total, effective_lead
  from jsonb_to_recordset(canonical_lines) as r(sku text, units integer)
  join inventory.supplier_products sp on sp.supplier_id = p_supplier_id and sp.sku = r.sku
  cross join lateral (
    select coalesce((
      select b.unit_price from inventory.price_breaks b
      where b.supplier_id = p_supplier_id and b.sku = r.sku and b.minimum_units <= r.units
      order by b.minimum_units desc limit 1
    ), sp.unit_price) as unit_price
  ) prices;

  if merchandise_total < supplier.minimum_merchandise then
    raise exception 'Supplier minimum merchandise not met' using errcode = '22023';
  end if;
  shipping_total := case when merchandise_total < supplier.free_shipping_at then supplier.shipping_fee else 0 end;
  if merchandise_total + supplier.ordering_fee + shipping_total + coalesce((
    select sum(o.total) from inventory.purchase_orders o where o.run_id = p_run_id
  ),0) > state.budget then
    raise exception 'Shared budget exceeded' using errcode = '22023';
  end if;

  insert into inventory.purchase_orders (
    run_id, supplier_id, idempotency_key, request_lines, drafted_on,
    merchandise, ordering_fee, shipping_fee, lead_days
  ) values (
    p_run_id, p_supplier_id, p_idempotency_key, canonical_lines, state.simulated_date,
    merchandise_total, supplier.ordering_fee, shipping_total, effective_lead
  ) returning * into po;

  insert into inventory.po_lines (order_id, supplier_id, sku, units, unit_price)
  select po.order_id, p_supplier_id, sku, units, unit_price
  from jsonb_to_recordset(priced_lines) as r(sku text, units integer, unit_price numeric);

  return to_jsonb(po) - 'request_lines';
end;
$$;

create function public.inventory_send_order(p_run_id uuid, p_order_id uuid)
returns jsonb
language plpgsql security invoker set search_path = ''
as $$
declare
  state inventory.demo_state;
  po inventory.purchase_orders;
begin
  state := inventory.lock_run(p_run_id);
  select * into po from inventory.purchase_orders o where o.run_id = p_run_id and o.order_id = p_order_id;
  if not found then
    raise exception 'Unknown order for this run' using errcode = '22023';
  end if;
  if po.sent_on is null then
    update inventory.purchase_orders set
      sent_on = state.simulated_date, due_on = state.simulated_date + po.lead_days
    where order_id = p_order_id returning * into po;
  end if;
  return to_jsonb(po) - 'request_lines';
end;
$$;

create function public.inventory_receive_due(p_run_id uuid)
returns uuid[]
language plpgsql security invoker set search_path = ''
as $$
declare
  state inventory.demo_state;
  received_ids uuid[];
begin
  state := inventory.lock_run(p_run_id);
  with received as (
    update inventory.purchase_orders o set received_on = state.simulated_date
    where o.run_id = p_run_id and o.sent_on is not null and o.received_on is null
      and o.due_on <= state.simulated_date
    returning o.order_id
  ), totals as (
    select l.sku, sum(l.units) as units
    from inventory.po_lines l join received using (order_id) group by l.sku
  ), stocked as (
    update inventory.stock s set on_hand = s.on_hand + t.units from totals t
    where s.sku = t.sku returning s.sku
  )
  select coalesce(array_agg(r.order_id order by r.order_id), '{}'::uuid[]) into received_ids from received r;
  return received_ids;
end;
$$;

create function public.inventory_log_decision(p_run_id uuid, p_rationale text)
returns uuid
language plpgsql security invoker set search_path = ''
as $$
declare
  state inventory.demo_state;
  id uuid;
begin
  state := inventory.lock_run(p_run_id);
  insert into inventory.agent_decisions(run_id, decided_on, rationale)
  values (p_run_id, state.simulated_date, p_rationale) returning decision_id into id;
  return id;
end;
$$;

do $$
declare
  signature text;
begin
  foreach signature in array array[
    'inventory.lock_run(uuid)',
    'public.inventory_snapshot()',
    'public.inventory_sales(uuid,text)',
    'public.inventory_create_draft(uuid,text,uuid,jsonb)',
    'public.inventory_send_order(uuid,uuid)',
    'public.inventory_receive_due(uuid)',
    'public.inventory_log_decision(uuid,text)'
  ] loop
    execute 'revoke all on function ' || signature || ' from public, anon, authenticated, service_role';
    execute 'grant execute on function ' || signature || ' to service_role';
  end loop;
end;
$$;
