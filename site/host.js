// The script of /host (the same checks as /key's key.js), kept out of the page so the site's CSP can refuse inline
// scripts (script-src 'self', the Dec 21, 2026 security audit).
  const form = document.getElementById("host-form"), result = document.getElementById("result"), send = document.getElementById("send");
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
    const f = new FormData(form), v = (k) => String(f.get(k) || "").trim();
    const email = v("email");
    say("");
    if (!v("name")) return flag(form.name, "Give your name.");
    if (!form.email.checkValidity() || !email) return flag(form.email, "Check the email address.");
    if (!v("harbor")) return flag(form.harbor, "Name the harbor or waterway.");
    if (!v("town")) return flag(form.town, "Name the town.");
    if (!form.accept.checked) return flag(form.accept, "Accept the station host terms to apply.");
    send.disabled = true;
    try {
      const r = await fetch("/api/host", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: v("name"), email, harbor: v("harbor"), town: v("town"), station_name: v("station_name"),
          location: v("location"), equipment: v("equipment"), accept: true, range_shown: form.range_shown.checked,
          terms_version: form.dataset.termsVersion, website: v("website") }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.message || "That didn't go through. Try again in a minute.");
      form.querySelectorAll("input, button").forEach((el) => { el.disabled = true; });
      say("Thanks. We'll write to " + email + " with your station's line for AIS-catcher.");
    } catch (err) { send.disabled = false; say(err.message, true); }
  });
