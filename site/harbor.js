// SPDX-License-Identifier: AGPL-3.0-or-later
// The hero: Charleston Harbor replayed from real AIS (NOAA MarineCadastre, Oct 12 2024, public domain) on the real
// shoreline (Census TIGER area water + Natural Earth land, public domain). Each position report pings on the chart and
// prints in the message column in AISStream's JSON shape. Nothing here is invented: every ship, track and time is
// from the record. Under reduced motion it draws one still frame.
(() => {
  const canvas = document.getElementById("harbor");
  const tape = document.getElementById("tape");
  const clock = document.getElementById("replay-clock");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const SPEED = 90;                 // replay seconds per real second
  const TRAIL = 22 * 60;            // seconds of track drawn behind a ship
  // NOAA's record has gaps. Two reports further apart than this are never joined by a line (it would cut across
  // land at a bend), and a ship unheard for longer than this is not drawn until she is heard again.
  const GAP = 240;
  const START = 115 * 60;           // open at 13:55Z (09:55 EDT), as the morning traffic builds
  // Colours come from the canvas itself, so the chart follows the theme (night in dark, paper chart by day).
  const css = (n) => getComputedStyle(canvas).getPropertyValue(n).trim();
  const KX = Math.cos(32.77 * Math.PI / 180);
  let data, ships = [], W = 0, H = 0, dpr = 1, scale = 1, ox = 0, oy = 0, base = null;
  let lastShip = null, simT = START, last = 0, running = false, visible = true, pings = [], lastTape = 0, pinned = null;

  const px = (lon) => ox + (lon / 1e5) * KX * scale;
  const py = (lat) => oy - (lat / 1e5) * scale;

  function layout() {
    const r = canvas.getBoundingClientRect();
    dpr = Math.min(devicePixelRatio || 1, 2); W = r.width; H = r.height;
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    const wide = W > 900;
    // The harbor's middle (Fort Sumter to the Ravenel Bridge) sits right of the words on wide screens, centred on phones.
    const cLon = -79.885, cLat = 32.765;
    const spanLon = wide ? 0.27 : 0.17;                       // degrees of longitude across the canvas
    scale = W / (spanLon * KX);
    const fx = wide ? 0.62 : 0.5, fy = wide ? 0.5 : 0.58;
    ox = W * fx - cLon * KX * scale; oy = H * fy + cLat * scale;
    drawBase();
  }

  function ring(c, flat) {
    c.moveTo(px(flat[0]), py(flat[1]));
    for (let i = 2; i < flat.length; i += 2) c.lineTo(px(flat[i]), py(flat[i + 1]));
    c.closePath();
  }

  function drawBase() {
    if (!data) return;
    base = document.createElement("canvas"); base.width = canvas.width; base.height = canvas.height;
    const b = base.getContext("2d"); b.setTransform(dpr, 0, 0, dpr, 0, 0);
    // The counties' water reaches three miles offshore, past every edge of the frame: land is what is not water.
    b.fillStyle = css("--land"); b.fillRect(0, 0, W, H);
    b.beginPath(); for (const poly of data.water) for (const r of poly) ring(b, r);
    // Stroke first, then fill: the fill covers the seams between neighbouring water polygons, leaving only the coast.
    b.lineWidth = 2; b.lineJoin = "round"; b.strokeStyle = css("--coast"); b.stroke();
    b.fillStyle = css("--night"); b.fill("evenodd");
    // Water and place names, the way a chart sets them: water in italic, land upright.
    const label = (txt, lon, lat, water, size = 12) => {
      b.font = `${water ? "italic " : ""}${water ? 400 : 500} ${size}px ${css("--body")}`;
      b.fillStyle = water ? css("--chart-water-name") : css("--chart-land-name");
      b.letterSpacing = water ? "0.06em" : "0.12em";
      const x = px(lon * 1e5);
      if (W > 900 && x < W * 0.4) return;   // under the words
      b.fillText(water ? txt : txt.toUpperCase(), x, py(lat * 1e5));
    };
    if (W > 900) {
      label("Charleston Harbor", -79.905, 32.758, true, 13);
      label("Cooper River", -79.925, 32.835, true);
      label("Wando River", -79.885, 32.845, true);
      label("Ashley River", -79.985, 32.80, true);
      label("Atlantic Ocean", -79.80, 32.70, true, 14);
      label("Charleston", -79.952, 32.785, false, 11);
      label("Mount Pleasant", -79.875, 32.81, false, 11);
      label("James Island", -79.955, 32.725, false, 11);
      label("Sullivan's Island", -79.86, 32.772, false, 11);
    } else {
      label("Charleston Harbor", -79.905, 32.758, true, 12);
      label("Charleston", -79.952, 32.787, false, 10);
    }
  }

  // Position of a ship at time t: the two reports around t, interpolated.
  function at(s, t) {
    const p = s.p; if (t < p[0][0] || t > p[p.length - 1][0] + 90) return null;
    let lo = 0, hi = p.length - 1;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (p[m][0] <= t) lo = m; else hi = m; }
    const a = p[lo], b = p[Math.min(lo + 1, p.length - 1)];
    if (b[0] - a[0] > GAP || b[6]) { if (t - a[0] > 90) return null; return { lon: a[1], lat: a[2], sog: a[3] / 10, cog: a[4] / 10 * Math.PI / 180, i: lo }; }
    const k = b[0] > a[0] ? Math.min(1, Math.max(0, (t - a[0]) / (b[0] - a[0]))) : 0;
    return { lon: a[1] + (b[1] - a[1]) * k, lat: a[2] + (b[2] - a[2]) * k, sog: a[3] / 10,
             cog: (b[0] > a[0] && (b[1] !== a[1] || b[2] !== a[2])) ? Math.atan2((b[1] - a[1]) * KX, b[2] - a[2]) : a[4] / 10 * Math.PI / 180,
             i: lo };
  }

  // Only ships the reader can see go into the column: not under the words on a wide screen, not off the edge.
  const inView = (x, y) => x > (W > 900 ? W * 0.42 : 8) && x < W - 8 && y > 8 && y < H - 8;
  const BIG = (s) => s.len >= 90 || ["cargo", "tanker", "passenger"].includes(s.kind);

  function frame(now) {
    if (!running) return;
    const dt = last ? Math.min(0.1, (now - last) / 1000) : 0; last = now;
    const before = simT; simT += dt * SPEED;
    if (simT > data.span) { simT = 0; pings = []; }
    draw(before, simT, now);
    requestAnimationFrame(frame);
  }

  function draw(t0, t1, now) {
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.drawImage(base, 0, 0); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const trailCol = css("--trail"), shipCol = css("--ship"), small = css("--small-craft"), ping = css("--ping");
    for (const s of ships) {
      const pos = at(s, t1); if (!pos) continue;
      // Trail: the reports of the last minutes, fading with age.
      const p = s.p; let j = pos.i;
      ctx.lineWidth = BIG(s) ? 2 : 1.2; ctx.lineCap = "round";
      let x1 = px(pos.lon), y1 = py(pos.lat);
      let tPrev = t1;
      // A report marked 1 in its seventh place starts a new run: the line to it would have crossed land.
      while (j >= 0 && t1 - p[j][0] < TRAIL && tPrev - p[j][0] <= GAP && !(j < pos.i && p[j + 1][6])) {
        const x0 = px(p[j][1]), y0 = py(p[j][2]); tPrev = p[j][0];
        ctx.globalAlpha = Math.max(0, 1 - (t1 - p[j][0]) / TRAIL) * (BIG(s) ? 0.75 : 0.45);
        ctx.strokeStyle = trailCol; ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke();
        x1 = x0; y1 = y0; j--;
      }
      ctx.globalAlpha = 1;
      // A new report between the last frame and this one: a ping, and its message in the column.
      for (let k = pos.i; k >= 0 && p[k][0] > t0; k--) {
        if (pos.sog > 0.5 && pings.length < 24) pings.push({ x: px(p[k][1]), y: py(p[k][2]), born: now, big: BIG(s) });
        if (s.name && pos.sog > 0.5 && inView(px(p[k][1]), py(p[k][2]))) report(s, p[k], now);
      }
      const x = px(pos.lon), y = py(pos.lat);
      if (BIG(s)) {
        const L = Math.max(9, Math.min(20, s.len / 13));
        ctx.save(); ctx.translate(x, y); ctx.rotate(pos.cog);
        ctx.fillStyle = shipCol; ctx.globalAlpha = pos.sog > 0.5 ? 1 : 0.55;
        ctx.beginPath(); ctx.moveTo(0, -L); ctx.lineTo(L * 0.38, L * 0.6); ctx.lineTo(0, L * 0.35); ctx.lineTo(-L * 0.38, L * 0.6); ctx.closePath(); ctx.fill();
        ctx.restore(); ctx.globalAlpha = 1;
        if (s.name && pos.sog > 0.5 && W > 900) {
          ctx.font = `500 11px ${css("--mono")}`; ctx.fillStyle = css("--ship-name"); ctx.letterSpacing = "0.02em";
          ctx.fillText(s.name, x + 12, y + 4);
        }
      } else {
        ctx.fillStyle = small; ctx.globalAlpha = pos.sog > 0.5 ? 0.9 : 0.4;
        ctx.beginPath(); ctx.arc(x, y, pos.sog > 0.5 ? 3 : 2, 0, Math.PI * 2); ctx.fill(); ctx.globalAlpha = 1;
      }
      if (pinned === s) {
        ctx.strokeStyle = ping; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.arc(x, y, 14, 0, Math.PI * 2); ctx.stroke();
      }
    }
    // Pings expand and fade over 1.4 s.
    pings = pings.filter((g) => now - g.born < 1400);
    for (const g of pings) {
      const k = (now - g.born) / 1400;
      ctx.strokeStyle = ping; ctx.globalAlpha = (1 - k) * (g.big ? 0.9 : 0.45); ctx.lineWidth = 1.2;
      ctx.beginPath(); ctx.arc(g.x, g.y, 3 + k * (g.big ? 22 : 12), 0, Math.PI * 2); ctx.stroke();
    }
    ctx.globalAlpha = 1;
    tick(t1);
  }

  function tick(t) {
    if (!clock) return;
    const d = new Date(Date.parse(data.t0) + t * 1000);
    clock.textContent = d.toLocaleString("en-US", { timeZone: "America/New_York", weekday: "short", month: "short",
      day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short" });
  }

  // One position report as AISStream sends it. Replayed from NOAA's record, so it carries no MetaData.Station:
  // live messages name the station that heard them.
  const esc = (v) => String(v).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c]);
  function message(s, r) {
    const d = new Date(Date.parse(data.t0) + r[0] * 1000);
    const utc = d.toISOString().replace("T", " ").replace(/\.\d+Z$/, " +0000 UTC");
    const k = (n) => `<span class="k">"${n}"</span>`, num = (v) => `<span class="n">${esc(v)}</span>`, str = (v) => `<span class="s">"${esc(v)}"</span>`;
    const lat = (r[2] / 1e5).toFixed(5), lon = (r[1] / 1e5).toFixed(5);
    return `{ ${k("MessageType")}: ${str("PositionReport")},\n` +
      `  ${k("MetaData")}: {\n` +
      `    ${k("MMSI")}: ${num(s.mmsi)},\n` +
      `    ${k("ShipName")}: ${str(s.name)},\n` +
      `    ${k("latitude")}: ${num(lat)},\n` +
      `    ${k("longitude")}: ${num(lon)},\n` +
      `    ${k("time_utc")}: ${str(utc)} },\n` +
      `  ${k("Message")}: { ${k("PositionReport")}: {\n` +
      `    ${k("Sog")}: ${num((r[3] / 10).toFixed(1))}, ${k("Cog")}: ${num((r[4] / 10).toFixed(1))},\n` +
      `    ${k("TrueHeading")}: ${num(r[5])} } } }`;
  }
  function report(s, r, now) {
    if (!tape || (pinned && pinned !== s) || now - lastTape < 1200) return;
    if (!pinned && s === lastShip && now - lastTape < 4000) return;
    lastTape = now; lastShip = s;
    const el = document.createElement("pre");
    el.innerHTML = message(s, r);
    if (!still) el.className = "in";
    tape.prepend(el);
    while (tape.children.length > 2) tape.lastElementChild.remove();
  }

  // Click or tap a ship to follow its messages; again, or elsewhere, to let go.
  canvas.addEventListener("click", (e) => {
    const r = canvas.getBoundingClientRect(), cx = e.clientX - r.left, cy = e.clientY - r.top;
    let best = null, bd = 18;
    for (const s of ships) {
      if (!s.name || !BIG(s)) continue;
      const pos = at(s, simT); if (!pos) continue;
      const d = Math.hypot(px(pos.lon) - cx, py(pos.lat) - cy); if (d < bd) { bd = d; best = s; }
    }
    pinned = best === pinned ? null : best;
    if (pinned) { const pos = at(pinned, simT); report(pinned, pinned.p[pos.i], Infinity); lastTape = 0; }
    if (still) draw(simT, simT, performance.now());
  });

  function start() {
    if (running || still || !visible || document.hidden) return;
    running = true; last = 0; requestAnimationFrame(frame);
  }
  function stop() { running = false; }

  fetch("/harbor.json").then((r) => r.json()).then((d) => {
    data = d; ships = d.ships;
    layout();
    if (still) {
      simT = START + 20 * 60; draw(simT - 20 * 60, simT, performance.now());
      const s = ships.find((x) => x.name && BIG(x) && at(x, simT)?.sog > 0.5);
      if (s) report(s, s.p[at(s, simT).i], Infinity);
    } else {
      // Fill the column with the last few reports before opening time, so it starts full.
      draw(START - 40, START, performance.now());
      start();
    }
    document.documentElement.classList.add("harbor-ready");
  }).catch(() => document.documentElement.classList.add("harbor-off"));

  const redraw = () => { if (data) { layout(); if (!running) draw(simT, simT, performance.now()); } };
  new ResizeObserver(redraw).observe(canvas);
  document.addEventListener("aiswire-theme", redraw);   // theme.js, when the visitor flips the switch
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", redraw);
  new IntersectionObserver(([e]) => { visible = e.isIntersecting; visible ? start() : stop(); }).observe(canvas);
  document.addEventListener("visibilitychange", () => (document.hidden ? stop() : start()));
})();
