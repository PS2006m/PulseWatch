-- Least-privilege grants for the identity database. Idempotent. Applied by db/provision.py after the role exists.
revoke all on schema public from public;
do $$ begin execute format('revoke all on database %I from public', current_database()); end $$;
do $$ begin execute format('grant connect on database %I to identity_svc', current_database()); end $$;

grant usage on schema public to identity_svc;
revoke all on all tables in schema public from identity_svc;
grant select, insert, update, delete on users, login_tokens, sessions, rate_events to identity_svc;
grant usage, select on all sequences in schema public to identity_svc;
