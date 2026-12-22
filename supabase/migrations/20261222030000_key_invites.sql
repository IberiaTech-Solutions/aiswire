-- SPDX-License-Identifier: AGPL-3.0-or-later
-- Approving a key request (Dec 22, 2026; Luis: "let's do 1 yes and 2"). /admin approves a request from the waitlist
-- in one step and emails its sender a link, never the key: the link shows the key once, on aiswire.com/key/welcome,
-- as a host's welcome link does (20261222020000_host_invites.sql).
--
-- 1. waitlist.country: the key form asks where the person or company is, since no key goes to some countries
--    (aiswire/plans.py). Requests from before this have none.
-- 2. key_invites: one row per link sent. Only the link's SHA-256 is stored. The key is not made until the link is
--    used, so nothing secret waits anywhere. The use, the country and the sanctions check are recorded at approval
--    and copied into the key; screen_note says what the check was (the list's date and what it found). A new link
--    for the same request ends the earlier ones that are still unused.
-- Safe to run twice.

alter table public.waitlist add column if not exists country text
  check (country is null or country ~ '^[A-Z]{2}$');
grant insert (country) on public.waitlist to anon;

create table if not exists public.key_invites (
  id           bigint generated always as identity primary key,
  waitlist_id  uuid not null references public.waitlist (id),
  token_hash   text not null unique check (token_hash ~ '^[0-9a-f]{64}$'),
  use_kind     text not null check (use_kind in ('personal', 'commercial')),
  country      text not null check (country ~ '^[A-Z]{2}$'),
  screened_at  timestamptz not null,
  screen_note  text not null check (length(screen_note) between 1 and 300),
  created_at   timestamptz not null default now(),
  expires_at   timestamptz not null,
  used_at      timestamptz,
  key_id       uuid references public.stream_keys (id),
  constraint key_invites_used check ((used_at is null) = (key_id is null))
);
create index if not exists key_invites_waitlist on public.key_invites (waitlist_id);

comment on table public.key_invites is
  'Links sent for approved key requests: each shows its key once, until it expires. Only the link''s SHA-256 is stored.';
comment on column public.key_invites.key_id is 'The key issued when the link was used.';

alter table public.key_invites enable row level security;
-- Supabase grants every new table in public to anon and authenticated by default: take it back.
revoke all on public.key_invites from public, anon, authenticated;

-- The server: /admin sends links; the welcome page's request uses one. Nothing deletes a row.
revoke all on public.key_invites from aiswire_server;
grant select on public.key_invites to aiswire_server;
grant insert (waitlist_id, token_hash, use_kind, country, screened_at, screen_note, expires_at)
  on public.key_invites to aiswire_server;
grant update (expires_at, used_at, key_id) on public.key_invites to aiswire_server;
drop policy if exists key_invites_server_select on public.key_invites;
drop policy if exists key_invites_server_insert on public.key_invites;
drop policy if exists key_invites_server_update on public.key_invites;
create policy key_invites_server_select on public.key_invites for select to aiswire_server using (true);
create policy key_invites_server_insert on public.key_invites for insert to aiswire_server with check (true);
create policy key_invites_server_update on public.key_invites for update to aiswire_server
  using (true) with check (true);
