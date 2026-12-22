-- SPDX-License-Identifier: AGPL-3.0-or-later
-- AISWire's own station program (Dec 21, 2026: Five Blasts' host program split off; "each platform should do their
-- own thing and not confuse people"). A host applies at aiswire.com/host under AISWire's station host terms
-- (aiswire.com/host/terms); the sign-up's answers land here, and /admin approves them.
--
-- 1. host_applications: written by the public sign-up with the project's publishable key, insert only, read by
--    nobody but the server. Each row records who applied, the station (its harbor and town are public once it
--    streams; where the antenna is stays private), the terms version accepted and the two answers: the stream use,
--    which the sign-up requires, and the range on the station's page, its own tick, never ticked in advance.
-- 2. station_acceptances.application_id: an acceptance recorded from an application names it, so /admin's approval
--    copies nothing by hand and the record shows where each acceptance came from. The gating is unchanged
--    (aiswire/db.py, STREAMS and RANGE: the latest acceptance per station counts).
-- Safe to run twice.

create table if not exists public.host_applications (
  id             bigint generated always as identity primary key,
  created_at     timestamptz not null default now(),
  name           text not null check (name = btrim(name) and length(name) between 1 and 120),
  email          text not null check (email = lower(btrim(email)) and length(email) between 3 and 254
                                      and email like '%_@_%._%'),
  station_name   text check (station_name is null or (station_name = btrim(station_name)
                                                       and length(station_name) between 1 and 80)),
  harbor         text not null check (harbor = btrim(harbor) and length(harbor) between 1 and 120),
  town           text not null check (town = btrim(town) and length(town) between 1 and 120),
  location       text check (location is null or (location = btrim(location) and length(location) between 1 and 200)),
  equipment      text check (equipment is null or (equipment = btrim(equipment) and length(equipment) between 1 and 200)),
  terms_version  text not null check (terms_version = btrim(terms_version) and length(terms_version) between 1 and 20),
  stream_use     boolean not null check (stream_use),
  range_shown    boolean not null default false
);
comment on table public.host_applications is
  'Applications to host an AISWire station, from aiswire.com/host. Insert only from the sign-up; /admin reads them.';
comment on column public.host_applications.location is
  'Where the antenna is, as the host gave it. Private: never published; the operator sets the station''s point from it.';

alter table public.host_applications enable row level security;
-- Supabase grants every new table in public to anon and authenticated by default: take it back.
revoke all on public.host_applications from public, anon, authenticated;

-- The public sign-up: insert these columns, nothing else, and read nothing.
grant insert (name, email, station_name, harbor, town, location, equipment, terms_version, stream_use, range_shown)
  on public.host_applications to anon;
drop policy if exists host_applications_anon_insert on public.host_applications;
create policy host_applications_anon_insert on public.host_applications for insert to anon with check (true);

-- The server: /admin reads the applications; nothing updates or deletes one.
revoke all on public.host_applications from aiswire_server;
grant select on public.host_applications to aiswire_server;
drop policy if exists host_applications_server_select on public.host_applications;
create policy host_applications_server_select on public.host_applications for select to aiswire_server using (true);

alter table public.station_acceptances add column if not exists application_id bigint
  references public.host_applications (id);
grant insert (application_id) on public.station_acceptances to aiswire_server;
