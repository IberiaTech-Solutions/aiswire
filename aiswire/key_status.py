# SPDX-License-Identifier: AGPL-3.0-or-later
"""A key's status, for the one who holds it: GET /v1/key (docs/KEYS.md, "Your key's status").

There are no accounts: the key is the login, as on the stream. It is sent only in the Authorization header
("Bearer <key>"), never in the URL, so it stays out of logs, history and referrers; the server hashes it and looks it up
as the stream does (aiswire/keys.py, cached the same way, unknown keys too). The answer is what the holder may see
about their own key: its use, free period, plan, connection limits, connections open now and the last day's use. Never
its label, email or name, and nothing about any other key. A revoked or unknown key gets the stream's own refusal.

Each client address may ask PER_MINUTE times a minute. Browsers may ask only from ORIGINS (the page at
aiswire.com/key-status); any other site's page can't read the answer. Billing stays with Stripe's customer portal.
"""
from __future__ import annotations

from datetime import datetime, timezone

from .billing import Links
from .db import KeyStatus
from .plans import PLANS

KEY_STATUS_PATH = "/v1/key"
PER_MINUTE = 30
MAX_KEY_CHARS = 200
ORIGINS = ("https://aiswire.com", "https://www.aiswire.com")
ERR_NO_KEY = "Send your key in the Authorization header: Authorization: Bearer <your key>"
ERR_TOO_OFTEN = "Too many status checks from this address; try again in a minute"


def bearer(header: str | None) -> str | None:
    """The key from an Authorization header ("Bearer <key>", the scheme in any case), or None."""
    scheme, _, value = (header or "").strip().partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not value or len(value) > MAX_KEY_CHARS or any(c.isspace() for c in value):
        return None
    return value


def cors(origin: str | None, preflight: bool = False) -> dict[str, str]:
    """The CORS headers: an allowed origin is named back; any other gets none, so its page can't read the answer."""
    h = {"Vary": "Origin", "Cache-Control": "no-store"}
    if origin in ORIGINS:
        h["Access-Control-Allow-Origin"] = origin
        if preflight:
            h.update({"Access-Control-Allow-Methods": "GET", "Access-Control-Allow-Headers": "Authorization",
                      "Access-Control-Max-Age": "600"})
    return h


def _iso(t: datetime | None) -> str | None:
    if t is None:
        return None
    return t.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def view(st: KeyStatus, *, in_use: int, now: datetime, links: Links) -> dict:
    """The answer for one key (already checked: known, not revoked)."""
    plan = PLANS.get(st.plan or "")
    allowed = max(st.max_connections, plan.max_connections) if plan else st.max_connections
    lapsed = st.use_kind == "commercial" and plan is None and (st.free_until is None or now >= st.free_until)
    out = {
        "state": "lapsed" if lapsed else "active",
        "use": st.use_kind,
        "issued": _iso(st.created_at),
        "terms_version": st.terms_version,
        "free_until": _iso(st.free_until),
        "plan": None,
        "connections": {"allowed": allowed, "open_now": in_use, "per_address": st.per_ip_connections,
                        "new_per_address_per_hour": st.connects_per_ip_per_hour,
                        "longest_session_seconds": st.max_session_seconds},
        "usage": {"connections_24h": st.connections_24h, "messages_24h": st.messages_24h,
                  "hours_with_data_7d": st.active_hours_7d},
        "links": {},
        "checked_at": _iso(now),
    }
    if st.sub_status is not None:
        out["plan"] = {"name": st.sub_plan, "status": st.sub_status, "in_force": plan is not None,
                       "period_end": _iso(st.sub_period_end)}
        if links.portal:
            out["links"]["manage"] = links.portal
    if st.use_kind == "commercial" and plan is None:
        subscribe = links.for_key(st.id)
        if subscribe:
            out["links"]["subscribe"] = subscribe
    return out
