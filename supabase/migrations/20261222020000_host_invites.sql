-- SPDX-License-Identifier: AGPL-3.0-or-later
-- The host's welcome (Dec 21, 2026; Luis: "let's do it automatically with an email template with the logo..
-- professional", then "Reveal link, no secrets" and "7 days"). Approving an application on /admin emails the host a
-- welcome with a link, never a secret: the link reveals the station's AIS-catcher line and the host's key once, on
-- aiswire.com/host/welcome, when the host presses its button.
--
-- 1. host_invites: one row per link sent. Only the link's SHA-256 is stored. The station's token and the key are not
--    made until the link is used: then the server gives the station a new token, issues the Host key, and marks the
--    link used, in one transaction, so nothing secret waits anywhere in the meantime. The country and the OFAC search
--    are recorded at approval, as for any key (aiswire/plans.py), and copied into the key. A new link for the same
--    application ends the earlier ones that are still unused.
-- 2. stations.token_hash: the server may now set it. A station approved from an application starts with a token
--    nobody was shown, so it can't post until its host has opened the link.
-- Safe to run twice.

create table if not exists public.host_invites (
  id              bigint generated always as identity primary key,
  application_id  bigint not null references public.host_applications (id),
  station_id      uuid not null references public.stations (id),
  token_hash      text not null unique check (token_hash ~ '^[0-9a-f]{64}$'),
  country         text not null check (country ~ '^[A-Z]{2}$'),
  screened_at     timestamptz not null,
  created_at      timestamptz not null default now(),
  expires_at      timestamptz not null,
  used_at         timestamptz,
  key_id          uuid references public.stream_keys (id),
  constraint host_invites_used check ((used_at is null) = (key_id is null))
);
create index if not exists host_invites_application on public.host_invites (application_id);

comment on table public.host_invites is
  'Welcome links sent to approved hosts: each reveals the station''s line and the Host key once, until it expires. '
  'Only the link''s SHA-256 is stored.';
comment on column public.host_invites.key_id is 'The Host key issued when the link was used.';

alter table public.host_invites enable row level security;
-- Supabase grants every new table in public to anon and authenticated by default: take it back.
revoke all on public.host_invites from public, anon, authenticated;

-- The server: /admin sends links; the welcome page's request uses one. Nothing deletes a row.
revoke all on public.host_invites from aiswire_server;
grant select on public.host_invites to aiswire_server;
grant insert (application_id, station_id, token_hash, country, screened_at, expires_at)
  on public.host_invites to aiswire_server;
grant update (expires_at, used_at, key_id) on public.host_invites to aiswire_server;
drop policy if exists host_invites_server_select on public.host_invites;
drop policy if exists host_invites_server_insert on public.host_invites;
drop policy if exists host_invites_server_update on public.host_invites;
create policy host_invites_server_select on public.host_invites for select to aiswire_server using (true);
create policy host_invites_server_insert on public.host_invites for insert to aiswire_server with check (true);
create policy host_invites_server_update on public.host_invites for update to aiswire_server
  using (true) with check (true);

grant update (token_hash) on public.stations to aiswire_server;
