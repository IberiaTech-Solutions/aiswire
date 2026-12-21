-- SPDX-License-Identifier: AGPL-3.0-or-later
-- The checks on each station's page (Dec 21, 2026, Luis: "start building the data-quality rules"; BUILD.md): per UTC
-- hour, how many of the station's messages the rules looked at, and how many they left out as lines that can't be
-- right (docs/SUPPRESSION.md, rule 2): an MMSI no format allows (bad_mmsi) and a position that jumped (jumps).
-- Government and Navy vessels' messages are not among those checked, so nothing here moves with them. Written by the
-- server with the hour's ships, once a minute. Safe to run twice.

alter table public.station_hours add column if not exists checked  integer not null default 0 check (checked >= 0);
alter table public.station_hours add column if not exists bad_mmsi integer not null default 0 check (bad_mmsi >= 0);
alter table public.station_hours add column if not exists jumps    integer not null default 0 check (jumps >= 0);
alter table public.station_hours drop constraint if exists station_hours_checks_within;
alter table public.station_hours add constraint station_hours_checks_within check (bad_mmsi + jumps <= checked);

grant insert (checked, bad_mmsi, jumps), update (checked, bad_mmsi, jumps) on public.station_hours to aiswire_server;
