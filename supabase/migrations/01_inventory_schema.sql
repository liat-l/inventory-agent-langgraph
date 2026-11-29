create schema inventory;
revoke all on schema inventory from public, anon, authenticated, service_role;
grant usage on schema inventory to service_role;

create table inventory.suppliers (
  supplier_id text primary key,
  name text not null,
  ordering_fee numeric(12,2) not null check (ordering_fee between 0 and 9999999999.99),
  shipping_fee numeric(12,2) not null check (shipping_fee between 0 and 9999999999.99),
  free_shipping_at numeric(12,2) not null check (free_shipping_at between 0 and 9999999999.99),
  minimum_merchandise numeric(12,2) not null check (minimum_merchandise between 0 and 9999999999.99)
);

create table inventory.products (
  sku text primary key,
  name text not null,
  unit_label text not null,
  daily_demand integer not null check (daily_demand >= 0),
  safety_stock integer not null check (safety_stock >= 0)
);

create table inventory.supplier_products (
  supplier_id text not null references inventory.suppliers,
  sku text not null references inventory.products,
  unit_price numeric(12,2) not null check (unit_price between 0 and 9999999999.99),
  lead_days integer not null check (lead_days > 0),
  pack integer not null check (pack > 0),
  moq integer not null check (moq > 0),
  primary key (supplier_id, sku)
);
create index supplier_products_sku_idx on inventory.supplier_products(sku);

create table inventory.price_breaks (
  supplier_id text not null,
  sku text not null,
  minimum_units integer not null check (minimum_units > 0),
  unit_price numeric(12,2) not null check (unit_price between 0 and 9999999999.99),
  primary key (supplier_id, sku, minimum_units),
  foreign key (supplier_id, sku) references inventory.supplier_products
);

create table inventory.stock (
  sku text primary key references inventory.products,
  on_hand integer not null check (on_hand >= 0)
);

create table inventory.sales_history (
  sku text not null references inventory.products,
  sold_on date not null,
  units integer not null check (units >= 0),
  annotation text,
  primary key (sku, sold_on)
);

create table inventory.supplier_messages (
  message_id integer primary key,
  scenario text not null check (scenario in ('disruption','anomaly','consolidation','budget','injection')),
  supplier_id text not null references inventory.suppliers,
  received_on date not null,
  body text not null
);
create index supplier_messages_supplier_idx on inventory.supplier_messages(supplier_id);

create table inventory.demo_state (
  singleton boolean primary key default true check (singleton),
  run_id uuid not null unique,
  scenario text not null check (scenario in ('disruption','anomaly','consolidation','budget','injection')),
  simulated_date date not null check (isfinite(simulated_date)),
  deadline date not null check (isfinite(deadline)),
  currency text not null check (currency = 'USD'),
  budget numeric(12,2) not null check (budget = 20000)
);

create table inventory.scenario_products (
  run_id uuid not null references inventory.demo_state(run_id),
  sku text not null references inventory.products,
  cumulative_cap integer not null check (cumulative_cap >= 0),
  primary key (run_id, sku)
);
create index scenario_products_sku_idx on inventory.scenario_products(sku);

create table inventory.purchase_orders (
  order_id uuid primary key default gen_random_uuid(),
  run_id uuid not null references inventory.demo_state(run_id),
  supplier_id text not null references inventory.suppliers,
  idempotency_key uuid not null,
  request_lines jsonb not null,
  drafted_on date not null,
  merchandise numeric(12,2) not null check (merchandise between 0 and 9999999999.99),
  ordering_fee numeric(12,2) not null check (ordering_fee between 0 and 9999999999.99),
  shipping_fee numeric(12,2) not null check (shipping_fee between 0 and 9999999999.99),
  total numeric(12,2) generated always as (merchandise + ordering_fee + shipping_fee) stored,
  lead_days integer not null check (lead_days > 0),
  sent_on date,
  due_on date,
  received_on date,
  unique (run_id, idempotency_key),
  unique (order_id, supplier_id),
  check ((sent_on is null) = (due_on is null)),
  check (sent_on is null or (sent_on >= drafted_on and due_on = sent_on + lead_days)),
  check (received_on is null or (due_on is not null and received_on >= due_on))
);
create index purchase_orders_supplier_idx on inventory.purchase_orders(supplier_id);
create index purchase_orders_due_idx on inventory.purchase_orders(run_id, due_on)
  where sent_on is not null and received_on is null;

create table inventory.po_lines (
  order_id uuid not null,
  supplier_id text not null,
  sku text not null,
  units integer not null check (units > 0),
  unit_price numeric(12,2) not null check (unit_price between 0 and 9999999999.99),
  primary key (order_id, sku),
  foreign key (order_id, supplier_id) references inventory.purchase_orders(order_id, supplier_id),
  foreign key (supplier_id, sku) references inventory.supplier_products
);
create index po_lines_supplier_sku_idx on inventory.po_lines(supplier_id, sku);
create index po_lines_sku_idx on inventory.po_lines(sku);

create table inventory.agent_decisions (
  decision_id uuid primary key default gen_random_uuid(),
  run_id uuid not null references inventory.demo_state(run_id),
  decided_on date not null,
  rationale text not null check (length(btrim(rationale)) between 1 and 4000)
);
create index agent_decisions_run_idx on inventory.agent_decisions(run_id);

do $$
declare
  relation record;
begin
  for relation in select tablename from pg_tables where schemaname = 'inventory' loop
    execute format('alter table inventory.%I enable row level security', relation.tablename);
    execute format('revoke all on table inventory.%I from public, anon, authenticated, service_role',
                   relation.tablename);
  end loop;
end;
$$;

grant select on all tables in schema inventory to service_role;
grant update (singleton) on inventory.demo_state to service_role;
grant insert on inventory.purchase_orders, inventory.po_lines, inventory.agent_decisions to service_role;
grant update (sent_on, due_on, received_on) on inventory.purchase_orders to service_role;
grant update (on_hand) on inventory.stock to service_role;
