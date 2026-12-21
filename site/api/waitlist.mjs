// SPDX-License-Identifier: AGPL-3.0-or-later
// The key form's one endpoint. It checks the answers (name, email, port or area, website or project if given, use,
// could host), then inserts
// them into AISWire's waitlist with the project's publishable key, which may insert those columns and read nothing
// (row level security). The project
// URL and the key are Vercel environment variables, never in this repository.

const PLANS = new Set(["personal", "commercial", "unsure"]);
const EMAIL = /^[^\s@]+@[^\s@.]+(\.[^\s@.]+)+$/;
const ORIGINS = new Set(["https://aiswire.com", "https://www.aiswire.com"]);

const reply = (status, message) => Response.json({ message }, { status, headers: { "Cache-Control": "no-store" } });

export async function POST(request) {
  const origin = request.headers.get("origin");
  if (origin && !ORIGINS.has(origin) && !origin.endsWith("-iberia-tech-solutions.vercel.app")) {
    return reply(403, "Send the form from aiswire.com.");
  }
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
  if (name.length < 1 || name.length > 120) return reply(400, "Give your name, up to 120 characters.");
  if (email.length > 254 || !EMAIL.test(email)) return reply(400, "Check the email address.");
  if (port.length < 1 || port.length > 120) return reply(400, "Name the port or area, up to 120 characters.");
  if (project.length > 200) return reply(400, "Shorten the website or project to 200 characters.");
  if (!PLANS.has(plan)) return reply(400, "Choose what it's for.");
  if (typeof canHost !== "boolean") return reply(400, "Say whether you could host a station.");

  const url = process.env.AISWIRE_SUPABASE_URL, key = process.env.AISWIRE_SUPABASE_PUBLISHABLE_KEY;
  if (!url || !key) return reply(503, "The form isn't open yet.");
  let r;
  try {
    r = await fetch(`${url}/rest/v1/waitlist`, {
      method: "POST",
      headers: { apikey: key, "Content-Type": "application/json", Prefer: "return=minimal" },
      body: JSON.stringify({ name, email, port, plan, can_host: canHost, ...(project ? { project } : {}) }),
      signal: AbortSignal.timeout(8000),
    });
  } catch { return reply(502, "That didn't go through. Try again in a minute."); }
  // 409: the address is already on the list, which is a success to the person sending it.
  if (r.ok || r.status === 409) return reply(200, "ok");
  return reply(502, "That didn't go through. Try again in a minute.");
}

export function GET() { return reply(405, "Send the form with POST."); }
