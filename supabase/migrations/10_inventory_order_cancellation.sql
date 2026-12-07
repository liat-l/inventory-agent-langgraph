alter table inventory.purchase_orders
  add column cancelled_on date,
  add column cancellation_reason text,
  add constraint purchase_orders_cancelled_consistency check (
    (cancelled_on is null and cancellation_reason is null)
    or (cancelled_on is not null and cancellation_reason is not null
        and sent_on is not null and received_on is null and cancelled_on >= sent_on
        and length(btrim(cancellation_reason)) between 1 and 1000)
  );

-- Retain a complete cancellation record after an operator resets the active demo.
create table inventory.order_cancellation_audit (
  order_id uuid primary key,
  run_id uuid not null,
  supplier_id text not null,
  cancelled_on date not null,
  reason text not null,
  released_budget numeric(12,2) not null check (released_budget >= 0),
  order_snapshot jsonb not null,
  lines jsonb not null
);
alter table inventory.order_cancellation_audit enable row level security;
revoke all on inventory.order_cancellation_audit from public, anon, authenticated, service_role;
grant insert on inventory.order_cancellation_audit to service_role;
grant update (cancelled_on, cancellation_reason) on inventory.purchase_orders to service_role;

create function public.inventory_cancel_order(p_run_id uuid, p_order_id uuid, p_reason text)
returns jsonb
language plpgsql security invoker set search_path = ''
as $$
declare
  state inventory.demo_state;
  po inventory.purchase_orders;
  remaining_before numeric;
  released numeric := 0;
begin
  state := inventory.lock_run(p_run_id);
  if p_reason is null or length(btrim(p_reason)) not between 1 and 1000 then
    raise exception 'A cancellation reason of 1 to 1000 characters is required' using errcode = '22023';
  end if;
  select * into po from inventory.purchase_orders
    where run_id = p_run_id and order_id = p_order_id;
  if not found then
    raise exception 'Unknown order for this run' using errcode = '22023';
  end if;
  if po.received_on is not null or po.sent_on is null then
    raise exception 'Only sent, unreceived orders can be cancelled' using errcode = '22023';
  end if;
  select state.budget - coalesce(sum(o.total), 0) into remaining_before
    from inventory.purchase_orders o where o.run_id = p_run_id and o.cancelled_on is null;
  if po.cancelled_on is null then
    update inventory.purchase_orders set cancelled_on = state.simulated_date, cancellation_reason = btrim(p_reason)
      where order_id = p_order_id returning * into po;
    released := po.total;
    insert into inventory.order_cancellation_audit
      (order_id, run_id, supplier_id, cancelled_on, reason, released_budget, order_snapshot, lines)
    values (po.order_id, po.run_id, po.supplier_id, po.cancelled_on, po.cancellation_reason, released, to_jsonb(po),
            (select jsonb_agg(to_jsonb(l) order by l.sku) from inventory.po_lines l where l.order_id = p_order_id));
    insert into inventory.agent_decisions(run_id, decided_on, rationale)
    values (p_run_id, state.simulated_date, format('Cancelled order %s. %s', po.order_id, po.cancellation_reason));
  end if;
  return jsonb_build_object(
    'order_id', po.order_id, 'supplier_id', po.supplier_id, 'status', 'cancelled',
    'reason', po.cancellation_reason, 'cancelled_on', po.cancelled_on,
    'released_budget', released, 'remaining_budget_before', remaining_before,
    'remaining_budget', remaining_before + released
  );
end;
$$;
revoke all on function public.inventory_cancel_order(uuid,uuid,text)
  from public, anon, authenticated, service_role;
grant execute on function public.inventory_cancel_order(uuid,uuid,text) to service_role;

create or replace function public.inventory_snapshot()
returns jsonb
language sql stable security invoker set search_path = ''
as $$
  select jsonb_build_object(
    'run_id', d.run_id, 'scenario', d.scenario, 'simulated_date', d.simulated_date,
    'deadline', d.deadline, 'currency', d.currency, 'budget', d.budget,
    'remaining_budget', d.budget - coalesce(
      (select sum(o.total) from inventory.purchase_orders o where o.run_id = d.run_id and o.cancelled_on is null),0),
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
               sum(l.units) filter (where o.sent_on is not null and o.received_on is null
                 and o.cancelled_on is null) as inbound_units
        from inventory.po_lines l join inventory.purchase_orders o using (order_id)
        where l.sku = p.sku and o.run_id = d.run_id
      ) booked
      where a.run_id = d.run_id
    ),
    'supplier_messages', coalesce((
      select jsonb_agg(jsonb_build_object('supplier_id', m.supplier_id, 'received_on', m.received_on,
                                        'untrusted_body', m.body,
                                        'message_id', m.message_id, 'kind', m.kind,
                                        'reported_sku', m.reported_sku, 'reported_lead_days', m.reported_lead_days) order by m.message_id)
      from inventory.supplier_messages m
      where m.scenario = d.scenario and m.received_on <= d.simulated_date
        and (m.simulated_run_id is null or m.simulated_run_id = d.run_id)
    ), '[]'::jsonb)
  ) from inventory.demo_state d where d.singleton;
$$;

create or replace function public.inventory_create_draft(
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
    select sum(o.total) from inventory.purchase_orders o where o.run_id = p_run_id and o.cancelled_on is null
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

create or replace function public.inventory_send_order(p_run_id uuid, p_order_id uuid)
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
  if po.cancelled_on is not null then
    raise exception 'A cancelled order cannot be sent' using errcode = '22023';
  end if;
  if po.sent_on is null then
    update inventory.purchase_orders set
      sent_on = state.simulated_date, due_on = state.simulated_date + po.lead_days
    where order_id = p_order_id returning * into po;
  end if;
  return to_jsonb(po) - 'request_lines';
end;
$$;

create or replace function public.inventory_receive_due(p_run_id uuid)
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
      and o.cancelled_on is null and o.due_on <= state.simulated_date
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

create or replace function public.inventory_scheduled_receipts(p_run_id uuid, p_sku text)
returns table(due_on date, units integer)
language sql stable security invoker set search_path = ''
as $$
  select o.due_on, l.units
  from inventory.purchase_orders o
  join inventory.po_lines l using (order_id)
  join inventory.scenario_products a on a.run_id = o.run_id and a.sku = l.sku
  where o.run_id = p_run_id and l.sku = p_sku
    and o.sent_on is not null and o.received_on is null and o.cancelled_on is null
  order by o.due_on, o.order_id;
$$;

create or replace function public.inventory_existing_orders(p_run_id uuid)
returns table (
  order_id uuid,
  supplier_id text,
  idempotency_key uuid,
  status text,
  total numeric,
  due_on date,
  lines jsonb
)
language sql stable security invoker set search_path = ''
as $$
  select o.order_id, o.supplier_id, o.idempotency_key,
         case when o.cancelled_on is not null then 'cancelled'
              when o.received_on is not null then 'received'
              when o.sent_on is not null then 'sent' else 'draft' end,
         o.total, o.due_on,
         (select jsonb_agg(jsonb_build_object('sku', l.sku, 'units', l.units) order by l.sku)
          from inventory.po_lines l where l.order_id = o.order_id)
  from inventory.purchase_orders o
  where o.run_id = p_run_id
  order by o.drafted_on, o.order_id;
$$;
