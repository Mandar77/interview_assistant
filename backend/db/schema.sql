-- Supabase schema for the platform document store.
-- Location: backend/db/schema.sql
--
-- Run once in the Supabase SQL editor before setting STORAGE_BACKEND=sql.
-- Safe to re-run: every statement is IF NOT EXISTS or CREATE OR REPLACE.
--
-- One table rather than one per collection, because db/repository.py defines a
-- document store: arbitrary dicts, no fixed schema, queried by equality on
-- whatever fields a caller passes. Per-collection tables would need a migration
-- each time a service adds a field, to end up with what jsonb already does.

create table if not exists public.documents (
    collection  text        not null,
    id          text        not null,
    doc         jsonb       not null,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    primary key (collection, id)
);

-- Every query filters on collection first, so this is the index that matters.
create index if not exists documents_collection_idx
    on public.documents (collection);

-- The hot lookups are by a field inside the document -- candidate_user_id,
-- org_id, assessment_id. A GIN index over the jsonb serves all of them without
-- naming each one, which matters because the set grows as services are added.
create index if not exists documents_doc_gin_idx
    on public.documents using gin (doc jsonb_path_ops);

-- Keep updated_at honest rather than trusting callers to set it.
create or replace function public.touch_updated_at()
returns trigger
language plpgsql
as $$
begin
    new.updated_at = now();
    return new;
end;
$$;

drop trigger if exists documents_touch_updated_at on public.documents;
create trigger documents_touch_updated_at
    before update on public.documents
    for each row execute function public.touch_updated_at();

-- ---------------------------------------------------------------------------
-- Row Level Security
-- ---------------------------------------------------------------------------
-- RLS is ENABLED with no permissive policy, which denies everything by default.
--
-- That is deliberate, and it is the opposite of how Supabase examples usually
-- read. This table is reached only by the backend, using the service_role key,
-- and service_role bypasses RLS. So:
--
--   * the backend keeps working, because it bypasses these rules;
--   * the anon/public key -- the one that would leak from a browser, a repo or
--     a screenshot -- can read nothing and write nothing.
--
-- Enabling RLS and writing no policy is therefore the strongest setting
-- available here, not an oversight. If a policy is ever added, it should be
-- for a specific authenticated path, never `using (true)`.
alter table public.documents enable row level security;

-- Sanity check after running this file:
--   select count(*) from public.documents;   -- 0 on a fresh table
