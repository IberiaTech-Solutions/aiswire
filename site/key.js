// The script of /key, kept out of the page so the site's CSP can refuse inline
// scripts (script-src 'self', the Dec 21, 2026 security audit).
  const form = document.getElementById("key-form"), result = document.getElementById("result"), send = document.getElementById("send");
  function say(text, bad) { result.textContent = text; result.className = "result" + (bad ? " bad" : ""); }

  // A problem is shown at its own question (the UI/UX audit): the field or group marked invalid, the message under it and
  // tied to it, focus moved there. A group's focus lands on its first choice.
  function errorFor(box) {
    let p = box.querySelector(":scope > .field-error");
    if (!p) {
      p = document.createElement("p"); p.className = "field-error"; p.id = "err-" + (box.dataset.field || Math.random().toString(36).slice(2));
      p.hidden = true; box.appendChild(p);
    }
    return p;
  }
  function flag(el, text) {
    const box = el.closest("fieldset") || el.parentElement, p = errorFor(box), target = box.tagName === "FIELDSET" ? box : el;
    p.textContent = text; p.hidden = false;
    target.setAttribute("aria-invalid", "true");
    const ids = (el.getAttribute("aria-describedby") || "").split(" ").filter(Boolean);
    if (!ids.includes(p.id)) el.setAttribute("aria-describedby", [p.id, ...ids].join(" "));
    el.focus();
  }
  function clear(box) {
    const p = box.querySelector(":scope > .field-error");
    box.removeAttribute("aria-invalid");
    box.querySelectorAll("[aria-invalid]").forEach((x) => x.removeAttribute("aria-invalid"));
    if (!p) return;
    p.hidden = true;
    box.querySelectorAll("[aria-describedby]").forEach((x) => {
      const ids = x.getAttribute("aria-describedby").split(" ").filter((i) => i !== p.id);
      if (ids.length) x.setAttribute("aria-describedby", ids.join(" ")); else x.removeAttribute("aria-describedby");
    });
  }
  form.addEventListener("input", (e) => clear(e.target.closest("fieldset") || e.target.parentElement));
  form.addEventListener("change", (e) => clear(e.target.closest("fieldset") || e.target.parentElement));

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(form);
    const name = String(f.get("name") || "").trim(), email = String(f.get("email") || "").trim(), port = String(f.get("port") || "").trim();
    const project = String(f.get("project") || "").trim();
    say("");
    if (!name) return flag(form.name, "Give your name.");
    if (!form.email.checkValidity() || !email) return flag(form.email, "Check the email address.");
    if (!f.get("country")) return flag(form.country, "Choose your country.");
    if (!port) return flag(form.port, "Name the port or area you need.");
    if (!f.get("plan")) return flag(form.querySelector("input[name=plan]"), "Choose what it's for.");
    if (f.get("plan") === "unsure" && !project) return flag(form.project, "Tell us what you're building, so we can suggest a plan.");
    if (!f.get("can_host")) return flag(form.querySelector("input[name=can_host]"), "Say whether you could host a station.");
    send.disabled = true;
    try {
      const r = await fetch("/api/waitlist", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, email, country: f.get("country"), port, project, plan: f.get("plan"), can_host: f.get("can_host") === "yes", website: f.get("website") || "" }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.message || "That didn't go through. Try again in a minute.");
      // Its own page, as /host has (Luis, Dec 22, 2026). The address stays out of the URL.
      location.assign("/key/requested");
    } catch (err) { send.disabled = false; say(err.message, true); }
  });
