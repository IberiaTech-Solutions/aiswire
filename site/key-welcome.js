// The script of /key/welcome, kept out of the page so the site's CSP can refuse inline scripts (script-src 'self').
// It works as /host/welcome does (host-welcome.js): the email's button opens this page with the link's token in the URL's
// fragment, which browsers never send to a server; nothing happens until the button is pressed, so a mail system that
// opens links to scan them can't use the link up; and the token leaves the address bar at once.
  const API = "https://stream.aiswire.com/v1/key/reveal";
  const show = document.getElementById("show"), result = document.getElementById("result");
  const start = document.getElementById("start"), got = document.getElementById("got");
  const m = /^#(kw_[A-Za-z0-9_-]{43})$/.exec(location.hash);
  const token = m ? m[1] : null;
  if (location.hash) history.replaceState(null, "", location.pathname);
  let copied = false, shown = false;
  function say(text, bad) { result.textContent = text; result.className = "result" + (bad ? " bad" : ""); }
  if (!token) {
    say("This page opens from the button in your email. Open the email and press its button again.", true);
  } else {
    show.hidden = false;
  }
  function plan(text, href, cls) {
    if (!href) return;
    const a = document.createElement("a");
    a.className = cls; a.href = href; a.textContent = text; a.target = "_blank"; a.rel = "noopener";
    document.getElementById("plans").append(a);
  }
  show.addEventListener("click", async () => {
    show.disabled = true;
    say("Getting your key…");
    let r, body;
    try {
      r = await fetch(API, { method: "POST", headers: { "Content-Type": "application/json" },
                             body: JSON.stringify({ token }), cache: "no-store", credentials: "omit",
                             referrerPolicy: "no-referrer" });
      body = await r.json();
    } catch (e) {
      // The answer may have been lost after the key was made, so this doesn't promise the link is unused.
      show.disabled = false;
      say("We couldn't reach AISWire. Check your connection and press the button again. If the link then says it was " +
          "used, write to support@aiswire.com and we'll send a new one.", true);
      return;
    }
    if (!r.ok) {
      const retry = r.status === 503 || r.status === 429;
      show.disabled = !retry;
      show.hidden = !retry;
      say(body && body.error ? body.error : "Something went wrong. Write to support@aiswire.com.", true);
      return;
    }
    shown = true;
    document.getElementById("key").textContent = body.key;
    document.getElementById("key-hint").textContent = "A " + body.use + " key, " +
      (body.connections === 1 ? "1 connection" : body.connections + " connections") + " at a time. It connects to " +
      body.stream + " exactly as an AISStream key does.";
    if (body.free_until) {
      document.getElementById("paid-text").textContent = "Your key is free until " + body.free_until +
        ". Subscribe before then to keep it working: nothing is charged until that day. If you don't subscribe, nothing " +
        "is charged and the key stops.";
      const s = body.subscribe || {};
      plan("Subscribe to Port, $19 a month", s.port, "button");
      plan("Subscribe to Coast, $49 a month", s.coast, "button button-ghost");
      document.getElementById("paid").hidden = false;
    }
    document.getElementById("notice").textContent = body.notice || "";
    start.hidden = true;
    document.getElementById("lede").hidden = true;
    got.hidden = false;
    document.getElementById("got-title").focus();
  });
  document.querySelectorAll("button.copy").forEach((b) => {
    const label = b.textContent;
    b.addEventListener("click", async () => {
      const code = document.getElementById(b.dataset.copy);
      try {
        await navigator.clipboard.writeText(code.textContent);
        copied = true;
        b.textContent = "Copied";
        setTimeout(() => { b.textContent = label; }, 2500);
      } catch (e) {
        const range = document.createRange();
        range.selectNodeContents(code);
        const sel = getSelection(); sel.removeAllRanges(); sel.addRange(range);
        b.textContent = "Selected: press ⌘C or Ctrl+C";
      }
    });
  });
  // Leaving before the key is copied loses it for good: the browser asks first.
  addEventListener("beforeunload", (e) => { if (shown && !copied) { e.preventDefault(); e.returnValue = ""; } });
