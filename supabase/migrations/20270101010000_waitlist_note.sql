-- SPDX-License-Identifier: AGPL-3.0-or-later
-- The operator's note on a key request (Jan 1, 2027; Luis: "maybe we should add a record here so we remember"): what was
-- written to the person and what was promised, kept with the request on /admin. The public form can't set it. Safe to
-- run twice.

alter table public.waitlist add column if not exists note text check (length(note) between 1 and 1000);
alter table public.waitlist add column if not exists noted_at timestamptz;
comment on column public.waitlist.note is 'The operator''s own note, from /admin; null: none.';
comment on column public.waitlist.noted_at is 'When the note was last saved.';

grant update (note, noted_at) on public.waitlist to aiswire_server;
drop policy if exists waitlist_server_update on public.waitlist;
create policy waitlist_server_update on public.waitlist for update to aiswire_server using (true) with check (true);
