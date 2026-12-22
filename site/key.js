// The script of /key, kept out of the page so the site's CSP can refuse inline
// scripts (script-src 'self', the Dec 21, 2026 security audit).
  const form = document.getElementById("key-form"), result = document.getElementById("result"), send = document.getElementById("send");
  function say(text, bad) { result.textContent = text; result.className = "result" + (bad ? " bad" : ""); }
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(form);
    const name = String(f.get("name") || "").trim(), email = String(f.get("email") || "").trim(), port = String(f.get("port") || "").trim();
    const project = String(f.get("project") || "").trim();
    if (!name) { say("Give your name.", true); form.name.focus(); return; }
    if (!form.email.checkValidity() || !email) { say("Check the email address.", true); form.email.focus(); return; }
    if (!port) { say("Name the port or area you need.", true); form.port.focus(); return; }
    if (!f.get("plan")) { say("Choose what it's for.", true); return; }
    if (!f.get("can_host")) { say("Say whether you could host a station.", true); return; }
    send.disabled = true; say("");
    try {
      const r = await fetch("/api/waitlist", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, email, port, project, plan: f.get("plan"), can_host: f.get("can_host") === "yes", website: f.get("website") || "" }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.message || "That didn't go through. Try again in a minute.");
      form.querySelectorAll("input, button").forEach((el) => { el.disabled = true; });
      say("Thanks. We'll write to " + email + " when your key is ready.");
    } catch (err) { send.disabled = false; say(err.message, true); }
  });

// A plan tile chosen fills in the form's answer and goes to the form; the tile stays marked until the answer changes.
{
  const tiles = [...document.querySelectorAll(".tier")];
  const mark = (tile) => tiles.forEach((t) => t.setAttribute("aria-current", t === tile ? "true" : "false"));
  tiles.forEach((tile) => tile.addEventListener("click", (e) => {
    e.preventDefault();
    const plan = tile.dataset.plan, host = tile.dataset.host;
    if (plan) form.querySelector(`input[name="plan"][value="${plan}"]`).checked = true;
    if (host) form.querySelector(`input[name="can_host"][value="${host}"]`).checked = true;
    mark(tile);
    // Scroll only when the name field is out of view (on a wide screen the form is already beside the plans).
    const box = form.name.getBoundingClientRect();
    if (box.top < 80 || box.bottom > innerHeight) form.name.scrollIntoView({ block: "center" });
    form.name.focus({ preventScroll: true });
  }));
  form.addEventListener("change", (e) => {
    const chosen = tiles.find((t) => t.getAttribute("aria-current") === "true");
    if (!chosen || !e.target.matches('input[type="radio"]')) return;
    const keeps = (chosen.dataset.plan && e.target.name === "plan" && e.target.value === chosen.dataset.plan) ||
                  (chosen.dataset.host && e.target.name === "can_host" && e.target.value === chosen.dataset.host);
    if (!keeps && (e.target.name === (chosen.dataset.plan ? "plan" : "can_host"))) mark(null);
  });
}
