// The script of /host/welcome, kept out of the page so the site's CSP can refuse inline scripts (script-src 'self').
// The welcome email's button opens this page with the link's token in the URL's fragment, which browsers never send
// to a server. Nothing happens until the host presses the button: mail systems that open links to scan them then
// can't use the link up. The token leaves the address bar at once, so it isn't kept in history or bookmarks.
  const API = "https://stream.aiswire.com/v1/host/reveal";
  const show = document.getElementById("show"), result = document.getElementById("result");
  const start = document.getElementById("start"), got = document.getElementById("got");
  const title = document.getElementById("got-title");
  const m = /^#(hw_[A-Za-z0-9_-]{43})$/.exec(location.hash);
  const token = m ? m[1] : null;
  if (location.hash) history.replaceState(null, "", location.pathname);
  let copied = new Set(), shown = false;
  function say(text, bad) { result.textContent = text; result.className = "result" + (bad ? " bad" : ""); }
  if (!token) {
    say("This page opens from the button in your welcome email. Open the email and press its button again.", true);
  } else {
    show.hidden = false;
  }
  show.addEventListener("click", async () => {
    show.disabled = true;
    say("Getting your line and key…");
    let r, body;
    try {
      r = await fetch(API, { method: "POST", headers: { "Content-Type": "application/json" },
                             body: JSON.stringify({ token }), cache: "no-store", credentials: "omit",
                             referrerPolicy: "no-referrer" });
      body = await r.json();
    } catch (e) {
      show.disabled = false;
      say("We couldn't reach AISWire. Nothing was used up: check your connection and press the button again.", true);
      return;
    }
    if (!r.ok) {
      // Used, run out or unknown: the link is spent, so there's nothing to retry. A busy database can be retried.
      const retry = r.status === 503 || r.status === 429;
      show.disabled = !retry;
      show.hidden = !retry;
      say(body && body.error ? body.error : "Something went wrong. Write to support@aiswire.com.", true);
      return;
    }
    shown = true;
    title.textContent = "Your station: " + body.station + (body.area ? " (" + body.area + ")" : "");
    document.getElementById("line").textContent = body.line;
    document.getElementById("key").textContent = body.key;
    document.getElementById("key-hint").textContent = "It connects to " + body.stream +
      " exactly as an AISStream key does.";
    document.getElementById("notice").textContent = body.notice || "";
    start.hidden = true;
    got.hidden = false;
    title.focus();
  });
  document.querySelectorAll("button.copy").forEach((b) => {
    const label = b.textContent;
    b.addEventListener("click", async () => {
      const text = document.getElementById(b.dataset.copy).textContent;
      try {
        await navigator.clipboard.writeText(text);
        copied.add(b.dataset.copy);
        b.textContent = "Copied";
        setTimeout(() => { b.textContent = label; }, 2500);
      } catch (e) {
        const range = document.createRange();
        range.selectNodeContents(document.getElementById(b.dataset.copy));
        const sel = getSelection(); sel.removeAllRanges(); sel.addRange(range);
        b.textContent = "Selected: press ⌘C or Ctrl+C";
      }
    });
  });
  // Leaving before both are copied loses them for good: the browser asks first.
  addEventListener("beforeunload", (e) => { if (shown && copied.size < 2) { e.preventDefault(); e.returnValue = ""; } });
