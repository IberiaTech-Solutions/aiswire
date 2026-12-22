// The script of /station (and /stations/<slug>), kept out of the page so the site's CSP can refuse inline
// scripts (script-src 'self', the Dec 21, 2026 security audit).
(() => {
  const slug = (location.pathname.split("/").filter(Boolean)[1] || "").toLowerCase().replace(/[^a-z0-9-]/g, "");
  if (slug) {   // one address per station page, whichever host or casing it was reached by
    const c = document.createElement("link"); c.rel = "canonical"; c.href = `https://aiswire.com/stations/${slug}`;
    document.head.appendChild(c);
  }
  const api = `/stations/${slug}.json`;
  const $ = (id) => document.getElementById(id);
  const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const fmt = (n) => (n === null || n === undefined ? "–" : esc(Number(n).toLocaleString("en-US")));
  const STATE = { online: "Online", offline: "Offline", offline_days: "Offline for days", dead: "Not heard in a week",
                  not_connected: "Coming online" };
  const NS = "http://www.w3.org/2000/svg";
  $("st-json").href = api;

  function ago(iso) {
    if (!iso) return "";
    const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
    if (s < 90) return `${Math.round(s)} s ago`;
    if (s < 5400) return `${Math.round(s / 60)} min ago`;
    if (s < 172800) return `${Math.round(s / 3600)} h ago`;
    return `${Math.round(s / 86400)} days ago`;
  }

  // A bar chart in SVG: one value per bar, null drawn as no bar (no data), a label under some bars. Drawn at the box's
  // own width, so a label is the same size on any screen; a few bars stay bars, not blocks (opts.maxBar). Every bar is
  // named (names), and the numbers follow as a table for screen readers (the station page audit, Dec 21, 2026).
  function bars(el, values, labels, opts = {}) {
    const W = Math.round(el.clientWidth) || opts.w || 520, H = opts.h || 150, padB = 24, padT = 18;
    const names = opts.names || labels;
    const max = Math.max(opts.max || 0, ...values.filter((v) => v !== null), 1);
    const n = values.length, gap = n > 26 ? 2 : 3, bw = Math.min((W - gap * (n - 1)) / n, opts.maxBar || Infinity);
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", opts.label || "");
    const add = (tag, attrs, text) => {
      const e = document.createElementNS(NS, tag);
      for (const k in attrs) e.setAttribute(k, attrs[k]);
      if (text !== undefined) e.textContent = text;
      svg.appendChild(e); return e;
    };
    add("line", { x1: 0, x2: W, y1: H - padB, y2: H - padB, class: "ch-axis" });
    if (opts.rule !== undefined) {
      const y = H - padB - (opts.rule / max) * (H - padB - padT);
      add("line", { x1: 0, x2: W, y1: y, y2: y, class: "ch-rule" });
    }
    values.forEach((v, i) => {
      const x = i * (bw + gap);
      if (v !== null) {
        const h = Math.max(v > 0 ? 2 : 0, (v / max) * (H - padB - padT));
        const r = add("rect", { x, y: H - padB - h, width: bw, height: h, rx: 1.5,
                                class: opts.lastIsNow && i === n - 1 ? "ch-bar now" : "ch-bar" });
        const t = document.createElementNS(NS, "title");
        t.textContent = `${names[i] || ""}: ${opts.unit ? v + opts.unit : fmt(v)}`;
        r.appendChild(t);
      }
      if (labels[i] && (opts.every ? i % opts.every === 0 : true))
        add("text", { x: x + bw / 2, y: H - 6, "text-anchor": "middle", class: "ch-label" }, labels[i]);
    });
    add("text", { x: 0, y: 12, class: "ch-label" }, opts.unit ? `${max}${opts.unit}` : fmt(max));
    // The chart's figures for a screen reader. The table sits in a hidden div: a table itself ignores the 1px size and
    // would take its full size in the layout, unseen (the footer audit, Dec 21, 2026).
    const hidden = document.createElement("div");
    hidden.className = "visually-hidden";
    const table = document.createElement("table");
    hidden.appendChild(table);
    table.innerHTML = `<caption>${esc(opts.label || "")}</caption><tbody>` + values.map((v, i) =>
      `<tr><th scope="row">${esc(names[i] || "")}</th><td>${v === null ? "no data" : opts.unit ? esc(v + opts.unit) : fmt(v)}</td></tr>`).join("") + "</tbody>";
    el.replaceChildren(svg, hidden);
  }

  function empty(el, text) { el.innerHTML = `<p class="st-empty">${esc(text)}</p>`; }

  // The range rose: the farthest ship per 22.5° sector, the neighborhood circle, and the coastline under it when the
  // station is in Charleston Harbor (harbor.json, the hero's public-domain shoreline).
  async function rose(el, r) {
    const S = 320, C = S / 2, R = 140;
    const far = Math.max(...r.sectors_km, 3);
    const step = far > 60 ? 20 : far > 30 ? 10 : far > 12 ? 5 : 2;
    const reach = Math.ceil(far / step) * step;
    const k = R / reach;                              // pixels per km
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", `0 0 ${S} ${S}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", `Range by direction. Farthest ${r.farthest_km ?? 0} km toward the ${r.farthest_toward || "–"}.`);
    const add = (tag, attrs, text) => {
      const e = document.createElementNS(NS, tag);
      for (const a in attrs) e.setAttribute(a, attrs[a]);
      if (text !== undefined) e.textContent = text;
      svg.appendChild(e); return e;
    };
    const [clat, clon] = r.centre, KX = Math.cos(clat * Math.PI / 180);
    try {
      const h = await (await fetch("/harbor.json")).json();
      const [x0, y0, x1, y1] = h.bbox;
      if (clon * 1e5 > x0 && clon * 1e5 < x1 && clat * 1e5 > y0 && clat * 1e5 < y1) {
        const px = (lon) => C + ((lon / 1e5 - clon) * KX * 111.32) * k;
        const py = (lat) => C - ((lat / 1e5 - clat) * 111.32) * k;
        add("rect", { width: S, height: S, class: "rose-land" });
        let d = "";
        for (const poly of h.water) for (const ring of poly) {
          d += `M${px(ring[0]).toFixed(1)},${py(ring[1]).toFixed(1)}`;
          for (let i = 2; i < ring.length; i += 2) d += `L${px(ring[i]).toFixed(1)},${py(ring[i + 1]).toFixed(1)}`;
          d += "Z";
        }
        add("path", { d, class: "rose-water", "fill-rule": "evenodd" });
      }
    } catch (e) { /* no coastline: the rose alone */ }
    const rings = [];
    for (let km = step; km <= reach; km += step) { add("circle", { cx: C, cy: C, r: km * k, class: "rose-ring" }); rings.push(km); }
    // Ring labels along the northeast diagonal, clear of the N: every other ring counted from the outermost, each on a
    // halo of the page's colour so a wedge under it never hides it (the station page audit).
    const a = Math.PI / 4;
    rings.forEach((km, i) => { if ((rings.length - 1 - i) % 2 === 0)
      add("text", { x: C + km * k * Math.cos(a) + 3, y: C - km * k * Math.sin(a) - 3, class: "ch-label rose-label" }, `${km} km`); });
    let d = "";
    r.sectors_km.forEach((km, i) => {
      if (!km) return;
      const a0 = (i * 22.5 - 11.25 - 90) * Math.PI / 180, a1 = (i * 22.5 + 11.25 - 90) * Math.PI / 180, rr = km * k;
      d += `M${C},${C}L${(C + rr * Math.cos(a0)).toFixed(1)},${(C + rr * Math.sin(a0)).toFixed(1)}` +
           `A${rr.toFixed(1)},${rr.toFixed(1)} 0 0 1 ${(C + rr * Math.cos(a1)).toFixed(1)},${(C + rr * Math.sin(a1)).toFixed(1)}Z`;
    });
    if (d) add("path", { d, class: "rose-wedge" });
    add("circle", { cx: C, cy: C, r: Math.max(4, r.radius_km * k), class: "rose-hood" });
    add("text", { x: C, y: 14, "text-anchor": "middle", class: "ch-label" }, "N");
    el.replaceChildren(svg);
  }

  function checks(d) {
    const out = [];
    const today = d.days.length ? d.days[d.days.length - 1] : null;
    if (d.state === "not_connected") {
      out.push("The server has not heard from this station yet. Once AIS-catcher is set up with the station's line, "
               + "it shows here within a minute.");
    } else if (d.state !== "online") {
      out.push(`Last heard ${ago(d.last_heard)}. Check that the Pi has power and is online, then that AIS-catcher is running.`);
      out.push("A station counts as online once it has sent a good message in the last 10 minutes.");
    } else if (today && today.uptime !== null && today.uptime < 90) {
      out.push(`Online now, but today's uptime is ${today.uptime}%. Gaps usually mean the Pi lost power or its network for a while.`);
    }
    if (d.state === "online" && d.ships_last_hour === 0)
      out.push("No ships in the last hour. That can be a quiet harbor; if it lasts, check the antenna and its cable.");
    // All well: the status line above already says online and when last heard, so no section saying nothing.
    $("st-check-sec").hidden = !out.length;
    $("st-check").innerHTML = out.map((t) => `<li>${esc(t)}</li>`).join("");
  }

  async function load() {
    let d;
    try {
      const r = await fetch(api, { cache: "no-store" });
      if (r.status === 404) {
        $("st-name").textContent = "No such station";
        $("st-state").innerHTML = '<span class="state-dot" aria-hidden="true"></span><span>Not on the stream</span>';
        $("st-check").innerHTML = '<li>This address names no station on the stream. <a href="/#coverage">See every station</a>.</li>';
        $("st").setAttribute("aria-busy", "false");
        return;
      }
      if (!r.ok) throw new Error(r.status);
      d = await r.json();
    } catch (e) {
      $("st-check-sec").hidden = false;
      $("st-check").innerHTML = '<li>The server could not be read just now. <a href="/status">Server status</a></li>';
      return;
    }
    const tz = d.tz;
    const hourFmt = new Intl.DateTimeFormat("en-US", { hour: "numeric", timeZone: tz });
    const dayFmt = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
    const sinceFmt = new Intl.DateTimeFormat("en-US", { month: "long", day: "numeric", year: "numeric", timeZone: tz });
    const zoneName = new Intl.DateTimeFormat("en-US", { timeZone: tz, timeZoneName: "short" })
      .formatToParts(new Date()).find((p) => p.type === "timeZoneName")?.value || tz;

    document.title = `${d.name} · AISWire`;
    $("st-name").textContent = d.name;
    $("st-area").textContent = d.area || "";
    const st = $("st-state");
    st.className = `state ${d.state}`;
    st.querySelector("span:last-child").textContent = STATE[d.state] || d.state;
    $("st-heard").textContent = [d.last_heard ? `last heard ${ago(d.last_heard)}` : "",
      d.on_stream_since ? `on the stream since ${sinceFmt.format(new Date(d.on_stream_since))}` : ""].filter(Boolean).join(" · ");

    const figs = { uptime_30d: d.uptime_30d === null ? "–" : `${d.uptime_30d}%`, hours_on_watch: fmt(d.hours_on_watch),
                   streak_days: fmt(d.streak_days), ships_last_hour: fmt(d.ships_last_hour),
                   only_here_last_hour: fmt(d.only_here_last_hour) };
    for (const dd of $("st-figs").querySelectorAll("dd")) dd.textContent = figs[dd.dataset.k];
    // "Heard only here" means something once a second station is on the stream; with one it repeats the ships.
    fetch("/stations.json", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).then((list) => {
      $("st-figs").querySelector("[data-only-here]").hidden = !(list && list.stations && list.stations.length > 1);
    }).catch(() => {});
    // One definition for every live ship count on the site, said where the number is (Luis's Dec 23 list).
    const clock = (t) => new Date(t).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZoneName: "short" });
    $("st-defs").textContent = `Ships, last hour: different vessels this station heard in the last 60 minutes, as of ${clock(d.as_of)}`
      + (d.ships_counted_since ? `, counted since the server restarted at ${clock(d.ships_counted_since)}` : "")
      + ". The charts below count by clock hour and by day.";
    checks(d);

    $("st-24-note").textContent = `Messages and ships per hour, in the station's time (${zoneName}). The last bar is the hour under way.`
      + (d.on_stream_since && d.last_24h.length && d.last_24h.length < 24
        ? ` The charts begin at ${clock(d.on_stream_since)} on ${sinceFmt.format(new Date(d.on_stream_since))}, when this station started.` : "");
    if (d.last_24h.length) {
      const names = d.last_24h.map((h) => hourFmt.format(new Date(h.hour)));
      const lab = names.map((x, i) => (i % 6 === 0 ? x : ""));
      bars($("ch-msgs"), d.last_24h.map((h) => h.messages), lab, { names, label: "Messages this station heard per hour, last 24 hours (every type, before the stream's rules)", lastIsNow: true });
      if (d.last_24h.some((h) => h.ships !== null))
        bars($("ch-ships"), d.last_24h.map((h) => h.ships), lab, { names, label: "Different ships heard in each clock hour, last 24 hours", lastIsNow: true });
      else empty($("ch-ships"), "Ship counts start with the next minute's write; hours before counting began stay blank.");
    } else { empty($("ch-msgs"), "Nothing heard yet."); empty($("ch-ships"), "Nothing heard yet."); }

    if (d.days.length) {
      const every = Math.ceil(d.days.length / 6);
      const names = d.days.map((x) => dayFmt.format(new Date(x.day + "T00:00:00Z")));
      const lab = names.map((x, i) => (i % every === 0 ? x : ""));
      bars($("ch-uptime"), d.days.map((x) => x.uptime), lab, { names, maxBar: 44, label: "Uptime by day", max: 100, unit: "%", rule: 90, ruleLabel: "90%", lastIsNow: true });
      if (d.days.some((x) => x.ships !== null))
        bars($("ch-days"), d.days.map((x) => x.ships), lab, { names, maxBar: 44, label: "Ships by day", lastIsNow: true });
      else empty($("ch-days"), "No day counted yet.");
    } else { empty($("ch-uptime"), "No full day yet."); empty($("ch-days"), "No full day yet."); }

    if (d.busiest_hours.some((v) => v > 0)) {
      const names = d.busiest_hours.map((_, h) => (h === 0 ? "12 AM" : h < 12 ? `${h} AM` : h === 12 ? "12 PM" : `${h - 12} PM`));
      const every = $("ch-busy").clientWidth < 600 ? 6 : 3;
      const lab = names.map((x, h) => (h % every === 0 ? x : ""));
      bars($("ch-busy"), d.busiest_hours, lab, { names, label: "Messages by hour of the day", w: 1040, h: 160 });
    } else empty($("ch-busy"), "Not enough yet.");

    const c = d.checks;
    if (c) {
      const over = c.since ? `Since ${sinceFmt.format(new Date(c.since))}` : "Last 30 days";
      $("st-rules").innerHTML = '<dl class="st-facts">' +
        `<div><dt>Messages checked <span class="quiet">${esc(over)}</span></dt><dd>${fmt(c.checked)}</dd></div>` +
        `<div><dt>Left out: no such MMSI</dt><dd>${fmt(c.bad_mmsi)}</dd></div>` +
        `<div><dt>Left out: impossible jump</dt><dd>${fmt(c.jump)}</dd></div>` +
        `<div><dt>Passed</dt><dd>${c.kept_pct === null ? "–" : `${esc(c.kept_pct)}%`}</dd></div></dl>`;
    } else {
      $("st-rules").innerHTML = '<p class="st-empty">Nothing checked yet. The counts start with the next minute\'s write.</p>';
    }

    const r = d.range;
    if (r && r.placed > 0) {
      await rose($("st-rose"), r);
      $("st-range-facts").innerHTML =
        `<div><dt>Typical</dt><dd>${esc(r.typical_km)} km</dd></div>` +
        `<div><dt>9 in 10 within</dt><dd>${esc(r.p90_km)} km</dd></div>` +
        `<div><dt>Farthest</dt><dd>${esc(r.farthest_km)} km <span class="quiet">toward the ${esc(r.farthest_toward)}</span></dd></div>` +
        `<div><dt>Positions placed</dt><dd>${fmt(r.placed)}</dd></div>`;
    } else {
      empty($("st-rose"), r ? "No ship has been placed yet. Range fills in as ships report positions."
                            : "Range shows once the operator has set the station's point. The point itself is never published.");
      $("st-range-note").hidden = !r;
      $("st-range-facts").hidden = true;
    }
    $("st").setAttribute("aria-busy", "false");
  }
  load();
  setInterval(load, 60000);
})();
