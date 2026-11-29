create function public.inventory_scheduled_receipts(p_run_id uuid, p_sku text)
returns table(due_on date, units integer)
language sql stable security invoker set search_path = ''
as $$
  select o.due_on, l.units
  from inventory.purchase_orders o
  join inventory.po_lines l using (order_id)
  join inventory.scenario_products a on a.run_id = o.run_id and a.sku = l.sku
  where o.run_id = p_run_id and l.sku = p_sku
    and o.sent_on is not null and o.received_on is null
  order by o.due_on, o.order_id;
$$;

revoke all on function public.inventory_scheduled_receipts(uuid,text)
  from public, anon, authenticated, service_role;
grant execute on function public.inventory_scheduled_receipts(uuid,text) to service_role;
