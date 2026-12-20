-- Run this in Supabase SQL Editor for Gatekeep (Episodic Memory + Safety Audit)

create table if not exists episodic_memory (
  id uuid default gen_random_uuid() primary key,
  created_at timestamptz default now(),
  item_name text not null,
  action text not null,
  location_note text default 'ACTIVE',
  summary text not null
);

create table if not exists safety_rules (
  id uuid default gen_random_uuid() primary key,
  created_at timestamptz default now(),
  rule_text text not null,
  active boolean default true
);

create table if not exists audit_logs (
  id uuid default gen_random_uuid() primary key,
  created_at timestamptz default now(),
  verdict text not null,          -- ALLOW | BLOCK | INTERVENE
  proposed_action text not null,
  executed_action text not null,
  target_item text not null,
  reason text not null,
  latency_ms double precision default 0,
  tokens_saved_by_gate integer default 0
);

-- Enable Realtime in Supabase Dashboard -> Database -> Replication for:
-- episodic_memory, safety_rules, audit_logs
