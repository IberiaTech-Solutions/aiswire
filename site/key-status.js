// The script of /key-status, kept out of the page so the site's CSP can refuse inline
// scripts (script-src 'self', the Dec 21, 2026 security audit).
  const API = "https://stream.aiswire.com/v1/key";
  const form = document.getElementById("status-form"), input = document.getElementById("key");
  const result = document.getElementById("result"), check = document.getElementById("check");
  const section = document.getElementById("status"), rows = document.getElementById("rows");
  const links = document.getElementById("links"), checked = document.getElementById("checked");
  const stateTitle = document.getElementById("status-title"), stateText = document.getElementById("state-text");
  const why = document.getElementById("state-why");
  const USES = { personal: "Personal", host: "Host (free while your station is on watch)", commercial: "Commercial" };
  const STATUSES = { trialing: "free trial", active: "active", past_due: "payment due", canceled: "cancelled",
                     unpaid: "unpaid", incomplete: "not finished", incomplete_expired: "not finished", paused: "paused" };
  const cap = (s) => s ? s[0].toUpperCase() + s.slice(1) : "";
  const when = (iso) => iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "long", timeStyle: "short" }) : "";
  const num = (n) => Number(n || 0).toLocaleString();
  function say(text, bad) {
    result.textContent = text; result.className = "result" + (bad ? " bad" : "");
    if (bad) input.setAttribute("aria-invalid", "true"); else input.removeAttribute("aria-invalid");
  }
  input.addEventListener("input", () => input.removeAttribute("aria-invalid"));
  function row(label, value, cls) {
    const tr = document.createElement("tr"), th = document.createElement("th"), td = document.createElement("td");
    th.scope = "row"; th.textContent = label; td.textContent = value;
    if (cls) td.className = cls;
    tr.append(th, td); rows.append(tr);
  }
  function link(text, href, kind) {
    if (typeof href !== "string" || !href.startsWith("https://")) return;
    const a = document.createElement("a");
    a.textContent = text; a.href = href; a.rel = "noopener";
    if (kind) a.className = kind;
    links.append(a);
  }
  function show(k) {
    rows.replaceChildren(); links.replaceChildren();
    // The answer people came for, on top: working or not, as a line with a dot (the key-status audit, Dec 21, 2026).
    const working = k.state !== "lapsed";
    stateText.textContent = working ? "Working" : "Not working";
    stateTitle.className = "ks-state " + (working ? "on" : "off");
    why.hidden = working;
    why.textContent = working ? "" : (k.plan ? "Its plan has ended." : "Its free period has ended.") + " Subscribe below to turn it back on.";
    row("Use", USES[k.use] || "Not set");
    if (k.plan) {
      const until = k.plan.period_end ? (k.plan.status === "trialing" ? ", first charge " : ", paid to ") + when(k.plan.period_end) : "";
      row("Plan", cap(k.plan.name) + ": " + (STATUSES[k.plan.status] || k.plan.status) + until);
    } else {
      row("Plan", k.use === "commercial" ? "None yet" : "None needed");
    }
    if (k.free_until && !k.plan) row("Free until", when(k.free_until));   // once a plan exists, its dates are what count
    const c = k.connections || {};
    row("Connections", num(c.open_now) + " open now, of " + num(c.allowed) + " allowed" +
        (c.per_address ? "; " + num(c.per_address) + " per address" : ""));
    if (c.longest_session_seconds) row("Longest connection", Math.round(c.longest_session_seconds / 60) + " minutes");
    const u = k.usage || {};
    row("Last 24 hours", num(u.connections_24h) + " connections, " + num(u.messages_24h) + " messages");
    row("Last 7 days", num(u.hours_with_data_7d) + " hours with data");
    row("Issued", when(k.issued));
    if (k.terms_version) row("Terms", "Version " + k.terms_version + ", the ones in force when it was issued");
    const l = k.links || {};
    if (l.subscribe) { link("Subscribe to Port, $19 a month", l.subscribe.port, "button"); link("Subscribe to Coast, $49 a month", l.subscribe.coast, "button button-ghost"); }
    if (l.manage) link("Manage or cancel your plan", l.manage);
    checked.textContent = "Checked " + when(k.checked_at) + ".";
    section.hidden = false;
  }
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const key = input.value.trim();
    section.hidden = true;
    if (!key) { say("Paste your key first.", true); input.focus(); return; }
    check.disabled = true; say("Checking…");
    try {
      const r = await fetch(API, { headers: { Authorization: "Bearer " + key }, cache: "no-store", credentials: "omit",
                                   referrerPolicy: "no-referrer" });
      const body = await r.json().catch(() => ({}));
      if (r.ok) {
        say(""); show(body);
        stateTitle.focus();   // a screen reader reads the heading it lands on: "Working", or "Not working"
      }
      else if (r.status === 401) say("That key isn't valid. Check you copied all of it, or write to support@aiswire.com.", true);
      else if (r.status === 429) say("Too many checks from here. Try again in a minute.", true);
      else say("The key server didn't answer just now. Try again in a minute.", true);
    } catch (err) {
      say("Couldn't reach the key server. Check your connection and try again.", true);
    } finally {
      check.disabled = false;
    }
  });
