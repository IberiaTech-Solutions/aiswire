-- SPDX-License-Identifier: AGPL-3.0-or-later
-- The key form asks for a website or project, if any (Luis, Dec 21, 2026): a company site on a request marked
-- personal is easy to see before a key is issued, and it is in writing. Optional, so the column allows none.

alter table public.waitlist add column if not exists project text
  check (project is null or (project = btrim(project) and length(project) between 1 and 200));

-- The public form may send it: one more column, still insert only.
grant insert (project) on public.waitlist to anon;
