/* TruthLens AI: analysis history for each user.
   Run this in Supabase: SQL Editor, New query, paste this file, Run. Running it again is safe and
   adds anything that is missing, so run it again after updating TruthLens.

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


/* Profile photos. A public bucket, so the pictures can be shown in the page, but every user may only
   add, replace or remove files inside the folder named after their own user id. */

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('avatars', 'avatars', true, 1048576, array['image/jpeg'])
on conflict (id) do update
  set public = excluded.public, file_size_limit = excluded.file_size_limit, allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists "Users read their own avatar" on storage.objects;
create policy "Users read their own avatar" on storage.objects
  for select to authenticated
  using (bucket_id = 'avatars' and (storage.foldername(name))[1] = (select auth.uid())::text);

drop policy if exists "Users upload their own avatar" on storage.objects;
create policy "Users upload their own avatar" on storage.objects
  for insert to authenticated
  with check (bucket_id = 'avatars' and (storage.foldername(name))[1] = (select auth.uid())::text);

drop policy if exists "Users replace their own avatar" on storage.objects;
create policy "Users replace their own avatar" on storage.objects
  for update to authenticated
  using (bucket_id = 'avatars' and (storage.foldername(name))[1] = (select auth.uid())::text)
  with check (bucket_id = 'avatars' and (storage.foldername(name))[1] = (select auth.uid())::text);

drop policy if exists "Users remove their own avatar" on storage.objects;
create policy "Users remove their own avatar" on storage.objects
  for delete to authenticated
  using (bucket_id = 'avatars' and (storage.foldername(name))[1] = (select auth.uid())::text);


/* Delete my account. Runs with the rights of its owner so it can remove the caller from auth.users,
   but it only ever deletes the user who calls it. Their history goes with it (on delete cascade). */

create or replace function public.delete_my_account()
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if auth.uid() is null then
    raise exception 'Not logged in';
  end if;
  delete from auth.users where id = auth.uid();
end;
$$;

revoke all on function public.delete_my_account() from public, anon;
grant execute on function public.delete_my_account() to authenticated;
