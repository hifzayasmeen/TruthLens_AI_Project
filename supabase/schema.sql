/* TruthLens AI: analysis history for each user.
   Run this once in Supabase: SQL Editor, New query, paste this file, Run. Running it again is safe.

   Row level security makes every row private to its owner. The server writes and reads rows with the
   logged in user's own access token, so Supabase itself refuses to show one user's history to anyone else.
   Deleting a user in Authentication also deletes their history. */

create table if not exists public.analyses (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null default auth.uid() references auth.users (id) on delete cascade,
  result_id   text not null,
  kind        text not null,
  name        text not null,
  verdict     text,
  level       text,
  fake        real,
  result      jsonb not null,
  created_at  timestamptz not null default now(),
  unique (user_id, result_id),
  constraint analyses_result_size check (pg_column_size(result) < 512000)
);

create index if not exists analyses_user_created on public.analyses (user_id, created_at desc);

alter table public.analyses enable row level security;

revoke all on public.analyses from anon, authenticated;
grant select, insert, delete on public.analyses to authenticated;

drop policy if exists "Users read their own history" on public.analyses;
create policy "Users read their own history" on public.analyses
  for select to authenticated using ((select auth.uid()) = user_id);

drop policy if exists "Users add to their own history" on public.analyses;
create policy "Users add to their own history" on public.analyses
  for insert to authenticated with check ((select auth.uid()) = user_id);

drop policy if exists "Users delete their own history" on public.analyses;
create policy "Users delete their own history" on public.analyses
  for delete to authenticated using ((select auth.uid()) = user_id);
