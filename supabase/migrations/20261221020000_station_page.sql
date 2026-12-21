-- SPDX-License-Identifier: AGPL-3.0-or-later
-- The station page (Dec 20, 2026: "Page plus range", "About 2 km"): each station's own public page on aiswire.com,
-- read from the server's /stations/<slug>.json. Its uptime and messages come from station_minutes, which exists
-- already. This adds the station's point (private), its time zone, and two small tables the server writes once a
-- minute: ships heard per hour with how far they were, and ships heard per local day.
--
-- The point is set by the operator on /admin. It never leaves the server: the page gets a neighborhood about 2 km
-- across, snapped to a grid (aiswire/station_page.py), and distances.

alter table public.stations add column if not exists lat double precision check (lat between -90 and 90);
alter table public.stations add column if not exists lon double precision check (lon between -180 and 180);
alter table public.stations add column if not exists tz text not null default 'America/New_York'
  check (tz = btrim(tz) and length(tz) between 1 and 64);
alter table public.stations drop constraint if exists stations_point_whole;
alter table public.stations add constraint stations_point_whole check ((lat is null) = (lon is null));
comment on column public.stations.lat is
  'The station''s own point, set on /admin, used by the server for range. Never published: the page shows about 2 km.';

-- Ships heard per UTC hour, and how far: the farthest distance in each of 16 compass sectors (km) and each ship's
-- farthest distance that hour (km, no MMSI). placed: ships with a position. Written whole, once a minute.
create table if not exists public.station_hours (
  station_id  uuid not null references public.stations (id),
  hour        timestamptz not null check (extract(epoch from hour) % 3600 = 0),
  ships       integer not null check (ships >= 0),
  placed      integer not null default 0 check (placed >= 0),
  sectors     jsonb not null default '[]'::jsonb check (jsonb_typeof(sectors) = 'array'),
  distances   jsonb not null default '[]'::jsonb check (jsonb_typeof(distances) = 'array'),
  primary key (station_id, hour)
);

-- Ships heard per day, the station's own local day (its tz).
create table if not exists public.station_days (
  station_id  uuid not null references public.stations (id),
  day         date not null,
  ships       integer not null check (ships >= 0),
  primary key (station_id, day)
);

alter table public.station_hours enable row level security;
alter table public.station_days  enable row level security;

-- Supabase grants every new table in public to anon and authenticated by default: take it back from the two new
-- ones. The older tables keep what the first migrations set (the public form's insert into the waitlist).
revoke all on public.station_hours, public.station_days from public, anon, authenticated;
revoke all on public.station_hours, public.station_days from aiswire_server;

-- /admin sets a station's point and time zone.
grant update (lat, lon, tz) on public.stations to aiswire_server;
-- The counts: written whole (insert, or replace the hour or day already there).
grant select, insert (station_id, hour, ships, placed, sectors, distances), update (ships, placed, sectors, distances)
  on public.station_hours to aiswire_server;
grant select, insert (station_id, day, ships), update (ships) on public.station_days to aiswire_server;

drop policy if exists station_hours_server_select on public.station_hours;
drop policy if exists station_hours_server_insert on public.station_hours;
drop policy if exists station_hours_server_update on public.station_hours;
create policy station_hours_server_select on public.station_hours for select to aiswire_server using (true);
create policy station_hours_server_insert on public.station_hours for insert to aiswire_server with check (true);
create policy station_hours_server_update on public.station_hours for update to aiswire_server
  using (true) with check (true);

drop policy if exists station_days_server_select on public.station_days;
drop policy if exists station_days_server_insert on public.station_days;
drop policy if exists station_days_server_update on public.station_days;
create policy station_days_server_select on public.station_days for select to aiswire_server using (true);
create policy station_days_server_insert on public.station_days for insert to aiswire_server with check (true);
create policy station_days_server_update on public.station_days for update to aiswire_server
  using (true) with check (true);
