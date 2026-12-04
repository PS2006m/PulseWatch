-- Least-privilege grants and row-level security for the monitoring database. Idempotent.
-- Applied by db/provision.py after the roles exist. Three services, three roles:
--   monitors_svc : the user-facing API. Every query is restricted by RLS to the signed-in user's rows.
--   checker_svc  : the scheduler. Can write results; cannot read identity data (a different database) and
--                  cannot change what a site is called, its address or who owns it.
--   notifier_svc : delivers alerts. Can only touch the outbox and the "already announced" flag.
revoke all on schema public from public;
do $$ begin execute format('revoke all on database %I from public', current_database()); end $$;
do $$ begin execute format('grant connect on database %I to monitors_svc, checker_svc, notifier_svc', current_database()); end $$;

grant usage on schema public to monitors_svc, checker_svc, notifier_svc;
revoke all on all tables in schema public from monitors_svc, checker_svc, notifier_svc;
revoke all on all sequences in schema public from monitors_svc, checker_svc, notifier_svc;

-- ---- monitors_svc ----
grant select, insert, update, delete on monitors to monitors_svc;
grant select on checks, check_rollups to monitors_svc;
grant select on incidents to monitors_svc;
grant update (ended_at) on incidents to monitors_svc;          -- closing an incident when a site is paused
grant select on scheduler_state to monitors_svc;               -- for the public health endpoint
grant select, insert, delete on rate_events to monitors_svc;
grant select, delete on outbox to monitors_svc;                -- account erasure
grant usage on sequence rate_events_id_seq to monitors_svc;
grant execute on function global_monitor_count() to monitors_svc;

-- ---- checker_svc ----
grant select on monitors to checker_svc;
grant update (state, state_reason, state_since, last_checked_at, last_status_code, last_latency_ms, last_error,
              vet_attempts, next_vet_at, last_reputation_at, alerted_state, last_attempt_at, inconclusive_streak)
      on monitors to checker_svc;
grant select, insert, delete on checks to checker_svc;
grant select, insert on incidents to checker_svc;
grant update (ended_at) on incidents to checker_svc;
grant select, insert, update, delete on check_rollups to checker_svc;
grant select, insert, update on scheduler_state to checker_svc;
grant select, insert, delete on rate_events to checker_svc;
grant insert on outbox to checker_svc;
grant select (id) on outbox to checker_svc;                    -- INSERT ... RETURNING id
grant usage on sequence checks_id_seq, incidents_id_seq, rate_events_id_seq, outbox_id_seq to checker_svc;

-- ---- notifier_svc ----
grant select, delete on outbox to notifier_svc;
grant update (attempts, next_attempt_at, sent_at) on outbox to notifier_svc;
grant select (id, alerted_state) on monitors to notifier_svc;
grant update (alerted_state) on monitors to notifier_svc;

-- ---- row-level security ----
alter table monitors enable row level security;
alter table checks enable row level security;
alter table incidents enable row level security;
alter table check_rollups enable row level security;
alter table outbox enable row level security;

drop policy if exists p_user on monitors;
create policy p_user on monitors to monitors_svc
    using (user_id = current_setting('app.user_id', true))
    with check (user_id = current_setting('app.user_id', true));
drop policy if exists p_user on checks;
create policy p_user on checks to monitors_svc
    using (exists (select 1 from monitors m where m.id = checks.monitor_id));
drop policy if exists p_user on incidents;
create policy p_user on incidents to monitors_svc
    using (exists (select 1 from monitors m where m.id = incidents.monitor_id));
drop policy if exists p_user on check_rollups;
create policy p_user on check_rollups to monitors_svc
    using (exists (select 1 from monitors m where m.id = check_rollups.monitor_id));
drop policy if exists p_user on outbox;
create policy p_user on outbox to monitors_svc
    using (user_id = current_setting('app.user_id', true));

-- the scheduler and the notifier are system actors that must see every user's rows
drop policy if exists p_system on monitors;
create policy p_system on monitors to checker_svc, notifier_svc using (true) with check (true);
drop policy if exists p_system on checks;
create policy p_system on checks to checker_svc using (true) with check (true);
drop policy if exists p_system on incidents;
create policy p_system on incidents to checker_svc using (true) with check (true);
drop policy if exists p_system on check_rollups;
create policy p_system on check_rollups to checker_svc using (true) with check (true);
drop policy if exists p_system on outbox;
create policy p_system on outbox to checker_svc, notifier_svc using (true) with check (true);
