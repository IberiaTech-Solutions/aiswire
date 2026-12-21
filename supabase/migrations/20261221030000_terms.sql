-- SPDX-License-Identifier: AGPL-3.0-or-later
-- The published terms (Dec 20, 2026, the operator's decision to launch without counsel review; BUILD.md).
--
-- 1. Each key records the AISWire terms version it was issued under (the interim notice shown at issue names it) and
--    when. Keys issued before this migration carry none.
-- 2. Each station's acceptances of the host licence (the station host terms), one row per acceptance or later
--    switch, never updated or deleted. The stream use is ticked or not in each row; the latest row is the one that
--    counts. The server streams a station's messages only when its stream is switched on AND its latest acceptance
--    has the stream use ticked (aiswire/db.py, STREAMS), so no host's messages enter the stream without one.
--    The range tick (the host licence's "What is shown publicly", the operator's fix round, Dec 20, 2026) is its own
--    column in each row: a station's page shows how far it hears only when its latest row has it ticked
--    (aiswire/db.py, RANGE), even when /admin has set the station's point.
-- 3. Charleston 1 is the operator's own station, not a host's: its row records that, so its stream carries on.
-- Safe to run twice.

alter table public.stream_keys add column if not exists terms_version text
  check (terms_version is null or (terms_version = btrim(terms_version) and length(terms_version) between 1 and 20));
alter table public.stream_keys add column if not exists terms_accepted_at timestamptz;

create table if not exists public.station_acceptances (
  id             bigint generated always as identity primary key,
  station_id     uuid not null references public.stations (id),
  recorded_at    timestamptz not null default now(),
  accepted_at    timestamptz not null,
  accepted_by    text not null check (accepted_by = btrim(accepted_by) and length(accepted_by) between 1 and 120),
  email          text check (email is null or (email = lower(btrim(email)) and length(email) between 3 and 254
                                               and email like '%_@_%._%')),
  terms_version  text not null check (terms_version = btrim(terms_version) and length(terms_version) between 1 and 20),
  stream_use     boolean not null,
  range_shown    boolean not null default false
);
alter table public.station_acceptances add column if not exists range_shown boolean not null default false;
comment on table public.station_acceptances is
  'Each acceptance or switch of a station''s host licence, append only. The latest row per station counts.';

create index if not exists station_acceptances_station on public.station_acceptances (station_id, recorded_at desc, id desc);

alter table public.station_acceptances enable row level security;
-- Supabase grants every new table in public to anon and authenticated by default: take it back.
revoke all on public.station_acceptances from public, anon, authenticated;

-- The server: /admin records an acceptance and reads them; nothing updates or deletes one. A key's terms are written
-- when it is issued.
revoke all on public.station_acceptances from aiswire_server;
grant select, insert (station_id, accepted_at, accepted_by, email, terms_version, stream_use, range_shown)
  on public.station_acceptances to aiswire_server;
grant insert (terms_version, terms_accepted_at) on public.stream_keys to aiswire_server;

drop policy if exists station_acceptances_server_select on public.station_acceptances;
drop policy if exists station_acceptances_server_insert on public.station_acceptances;
create policy station_acceptances_server_select on public.station_acceptances for select to aiswire_server
  using (true);
create policy station_acceptances_server_insert on public.station_acceptances for insert to aiswire_server
  with check (true);

insert into public.station_acceptances (station_id, accepted_at, accepted_by, terms_version, stream_use, range_shown)
select s.id, now(), 'IberiaTech Solutions: the operator''s own station, no host', '2', true, true
  from public.stations s
 where s.name = 'Charleston 1'
   and not exists (select 1 from public.station_acceptances a where a.station_id = s.id);
