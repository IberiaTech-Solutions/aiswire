-- SPDX-License-Identifier: AGPL-3.0-or-later
-- One reminder before a commercial key's free period ends (Dec 22, 2026; aiswire/reminders.py). The time it was sent is
-- kept with the key, so nobody is reminded twice and the daily limit survives a restart. Safe to run twice.

alter table public.stream_keys add column if not exists reminded_at timestamptz;
comment on column public.stream_keys.reminded_at is
  'When the email about the end of the free period was sent; null: not sent.';
grant update (reminded_at) on public.stream_keys to aiswire_server;
