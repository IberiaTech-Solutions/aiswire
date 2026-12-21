-- SPDX-License-Identifier: AGPL-3.0-or-later
-- Every key is tied to a name, an email and a port, so the January 31, 2027 conversion is a list (Dec 20, 2026: "Add
-- name to the forms and keys"). The forms send a name from now on; the waitlist's rows from before have none, so the
-- column allows none. A key issued from /admin carries the person's name and port; the demo key has neither.

alter table public.waitlist add column if not exists name text
  check (name is null or (name = btrim(name) and length(name) between 1 and 120));

alter table public.stream_keys add column if not exists name text
  check (name is null or (name = btrim(name) and length(name) between 1 and 120));
alter table public.stream_keys add column if not exists port text
  check (port is null or (port = btrim(port) and length(port) between 1 and 120));

-- The public form may also send the name: one more column, still insert only.
grant insert (name) on public.waitlist to anon;
-- /admin writes the name and port when it issues a key.
grant insert (name, port) on public.stream_keys to aiswire_server;
