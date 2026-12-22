// SPDX-License-Identifier: AGPL-3.0-or-later
// The host sign-up's one endpoint (aiswire.com/host). It checks the answers (name, email, the station's name if
// given, its harbor and town, where the antenna is and the equipment if given, the station host terms accepted with
// the stream use, the range tick), then inserts them into AISWire's host_applications with the project's publishable
// key, which may insert those columns and read nothing (row level security). The terms version is this file's, and
// the page must have shown the same one: a page left open across a new version is asked to reload. The project URL
// and the key are Vercel environment variables, never in this repository. Only aiswire.com's own pages may send it,
// and an address may send it only a few times in ten minutes. As the key form's (waitlist.mjs).

// AISWire's station host terms (aiswire.com/host/terms); the same as aiswire/terms.py's HOST_LICENCE_VERSION.
const HOST_TERMS_VERSION = "1";
const EMAIL = /^[^\s@]+@[^\s@.]+(\.[^\s@.]+)+$/;
const ORIGINS = new Set(["https://aiswire.com", "https://www.aiswire.com"]);
const PREVIEW = /^https:\/\/aiswire-[a-z0-9]+-iberia-tech-solutions\.vercel\.app$/;
const PER_ADDRESS = 5, WINDOW_MS = 10 * 60 * 1000, MAX_ADDRESSES = 10_000;
const recent = new Map();

function limited(address, now) {
  const times = (recent.get(address) || []).filter((t) => now - t < WINDOW_MS);
  if (times.length >= PER_ADDRESS) { recent.set(address, times); return true; }
  times.push(now);
  recent.delete(address);
  recent.set(address, times);
  if (recent.size > MAX_ADDRESSES) recent.delete(recent.keys().next().value);
  return false;
}

const reply = (status, message) => Response.json({ message }, { status, headers: { "Cache-Control": "no-store" } });
const line = (v) => String(v ?? "").trim().replace(/\s+/g, " ");

export async function POST(request) {
  const origin = request.headers.get("origin") || "";
  if (!ORIGINS.has(origin) && !PREVIEW.test(origin)) return reply(403, "Send the form from aiswire.com.");
  const address = request.headers.get("x-real-ip") || "";
  if (address && limited(address, Date.now())) return reply(429, "Too many sends from this address. Try again later.");
  let body;
  try { body = await request.json(); } catch { return reply(400, "Send the form as JSON."); }
  if (!body || typeof body !== "object") return reply(400, "Send the form as JSON.");
  if (body.website) return reply(200, "ok"); // the field people never see

  const name = line(body.name), email = String(body.email ?? "").trim().toLowerCase();
  const stationName = line(body.station_name), harbor = line(body.harbor), town = line(body.town);
  const location = line(body.location), equipment = line(body.equipment);
  if (name.length < 1 || name.length > 120) return reply(400, "Give your name, up to 120 characters.");
  if (email.length > 254 || !EMAIL.test(email)) return reply(400, "Check the email address.");
  if (stationName.length > 80) return reply(400, "Shorten the station's name to 80 characters.");
  if (harbor.length < 1 || harbor.length > 120) return reply(400, "Name the harbor or waterway, up to 120 characters.");
  if (town.length < 1 || town.length > 120) return reply(400, "Name the town, up to 120 characters.");
  if (location.length > 200) return reply(400, "Shorten where the antenna is to 200 characters.");
  if (equipment.length > 200) return reply(400, "Shorten the equipment to 200 characters.");
  if (body.terms_version !== HOST_TERMS_VERSION) return reply(409, "The host terms have changed since this page opened. Reload it, read them, and send again.");
  if (body.accept !== true) return reply(400, "Accept the station host terms to apply.");
  if (typeof body.range_shown !== "boolean") return reply(400, "Say whether the station's page may show how far it hears.");

  const url = process.env.AISWIRE_SUPABASE_URL, key = process.env.AISWIRE_SUPABASE_PUBLISHABLE_KEY;
  if (!url || !key) return reply(503, "The form isn't open yet.");
  const row = { name, email, harbor, town, terms_version: HOST_TERMS_VERSION, stream_use: true, range_shown: body.range_shown,
    ...(stationName ? { station_name: stationName } : {}), ...(location ? { location } : {}), ...(equipment ? { equipment } : {}) };
  let r;
  try {
    r = await fetch(`${url}/rest/v1/host_applications`, {
      method: "POST",
      headers: { apikey: key, "Content-Type": "application/json", Prefer: "return=minimal" },
      body: JSON.stringify(row),
      signal: AbortSignal.timeout(8000),
    });
  } catch { return reply(502, "That didn't go through. Try again in a minute."); }
  if (r.ok) return reply(200, "ok");
  return reply(502, "That didn't go through. Try again in a minute.");
}

export function GET() { return reply(405, "Send the form with POST."); }
