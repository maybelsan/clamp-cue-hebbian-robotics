-- Apply after supabase/schema.sql in the private rehearsal cluster only.
-- Unscoped legacy events cannot authorize any action in this integration.
create table if not exists public.desk_rounds (
  id uuid primary key default gen_random_uuid(),
  started_at timestamptz not null default clock_timestamp(),
  ended_at timestamptz,
  pending uuid,
  last_zone text check (last_zone in ('ACTIVE','FAR','FORBIDDEN','UNKNOWN')),
  last_prop text,
  checked_at timestamptz
);
create unique index if not exists one_active_round on public.desk_rounds ((true)) where ended_at is null;

alter table public.safety_rules
  add column if not exists desk_round uuid references public.desk_rounds,
  add column if not exists code text,
  add column if not exists item text,
  add column if not exists max_uses integer,
  add column if not exists due_at timestamptz,
  add column if not exists expires_at timestamptz,
  add column if not exists cooldown_seconds integer;
create unique index if not exists rule_per_round on public.safety_rules(desk_round,code);

alter table public.episodic_memory
  add column if not exists desk_round uuid references public.desk_rounds,
  add column if not exists request_id uuid,
  add column if not exists source text,
  add column if not exists refers_to uuid,
  add column if not exists request_body jsonb;
create unique index if not exists unique_request on public.episodic_memory(request_id);
create unique index if not exists single_use on public.episodic_memory(desk_round,item_name)
  where action = 'confirmed';
create index if not exists history_by_round on public.episodic_memory(desk_round,created_at desc);

alter table public.audit_logs
  add column if not exists desk_round uuid references public.desk_rounds,
  add column if not exists event_id uuid references public.episodic_memory,
  add column if not exists phase text,
  add column if not exists actor text,
  add column if not exists evidence jsonb;
create unique index if not exists unique_stage on public.audit_logs(event_id,phase);
create index if not exists decisions_by_round on public.audit_logs(desk_round,created_at desc);
alter table public.episodic_memory enable row level security;
alter table public.safety_rules enable row level security;
alter table public.audit_logs enable row level security;
alter table public.desk_rounds enable row level security;
revoke all on public.episodic_memory,public.safety_rules,public.audit_logs,public.desk_rounds from public;

-- Local database roles. Only the server role is allowed through RLS.
do $$
begin
  if not exists(select 1 from pg_roles where rolname='desk_runtime') then
    create role desk_runtime login;
  end if;
  if not exists(select 1 from pg_roles where rolname='desk_reader') then
    create role desk_reader;
  end if;
end $$;
grant select, insert on public.audit_logs,public.episodic_memory to desk_runtime;
grant select, insert, update on public.desk_rounds,public.safety_rules to desk_runtime;
do $$
declare rel text;
begin
  foreach rel in array array['desk_rounds','safety_rules','episodic_memory','audit_logs'] loop
    if not exists(select from pg_policies where schemaname='public' and tablename=rel and policyname='local_desk') then
      execute format('create policy local_desk on public.%I to desk_runtime using(true) with check(true)',rel);
    end if;
  end loop;
end $$;
