// The script of /status for people (status-page.html; the /status audit, Dec 21, 2026). A browser asking for
// /status is shown this page (vercel.json, by its Accept header); scripts and monitors get the server's plain text,
// one figure a line (docs/PROTOCOL.md), which this page reads too, with /stations.json for the stations.
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const num = (n) => (n === null || n === undefined ? "–" : Number(n).toLocaleString("en-US"));
  const clock = (d) => d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZoneName: "short" });
  const STATE = { online: "Online", offline: "Offline", offline_days: "Offline for days", dead: "Not heard in a week",
                  not_connected: "Coming online" };
  const LABELS = { "stations connected": "stations", "sentences heard from stations, last hour": "heard",
                   "messages sent on the stream, last hour": "sent", "subscribers connected": "subscribers" };

  function ago(iso) {
    if (!iso) return "never";
    const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
    if (s < 90) return `${Math.round(s)} s ago`;
    if (s < 5400) return `${Math.round(s / 60)} min ago`;
    if (s < 172800) return `${Math.round(s / 3600)} h ago`;
    return `${Math.round(s / 86400)} days ago`;
  }
  // The plain text: "label value" a line, and "counted since the server started at HH:MM UTC, ..." after a restart.
  function parse(text) {
    const out = {};
    for (const line of text.split("\n")) {
      const m = line.match(/^(.*) (\d+)$/);
      if (m && LABELS[m[1]]) out[LABELS[m[1]]] = Number(m[2]);
      const s = line.match(/started at (\d{2}):(\d{2}) UTC/);
      if (s) {
        const d = new Date(); d.setUTCHours(Number(s[1]), Number(s[2]), 0, 0);
        if (d > new Date()) d.setUTCDate(d.getUTCDate() - 1);
        out.since = d;
      }
    }
    return out;
  }
  function verdict(state, text, why) {
    $("sp-verdict").className = "ks-state sp-verdict " + state;
    $("sp-verdict-text").textContent = text;
    $("sp-why").textContent = why;
  }

  async function load() {
    let st = null, list = null;
    try {
      const r = await fetch("/status", { headers: { Accept: "text/plain" }, cache: "no-store" });
      if (r.ok) st = parse(await r.text());
    } catch (e) { /* below */ }
    try {
      const r = await fetch("/stations.json", { cache: "no-store" });
      if (r.ok) list = await r.json();
    } catch (e) { /* the stations stay as they were */ }
    const now = new Date();
    $("sp-asof").textContent = `As of ${clock(now)}. This page checks again every minute.`;

    if (!st || st.stations === undefined) {
      verdict("off", "The server isn't answering", "The stream's server didn't answer this check. If it lasts, write to support@aiswire.com.");
    } else {
      const stations = (list && list.stations) || [];
      const down = stations.filter((s) => s.state !== "online");
      if (st.stations === 0)
        verdict("off", "Up, but no station is sending", "The server answers, but no station has sent in the last 5 minutes, so the stream carries nothing new.");
      else if (down.length)
        verdict("warn", `Up, ${down.length === 1 ? "one station" : down.length + " stations"} not sending`,
                `${down.map((s) => s.name).join(", ")}: see below. The stream carries the others.`);
      else
        verdict("on", "Up", `The stream is running: ${st.stations === 1 ? "1 station" : st.stations + " stations"} sending.`);
      $("sp-facts").innerHTML =
        `<div><dt>Stations sending</dt><dd>${num(st.stations)}</dd></div>` +
        `<div><dt>Subscribers connected</dt><dd>${num(st.subscribers)}</dd></div>` +
        `<div><dt>Sentences heard from stations</dt><dd>${num(st.heard)}</dd></div>` +
        `<div><dt>Messages sent on the stream</dt><dd>${num(st.sent)}</dd></div>`;
      $("sp-since").hidden = !st.since;
      if (st.since) $("sp-since").textContent = `The server restarted at ${clock(st.since)}, so the hourly counts cover less than an hour.`;
    }
    if (list && list.stations) {
      $("sp-rows").innerHTML = list.stations.length ? list.stations.map((s) =>
        `<tr><th scope="row"><a href="/stations/${encodeURIComponent(s.slug)}">${esc(s.name)}</a><span class="area">${esc(s.area || "")}</span></th>` +
        `<td data-label="State"><span class="state ${esc(s.state)}"><span class="state-dot" aria-hidden="true"></span><span>${esc(STATE[s.state] || s.state)}</span></span></td>` +
        `<td data-label="Last heard">${esc(ago(s.last_heard))}</td>` +
        `<td data-label="Ships, last hour" class="num">${num(s.ships_last_hour)}</td></tr>`).join("")
        : '<tr><td colspan="4" class="quiet">No station is on the stream yet.</td></tr>';
    } else if (!list) {
      $("sp-rows").innerHTML = '<tr><td colspan="4" class="quiet">The station list couldn\'t be read just now.</td></tr>';
    }
    $("sp").setAttribute("aria-busy", "false");
  }
  load();
  setInterval(load, 60000);
})();
