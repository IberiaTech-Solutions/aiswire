// The script of /, kept out of the page so the site's CSP can refuse inline
// scripts (script-src 'self', the Dec 21, 2026 security audit).
  // The public station list: state, 7-day uptime, the last hour's ships, and how many hosts have offered.
  const STATE = { online: "Online", offline: "Offline", offline_days: "Offline for days", dead: "Not heard in a week",
                  not_connected: "Coming online" };
  const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  // The last list read, kept in this browser only (public data, never sent), so a failed read can show the last
  // known state, labelled with its time, instead of nothing.
  const LAST = "aiswire-stations";
  const fmt = (n) => (n === null ? "–" : esc(Number(n).toLocaleString("en-US")));
  const rows = (list) => list.map((s) =>
        `<tr><th scope="row">${s.slug ? `<a href="/stations/${esc(s.slug)}">${esc(s.name)}</a>` : esc(s.name)}<span class="area">${esc(s.area)}</span></th>` +
        `<td><span class="state ${esc(s.state)}"><span class="state-dot" aria-hidden="true"></span>${STATE[s.state] || esc(s.state)}</span></td>` +
        `<td class="num" data-label="Uptime, 7 days">${s.uptime_7d === null ? "–" : esc(s.uptime_7d) + "%"}</td>` +
        `<td class="num" data-label="Ships, last hour">${s.state === "not_connected" ? "–" : fmt(s.ships_last_hour)}</td>` +
        `<td class="num" data-label="Only this station">${s.state === "not_connected" ? "–" : fmt(s.only_here_last_hour)}</td></tr>`).join("");
  const clockAt = (t) => new Date(t).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZoneName: "short" });
  const asOf = (t) => new Date(t).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short" });
  async function stations() {
    const note = document.getElementById("stations-note");
    try {
      const r = await fetch("/stations.json", { cache: "no-store" });
      if (!r.ok) throw new Error(r.status);
      const d = await r.json();
      document.getElementById("station-rows").innerHTML = rows(d.stations) ||
        `<tr><td colspan="5" class="quiet">No station is on the stream right now.</td></tr>`;
      note.hidden = true;
      document.querySelector(".stations").classList.remove("stale");
      document.querySelector(".stations").classList.toggle("one", d.stations.length < 2);
      document.getElementById("stations-defs").textContent = `Ships, last hour: different vessels heard in the last 60 minutes, `
        + `as of ${clockAt(d.as_of)}` + (d.ships_counted_since ? `, counted since the server restarted at ${clockAt(d.ships_counted_since)}` : "")
        + `. Read once a minute. Uptime: the share of minutes `
        + `in the last 7 days with at least one good message.`;
      try { localStorage.setItem(LAST, JSON.stringify({ at: Date.now(), stations: d.stations })); } catch {}
      const n = d.hosts_offered;
      document.getElementById("hosts-line").textContent = n === 0 ? "Near the water?"
        : `${n.toLocaleString("en-US")} ${n === 1 ? "person has" : "people have"} offered to host a station.`;
      // The hero's live line: only real numbers, only from stations online now; nothing when none is.
      const live = d.stations.filter((s) => s.state === "online" && s.ships_last_hour > 0);
      const line = document.getElementById("live-line");
      if (live.length) {
        const ships = (n) => `${n.toLocaleString("en-US")} ${n === 1 ? "ship" : "ships"}`;
        line.innerHTML = '<span class="live-dot" aria-hidden="true"></span><span>' + (live.length === 1
          ? `Live now: <strong>${ships(live[0].ships_last_hour)}</strong> heard in ${esc(live[0].area || "its harbor")} in the last 60 minutes, by ${esc(live[0].name)}, as of ${esc(clockAt(d.as_of))}.`
          : `Live now, ships heard in the last 60 minutes, as of ${esc(clockAt(d.as_of))}: ${live.map((s) => `${esc(s.area || s.name)} <strong>${s.ships_last_hour.toLocaleString("en-US")}</strong>`).join(" · ")}.`) + "</span>";
        line.hidden = false;
      } else line.hidden = true;
      for (const s of d.stations) {
        document.querySelectorAll(".map-station").forEach((el) => {
          if (el.querySelector(".map-name")?.textContent !== s.name) return;
          el.classList.toggle("on", s.state === "online");
          el.querySelector(".map-state").textContent = STATE[s.state] || "";
        });
      }
    } catch (e) {
      // The server can't be read. Show the last state this browser saw, labelled as such, or say plainly it's unknown.
      let last = null;
      try { last = JSON.parse(localStorage.getItem(LAST)); } catch {}
      document.getElementById("live-line").hidden = true;
      note.hidden = false;
      document.querySelectorAll(".map-station").forEach((el) => {
        el.classList.remove("on");
        el.querySelector(".map-state").textContent = "State unknown";
      });
      if (last?.stations?.length) {
        note.innerHTML = `<strong>The server can't be reached right now.</strong> This is the last known state, as of ${esc(asOf(last.at))}. <a href="/status">Server status</a>`;
        document.getElementById("station-rows").innerHTML = rows(last.stations);
        document.querySelector(".stations").classList.add("stale");
        document.querySelector(".stations").classList.toggle("one", last.stations.length < 2);
      } else {
        note.innerHTML = `<strong>The server can't be reached right now,</strong> so each station's state is unknown. It is checked again every minute. <a href="/status">Server status</a>`;
        document.querySelector("#station-rows td")?.replaceChildren("State unknown");
      }
    }
  }
  stations();
  setInterval(stations, 60000);

  // Days left on AISStream, in Eastern time.
  const end = new Date("2027-01-01T00:00:00-05:00"), days = Math.floor((end - Date.now()) / 86400000);
  document.getElementById("countdown").textContent = days > 1 ? `AISStream closes in ${days} days, on December 31.`
    : days === 1 ? "AISStream closes tomorrow, on December 31." : days === 0 ? "AISStream closes today." : "AISStream has closed. AISWire is running.";

  const copy = document.getElementById("copy");
  // The button's words change for the eye; the status line says it to a screen reader (the home page audit).
  const copyLabel = copy.querySelector(".copy-label"), copyStatus = document.getElementById("copy-status");
  copy.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(document.getElementById("new-url").textContent); copyLabel.textContent = "Copied"; copyStatus.textContent = "Address copied."; }
    catch (e) { copyLabel.textContent = "Select it"; copyStatus.textContent = "Couldn't copy. Select the address and copy it."; }
    setTimeout(() => { copyLabel.textContent = "Copy"; copyStatus.textContent = ""; }, 1600);
  });

  // Language tabs.
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  function choose(tab) {
    for (const t of tabs) {
      const on = t === tab;
      t.setAttribute("aria-selected", on); t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
    }
    tab.focus();
  }
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => choose(t));
    t.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight") choose(tabs[(i + 1) % tabs.length]);
      if (e.key === "ArrowLeft") choose(tabs[(i - 1 + tabs.length) % tabs.length]);
    });
  });

