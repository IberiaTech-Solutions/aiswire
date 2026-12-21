# SPDX-License-Identifier: AGPL-3.0-or-later
"""The plans, the free period and the screen, in one place (Luis, Dec 21, 2026; BUILD.md, "Charging").

DRAFT until Luis approves terms version 2: nothing here is offered publicly before then.

- A key is issued for one use: personal (free, one connection, never commercial), host (free while the host's station
  is on watch) or commercial. Only a commercial key has a free period: FREE_DAYS from the day it is issued, and never
  ending before FIRST_CHARGE (free_until). After that
  it needs a paid plan, bought through Stripe checkout, or it lapses. No key is ever charged without its holder
  subscribing: there is no card on file to charge.
- A paid plan sets the key's connections (at least the plan's; /admin can give more).
- Every key except the demo key is screened before it is issued: the operator searches the name and company on OFAC's
  Sanctions List Search, and no key goes to a country on REFUSED_COUNTRIES (terms version 2, the sanctions line).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

FREE_DAYS = 30
# A personal key that received data in at least this many of the last 168 hours looks like a service, not a personal
# project: /admin flags it for the operator to ask (terms v2 sections 5 and 11). Nothing happens to the key by itself.
SERVICE_HOURS_7D = 140


def looks_like_service(use_kind: str | None, active_hours_7d: int) -> bool:
    return use_kind == "personal" and active_hours_7d >= SERVICE_HOURS_7D

# Nobody pays before February 1, 2027 (Luis, Dec 21, 2026): the README promised nothing for sale before January 31.
# Noon UTC, not midnight: Stripe Checkout shows the trial's end in the buyer's time zone, and midnight UTC is still
# January 31 everywhere in the Americas (the client test caught "starting January 31, 2027"). Noon UTC is February 1
# from UTC-11 to UTC+11, Hawaii and every US zone included.
FIRST_CHARGE = datetime(2027, 2, 1, 12, tzinfo=timezone.utc)


def free_until(issued: datetime) -> datetime:
    """A commercial key's free period ends FREE_DAYS after issue, or at FIRST_CHARGE if that is later."""
    return max(issued + timedelta(days=FREE_DAYS), FIRST_CHARGE)

USES = ("personal", "host", "commercial")
USE_CONNECTIONS = {"personal": 1, "host": 2, "commercial": 2}   # at issue; a paid plan can raise a commercial key's


@dataclass(frozen=True)
class Plan:
    slug: str
    name: str
    usd_month: int
    max_connections: int
    lookup_key: str          # the Stripe price's lookup key: the webhook names the plan by it


PLANS = {p.slug: p for p in (
    Plan("port", "Port", 19, 2, "aiswire_port_monthly"),
    Plan("coast", "Coast", 49, 10, "aiswire_coast_monthly"),
)}
PLAN_BY_LOOKUP = {p.lookup_key: p for p in PLANS.values()}

# A subscription counts as paid while Stripe says active, trialing or past_due (Stripe is still retrying a failed
# renewal), up to its paid period's end and PAID_GRACE_S after it (a renewal's events can arrive a little late).
PAID_STATUSES = ("active", "trialing", "past_due")
PAID_GRACE_S = 2 * 86400

# Refused at issue (ISO 3166-1 alpha-2). Comprehensively embargoed by OFAC: Cuba, Iran, North Korea; Syria kept on the
# list conservatively (OFAC's Syria programme was largely lifted in 2025; some listings remain: counsel's question).
# The DOJ Data Security Program's countries of concern (28 CFR Part 202): China (with Hong Kong and Macau), Cuba, Iran,
# North Korea, Russia, Venezuela. Crimea and the so-called Donetsk and Luhansk regions of Ukraine are embargoed too:
# /admin asks the operator to refuse them by region, since a country code can't tell.
REFUSED_COUNTRIES = {
    "CN": "China", "HK": "Hong Kong", "MO": "Macau", "CU": "Cuba", "IR": "Iran", "KP": "North Korea",
    "RU": "Russia", "SY": "Syria", "VE": "Venezuela",
}
REFUSED_REGIONS_NOTE = "Ukraine: refuse Crimea, Donetsk and Luhansk."
OFAC_SEARCH = "https://sanctionssearch.ofac.treas.gov/"


def plan_for(lookup_key: str | None) -> Plan | None:
    return PLAN_BY_LOOKUP.get(lookup_key or "")
