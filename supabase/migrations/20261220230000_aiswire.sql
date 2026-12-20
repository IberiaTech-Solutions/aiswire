-- SPDX-License-Identifier: AGPL-3.0-or-later
-- AISWire's own database: the stations that post to the intake, the stream keys, their usage, and the waitlist.
-- Applied to AISWire's own Supabase project and nothing else (docs/DEPLOY.md). Safe to run twice.
--
-- Who can do what:
--   anon (the project's publishable key): INSERT into waitlist (email, port, plan, can_host). Nothing else, no reads.
--   authenticated: nothing.
--   aiswire_server (the stream server's login, NOLOGIN here; the operator gives it a password and LOGIN by hand,
--     docs/DEPLOY.md): reads and writes exactly what the server needs on these five tables, deletes nothing.
--     A key is revoked by setting revoked_at, never by deleting it.
-- Only hashes are stored: a station's token and a stream key are SHA-256 (hex), each shown once when issued.
-- tests/test_migration.py checks these grants, statically and against a real Postgres when one is reachable.

-- 1. Stations: each posts what it hears to POST /v1/station with its own token (docs/STATIONS.md).
create table if not exists public.stations (
  id            uuid primary key default gen_random_uuid(),
  name          text not null unique check (name = btrim(name) and length(name) between 1 and 80),
  area          text not null default '' check (area = btrim(area) and length(area) <= 120),
  token_hash    text not null unique check (token_hash ~ '^[0-9a-f]{64}$'),
  active        boolean not null default true,
  stream_on     boolean not null default false,
  created_at    timestamptz not null default now(),
  last_post_at  timestamptz
);
comment on table public.stations is
  'Receiving stations: the SHA-256 of each token, never the token. stream_on: its sentences go to the stream.';

-- 2. Each station's usage: good AIS sentences per UTC minute.
create table if not exists public.station_minutes (
  station_id  uuid not null references public.stations (id),
  minute      timestamptz not null check (extract(epoch from minute) % 60 = 0),
  messages    integer not null check (messages >= 0),
  primary key (station_id, minute)
);

-- 3. Stream keys: the SHA-256 of each key, never the key (docs/KEYS.md). Limits: null means none.
create table if not exists public.stream_keys (
  id                        uuid primary key default gen_random_uuid(),
  key_hash                  text not null unique check (key_hash ~ '^[0-9a-f]{64}$'),
  label                     text not null check (label = btrim(label) and length(label) between 1 and 80),
  email                     text check (email is null or (email = lower(btrim(email)) and length(email) between 3 and 254
                                                         and email like '%_@_%._%')),
  max_connections           integer not null default 2 check (max_connections between 1 and 100),
  per_ip_connections        integer check (per_ip_connections is null or per_ip_connections between 1 and 100),
  max_session_seconds       integer check (max_session_seconds is null or max_session_seconds between 60 and 86400),
  connects_per_ip_per_hour  integer check (connects_per_ip_per_hour is null
                                           or connects_per_ip_per_hour between 1 and 3600),
  demo                      boolean not null default false,
  created_at                timestamptz not null default now(),
  revoked_at                timestamptz,
  last_seen_at              timestamptz
);
comment on table public.stream_keys is
  'Stream keys, issued on the server''s /admin page: the SHA-256 of each key, never the key. Revoked = revoked_at set.';

-- 4. Each key's usage: connections opened and messages sent, per UTC hour.
create table if not exists public.key_usage (
  key_id       uuid not null references public.stream_keys (id),
  hour         timestamptz not null check (extract(epoch from hour) % 3600 = 0),
  connections  integer not null default 0 check (connections >= 0),
  messages     bigint not null default 0 check (messages >= 0),
  primary key (key_id, hour)
);

-- 5. The waitlist: written by the public waitlist form with the publishable key, insert only. An address is stored
--    lowercased and once; a repeat is refused by the unique email (HTTP 409 through the API), which the form reads as
--    the same quiet success as a first signup.
create table if not exists public.waitlist (
  id          uuid primary key default gen_random_uuid(),
  email       text not null unique check (email = lower(btrim(email)) and length(email) between 3 and 254
                                          and email like '%_@_%._%'),
  port        text not null check (port = btrim(port) and length(port) between 1 and 120),
  plan        text not null check (plan in ('personal', 'commercial', 'unsure')),
  can_host    boolean not null,
  created_at  timestamptz not null default now()
);

create index if not exists station_minutes_minute on public.station_minutes (minute);
create index if not exists key_usage_hour on public.key_usage (hour);

-- Row level security on every table; with no policy for a role, that role sees and changes nothing.
alter table public.stations        enable row level security;
alter table public.station_minutes enable row level security;
alter table public.stream_keys     enable row level security;
alter table public.key_usage       enable row level security;
alter table public.waitlist        enable row level security;

-- Supabase grants every new table in public to anon and authenticated by default: take it all back first.
revoke all on public.stations, public.station_minutes, public.stream_keys, public.key_usage, public.waitlist
  from public, anon, authenticated;

-- The public form: insert into the waitlist, these four columns, nothing else.
grant insert (email, port, plan, can_host) on public.waitlist to anon;
drop policy if exists waitlist_anon_insert on public.waitlist;
create policy waitlist_anon_insert on public.waitlist for insert to anon with check (true);

-- The stream server's role. NOLOGIN until the operator sets its password and LOGIN by hand (docs/DEPLOY.md).
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'aiswire_server') then
    create role aiswire_server nologin noinherit;
  end if;
end;
$$;
alter role aiswire_server connection limit 10;
alter role aiswire_server set statement_timeout = '15s';

revoke all on public.stations, public.station_minutes, public.stream_keys, public.key_usage, public.waitlist
  from aiswire_server;
grant usage on schema public to aiswire_server;

-- stations: the intake reads the list; /admin adds a station and turns it on or off; the intake marks its last post.
grant select on public.stations to aiswire_server;
grant insert (name, area, token_hash, active, stream_on) on public.stations to aiswire_server;
grant update (active, stream_on, last_post_at) on public.stations to aiswire_server;
-- station_minutes: minutes added up (insert, or add to the minute already there).
grant select, insert (station_id, minute, messages), update (messages) on public.station_minutes to aiswire_server;
-- stream_keys: the key check reads; /admin issues; revoke and last seen are updates.
grant select on public.stream_keys to aiswire_server;
grant insert (key_hash, label, email, max_connections, per_ip_connections, max_session_seconds,
              connects_per_ip_per_hour, demo) on public.stream_keys to aiswire_server;
grant update (revoked_at, last_seen_at) on public.stream_keys to aiswire_server;
-- key_usage: counts added up per hour.
grant select, insert (key_id, hour, connections, messages), update (connections, messages)
  on public.key_usage to aiswire_server;
-- waitlist: /admin reads it.
grant select on public.waitlist to aiswire_server;

drop policy if exists stations_server_select on public.stations;
drop policy if exists stations_server_insert on public.stations;
drop policy if exists stations_server_update on public.stations;
create policy stations_server_select on public.stations for select to aiswire_server using (true);
create policy stations_server_insert on public.stations for insert to aiswire_server with check (true);
create policy stations_server_update on public.stations for update to aiswire_server using (true) with check (true);

drop policy if exists station_minutes_server_select on public.station_minutes;
drop policy if exists station_minutes_server_insert on public.station_minutes;
drop policy if exists station_minutes_server_update on public.station_minutes;
create policy station_minutes_server_select on public.station_minutes for select to aiswire_server using (true);
create policy station_minutes_server_insert on public.station_minutes for insert to aiswire_server with check (true);
create policy station_minutes_server_update on public.station_minutes for update to aiswire_server
  using (true) with check (true);

drop policy if exists stream_keys_server_select on public.stream_keys;
drop policy if exists stream_keys_server_insert on public.stream_keys;
drop policy if exists stream_keys_server_update on public.stream_keys;
create policy stream_keys_server_select on public.stream_keys for select to aiswire_server using (true);
create policy stream_keys_server_insert on public.stream_keys for insert to aiswire_server with check (true);
create policy stream_keys_server_update on public.stream_keys for update to aiswire_server
  using (true) with check (true);

drop policy if exists key_usage_server_select on public.key_usage;
drop policy if exists key_usage_server_insert on public.key_usage;
drop policy if exists key_usage_server_update on public.key_usage;
create policy key_usage_server_select on public.key_usage for select to aiswire_server using (true);
create policy key_usage_server_insert on public.key_usage for insert to aiswire_server with check (true);
create policy key_usage_server_update on public.key_usage for update to aiswire_server using (true) with check (true);

drop policy if exists waitlist_server_select on public.waitlist;
create policy waitlist_server_select on public.waitlist for select to aiswire_server using (true);
