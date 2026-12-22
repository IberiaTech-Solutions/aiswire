// SPDX-License-Identifier: AGPL-3.0-or-later
// The key form's one endpoint. It checks the answers (name, email, country, port or area, website or project if given, use,
// could host), then inserts
// them into AISWire's waitlist with the project's publishable key, which may insert those columns and read nothing
// (row level security). The project
// URL and the key are Vercel environment variables, never in this repository. Only aiswire.com's own pages may send
// it, and an address may send it only a few times in ten minutes.

const PLANS = new Set(["personal", "commercial", "unsure"]);
const EMAIL = /^[^\s@]+@[^\s@.]+(\.[^\s@.]+)+$/;
// No key goes to these (aiswire/plans.py, REFUSED_COUNTRIES; a test keeps the two the same).
const REFUSED = new Set(["CN", "HK", "MO", "CU", "IR", "KP", "RU", "SY", "VE"]);
const ORIGINS = new Set(["https://aiswire.com", "https://www.aiswire.com"]);
// This project's own preview deployments, and nobody else's (the Dec 21, 2026 security audit).
const PREVIEW = /^https:\/\/aiswire-[a-z0-9]+-iberia-tech-solutions\.vercel\.app$/;
// Sends per address, kept in this instance's memory only (never stored, never logged): a few people behind one
// address can each send the form; a script sending it over and over is refused. Best effort: each instance keeps
// its own count.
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

export async function POST(request) {
  // A browser always names the page a POST comes from; a request that names none, or another site, is refused.
  const origin = request.headers.get("origin") || "";
  if (!ORIGINS.has(origin) && !PREVIEW.test(origin)) return reply(403, "Send the form from aiswire.com.");
  // Vercel sets x-real-ip itself, from the connection.
  const address = request.headers.get("x-real-ip") || "";
  if (address && limited(address, Date.now())) return reply(429, "Too many sends from this address. Try again later.");
  let body;
  try { body = await request.json(); } catch { return reply(400, "Send the form as JSON."); }
  if (!body || typeof body !== "object") return reply(400, "Send the form as JSON.");
  if (body.website) return reply(200, "ok"); // the field people never see

  const name = String(body.name ?? "").trim().replace(/\s+/g, " ");
  const email = String(body.email ?? "").trim().toLowerCase();
  const port = String(body.port ?? "").trim();
  const project = String(body.project ?? "").trim().replace(/\s+/g, " ");
  const plan = String(body.plan ?? "");
  const canHost = body.can_host;
  const country = String(body.country ?? "");
  if (name.length < 1 || name.length > 120) return reply(400, "Give your name, up to 120 characters.");
  if (email.length > 254 || !EMAIL.test(email)) return reply(400, "Check the email address.");
  if (port.length < 1 || port.length > 120) return reply(400, "Name the port or area, up to 120 characters.");
  if (project.length > 200) return reply(400, "Shorten what you're building to 200 characters.");
  if (!/^[A-Z]{2}$/.test(country)) return reply(400, "Choose your country. If the form doesn't ask, reload the page.");
  if (REFUSED.has(country)) return reply(400, "We can't issue keys to people or companies there, under US sanctions and data rules.");
  if (!PLANS.has(plan)) return reply(400, "Choose what it's for.");
  if (typeof canHost !== "boolean") return reply(400, "Say whether you could host a station.");

  const url = process.env.AISWIRE_SUPABASE_URL, key = process.env.AISWIRE_SUPABASE_PUBLISHABLE_KEY;
  if (!url || !key) return reply(503, "The form isn't open yet.");
  let r;
  try {
    r = await fetch(`${url}/rest/v1/waitlist`, {
      method: "POST",
      headers: { apikey: key, "Content-Type": "application/json", Prefer: "return=minimal" },
      body: JSON.stringify({ name, email, port, plan, can_host: canHost, country, ...(project ? { project } : {}) }),
      signal: AbortSignal.timeout(8000),
    });
  } catch { return reply(502, "That didn't go through. Try again in a minute."); }
  // 409: the address is already on the list, which is a success to the person sending it.
  if (r.ok || r.status === 409) return reply(200, "ok");
  return reply(502, "That didn't go through. Try again in a minute.");
}

export function GET() { return reply(405, "Send the form with POST."); }
