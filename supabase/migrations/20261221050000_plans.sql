-- SPDX-License-Identifier: AGPL-3.0-or-later
-- Charging (Luis, Dec 21, 2026; BUILD.md, "Charging"; aiswire/plans.py). DRAFT until Luis approves terms version 2.
--
-- 1. Each key is issued for one use: personal, host or commercial. Only a commercial key has a free period, 30 days
--    from issue (free_until); after it the key needs a paid plan or it lapses. Keys issued before this have no use
--    recorded and never lapse.
-- 2. The screen at issue: the operator searched the name and company on OFAC's Sanctions List Search (screened_at)
--    and recorded the holder's country (country), which /admin refuses when it is on the refused list.
-- 3. Stripe subscriptions, written only by the server's Stripe webhook (POST /v1/stripe): which key each pays for,
--    its plan and its status. A key is paid while one of its subscriptions is active, trialing or past_due, up to two
--    days past its paid period's end. Card details never reach AISWire: Stripe holds them.
-- Safe to run twice.

alter table public.stream_keys add column if not exists use_kind text
  check (use_kind is null or use_kind in ('personal', 'host', 'commercial'));
alter table public.stream_keys add column if not exists free_until timestamptz;
alter table public.stream_keys add column if not exists country text check (country is null or country ~ '^[A-Z]{2}$');
alter table public.stream_keys add column if not exists screened_at timestamptz;
alter table public.stream_keys drop constraint if exists stream_keys_free_period;
alter table public.stream_keys add constraint stream_keys_free_period
  check ((use_kind is not distinct from 'commercial') = (free_until is not null));
alter table public.stream_keys drop constraint if exists stream_keys_screened;
alter table public.stream_keys add constraint stream_keys_screened
  check (use_kind is null or (screened_at is not null and country is not null));
grant insert (use_kind, free_until, country, screened_at) on public.stream_keys to aiswire_server;

create table if not exists public.stripe_subscriptions (
  id          text primary key check (id ~ '^sub_[A-Za-z0-9]{1,250}$'),
  customer    text check (customer is null or customer ~ '^cus_[A-Za-z0-9]{1,250}$'),
  email       text check (email is null or (email = lower(btrim(email)) and length(email) between 3 and 254)),
  key_id      uuid references public.stream_keys (id),
  plan        text check (plan is null or plan in ('port', 'coast')),
  status      text check (status is null or status ~ '^[a-z_]{1,40}$'),
  period_end  timestamptz,
  status_at   timestamptz,          -- the Stripe event that set plan, status and period_end (older events are ignored)
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);
create index if not exists stripe_subscriptions_key on public.stripe_subscriptions (key_id);
comment on table public.stripe_subscriptions is
  'Stripe subscriptions, from the server''s Stripe webhook only: the key each pays for, its plan and status. No card data.';

alter table public.stripe_subscriptions enable row level security;
revoke all on public.stripe_subscriptions from public, anon, authenticated;
revoke all on public.stripe_subscriptions from aiswire_server;
grant select, insert (id, customer, email, key_id, plan, status, period_end, status_at, updated_at),
  update (customer, email, key_id, plan, status, period_end, status_at, updated_at)
  on public.stripe_subscriptions to aiswire_server;

drop policy if exists stripe_subscriptions_server_select on public.stripe_subscriptions;
drop policy if exists stripe_subscriptions_server_insert on public.stripe_subscriptions;
drop policy if exists stripe_subscriptions_server_update on public.stripe_subscriptions;
create policy stripe_subscriptions_server_select on public.stripe_subscriptions for select to aiswire_server
  using (true);
create policy stripe_subscriptions_server_insert on public.stripe_subscriptions for insert to aiswire_server
  with check (true);
create policy stripe_subscriptions_server_update on public.stripe_subscriptions for update to aiswire_server
  using (true) with check (true);
