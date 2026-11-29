create function public.inventory_existing_orders(p_run_id uuid)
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
         case when o.received_on is not null then 'received'
              when o.sent_on is not null then 'sent' else 'draft' end,
         o.total, o.due_on,
         (select jsonb_agg(jsonb_build_object('sku', l.sku, 'units', l.units) order by l.sku)
          from inventory.po_lines l where l.order_id = o.order_id)
  from inventory.purchase_orders o
  where o.run_id = p_run_id
  order by o.drafted_on, o.order_id;
$$;

revoke all on function public.inventory_existing_orders(uuid)
  from public, anon, authenticated, service_role;
grant execute on function public.inventory_existing_orders(uuid) to service_role;
