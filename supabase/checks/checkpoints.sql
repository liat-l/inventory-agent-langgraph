begin;
set local search_path = inventory_checkpoints, pg_catalog;
set local plpgsql.check_asserts = on;

do $$
declare
  sample_thread text := gen_random_uuid()::text;
begin
  assert (select array_agg(v order by v) from checkpoint_migrations)
    = array(select generate_series(0,9));
  insert into checkpoints(thread_id, checkpoint_id, checkpoint, metadata)
  values (sample_thread, 'fixture', '{"v":4}', '{"source":"test"}');
  insert into checkpoint_blobs(thread_id, channel, version, type, blob)
  values (sample_thread, 'messages', '1', 'empty', null);
  insert into checkpoint_writes(thread_id, checkpoint_id, task_id, task_path, idx, channel, type, blob)
  values (sample_thread, 'fixture', 'task', 'path', 0, 'messages', 'test', decode('01','hex'));
  assert (select checkpoint = '{"v":4}' and metadata = '{"source":"test"}'
    from checkpoints where thread_id = sample_thread and checkpoint_ns = '');
  assert (select blob is null from checkpoint_blobs where thread_id = sample_thread);
  assert (select task_path = 'path' and blob = decode('01','hex')
    from checkpoint_writes where thread_id = sample_thread);
end;
$$;
rollback;

select 'passed: checkpoint versions, checkpoint row, nullable blob and task write' as checkpoint_checks;
