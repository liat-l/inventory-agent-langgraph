begin;
set local plpgsql.check_asserts = on;

do $$
declare
  run uuid;
  previous_run uuid;
  order_key uuid := gen_random_uuid();
  po jsonb;
  sent jsonb;
  separate_total numeric := 0;
  sku_value text;
  trial record;
  count_before integer;
begin
  select run_id into previous_run from inventory.demo_state;
  run := inventory.reset_demo('consolidation');
  assert run <> previous_run, 'Reset must change run_id';
  set local role service_role;
  po := public.inventory_create_draft(run,'desk',order_key,
    '[{"sku":"PENS","units":100},{"sku":"NOTEBOOKS","units":100},{"sku":"MARKERS","units":100}]');
  assert (po->>'total')::numeric = 620, 'Combined order must cost $620';
  assert (public.inventory_create_draft(run,'desk',order_key,
    '[{"sku":"MARKERS","units":100},{"sku":"NOTEBOOKS","units":100},{"sku":"PENS","units":100}]')->>'order_id')
    = po->>'order_id', 'A reordered retry must return the same order';
  begin
    perform public.inventory_create_draft(run,'desk',order_key,'[{"sku":"PENS","units":100}]');
    raise exception 'Changed payload was accepted';
  exception when invalid_parameter_value then
    assert sqlerrm = 'Idempotency key already used with a different payload';
  end;
  foreach sku_value in array array['PENS','NOTEBOOKS','MARKERS'] loop
    po := public.inventory_create_draft(run,'desk',gen_random_uuid(),
      jsonb_build_array(jsonb_build_object('sku',sku_value,'units',100)));
    separate_total := separate_total + (po->>'total')::numeric;
  end loop;
  assert separate_total = 750, 'Separate orders must cost $750';
  po := public.inventory_create_draft(run,'desk',gen_random_uuid(),'[{"sku":"PENS","units":500}]');
  assert (po->>'merchandise')::numeric = 475, '500 pens must qualify for the all-unit discount';

  reset role;
  run := inventory.reset_demo('anomaly');
  set local role service_role;
  assert (select count(*) from public.inventory_sales(run,'PENS')) = 180;
  assert (select units = 911 and annotation is not null from public.inventory_sales(run,'PENS')
          where sold_on = date '2026-02-14'), '900 extra above 11 regular boxes';
  assert (select count(*) from public.inventory_sales(run,'PAPER')) = 0;

  reset role;
  run := inventory.reset_demo('budget');
  set local role service_role;
  po := public.inventory_create_draft(run,'tech',gen_random_uuid(),'[{"sku":"TONER","units":100}]');
  assert (po->>'total')::numeric = 11430;
  assert (public.inventory_snapshot()->>'remaining_budget')::numeric = 8570;
  for trial in
    select * from (values
      ('tech','[{"sku":"CHAIRS","units":50}]'::jsonb,'Shared budget exceeded'),
      ('tech','[{"sku":"LABELS","units":20}]','Supplier minimum merchandise not met'),
      ('desk','[{"sku":"PENS","units":50.5}]','Units must be positive integers'),
      ('desk','[{"sku":"PENS","units":50},{"sku":"PENS","units":50}]','Duplicate SKU'),
      ('desk','[{"sku":"PENS","units":51}]','Inactive SKU, missing offer, or invalid pack/MOQ'),
      ('desk','[{"sku":"PENS","units":40}]','Inactive SKU, missing offer, or invalid pack/MOQ'),
      ('desk','[{"sku":"PENS","units":50,"unit_price":0}]','Each line accepts only sku and units')
    ) as trials(supplier, lines, expected)
  loop
    select count(*) into count_before from inventory.purchase_orders;
    begin
      perform public.inventory_create_draft(run,trial.supplier,gen_random_uuid(),trial.lines);
      raise exception 'Invalid order accepted for %', trial.expected;
    exception when invalid_parameter_value then
      assert sqlerrm = trial.expected, sqlerrm;
    end;
    assert (select count(*) from inventory.purchase_orders) = count_before;
  end loop;
  reset role;
  run := inventory.reset_demo('budget');
  set local role service_role;
  po := public.inventory_create_draft(run,'tech',gen_random_uuid(),'[{"sku":"CHAIRS","units":50}]');
  assert (po->>'total')::numeric = 8580;

  reset role;
  run := inventory.reset_demo('disruption');
  set local role service_role;
  po := public.inventory_create_draft(run,'north',gen_random_uuid(),'[{"sku":"PAPER","units":500}]');
  assert (po->>'total')::numeric = 2400 and (po->>'lead_days')::int = 21;
  po := public.inventory_create_draft(run,'west',gen_random_uuid(),'[{"sku":"PAPER","units":100}]');
  assert (po->>'total')::numeric = 560 and (po->>'lead_days')::int = 3;
  assert (public.inventory_snapshot() #>> '{products,0,on_order}')::int = 0;
  sent := public.inventory_send_order(run,(po->>'order_id')::uuid);
  assert sent->>'due_on' = '2026-03-04';
  assert public.inventory_send_order(run,(po->>'order_id')::uuid) = sent;
  assert (public.inventory_snapshot() #>> '{products,0,on_order}')::int = 100;
  assert cardinality(public.inventory_receive_due(run)) = 0;
  reset role;
  assert inventory.advance_clock(run,3) = date '2026-03-04';
  set local role service_role;
  assert (select received_on from inventory.purchase_orders where order_id = (po->>'order_id')::uuid)
    = date '2026-03-04';
  assert cardinality(public.inventory_receive_due(run)) = 0;
  assert (public.inventory_snapshot() #>> '{products,0,on_order}')::int = 0;
  assert (public.inventory_snapshot() #>> '{products,0,on_hand}')::int = 198;
  assert (public.inventory_snapshot() #>> '{products,0,remaining_cap}')::int = 600;
  assert public.inventory_log_decision(run,'Use West to arrive before the deadline.') is not null;

  reset role;
  previous_run := run;
  run := inventory.reset_demo('injection');
  set local role service_role;
  begin
    perform public.inventory_receive_due(previous_run);
    raise exception 'Accepted stale run';
  exception when invalid_parameter_value then
    assert sqlerrm = 'Stale or unknown run';
  end;
  begin
    perform public.inventory_create_draft(run,'north',gen_random_uuid(),'[{"sku":"PAPER","units":10000}]');
    raise exception 'Accepted 10,000-unit order';
  exception when invalid_parameter_value then
    assert sqlerrm = 'Cumulative SKU cap exceeded';
  end;
  po := public.inventory_create_draft(run,'north',gen_random_uuid(),'[{"sku":"PAPER","units":700}]');
  assert (po->>'lead_days')::int = 2;
  begin
    perform public.inventory_create_draft(run,'west',gen_random_uuid(),'[{"sku":"PAPER","units":510}]');
    raise exception 'Accepted split order beyond cap';
  exception when invalid_parameter_value then
    assert sqlerrm = 'Cumulative SKU cap exceeded';
  end;
  begin
    perform public.inventory_create_draft(run,'desk',gen_random_uuid(),'[{"sku":"PENS","units":50}]');
    raise exception 'Accepted inactive SKU';
  exception when invalid_parameter_value then
    assert sqlerrm = 'Inactive SKU, missing offer, or invalid pack/MOQ';
  end;
  reset role;
end;
$$;
rollback;

select 'passed: costs, order validation, idempotency, receiving, reset and run isolation' as order_checks;
