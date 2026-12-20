#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draw the coverage map on aiswire.com from public-domain land (data/land-southeast.json, Natural Earth 1:10m).

The map is inline SVG written into site/index.html between <!-- map:start --> and <!-- map:end -->, so it takes the
page's colours in light and dark and makes no request to any map service. Stations come from STATIONS below: a
station is drawn only once it exists. Run: python3 scripts/build_map.py
"""
import json
import math
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
LAND = ROOT / "data" / "land-southeast.json"
PAGE = ROOT / "site" / "index.html"

# Two frames: the wide one (tablet and up) shows the Southeast coast; the phone's is closer, so names stay readable.
FRAMES = {
    "wide": dict(W=-84.6, E=-74.2, S=30.0, N=35.6, font=1.0,
                 places=[("Savannah", 32.08, -81.09, "left"), ("Jacksonville", 30.33, -81.66, "left"),
                         ("Wilmington", 34.23, -77.94, "right"), ("Atlantic Ocean", 31.0, -77.0, "mid")]),
    "phone": dict(W=-82.0, E=-77.4, S=31.3, N=34.5, font=2.2,
                  places=[("Savannah", 32.08, -81.09, "left"), ("Wilmington", 34.23, -77.94, "left"),
                          ("Atlantic Ocean", 31.85, -78.7, "mid")]),
}
WIDTH = 880
STATIONS = [("Charleston 1", 32.7765, -79.9311)]


def build(kind: str, rings: list) -> str:
    f = FRAMES[kind]
    W, E, S, N, z = f["W"], f["E"], f["S"], f["N"], f["font"]
    k = math.cos(math.radians((S + N) / 2))
    scale = WIDTH / ((E - W) * k)
    height = round((N - S) * scale)

    def xy(lon: float, lat: float) -> tuple[float, float]:
        return (lon - W) * k * scale, (N - lat) * scale

    def ring_path(ring: list) -> str:
        out, last = [], None
        for lon, lat in ring:
            x, y = xy(lon, lat)
            # Clamping to a margin around the frame keeps the land's fill right and drops what can't be seen.
            x, y = max(-40.0, min(WIDTH + 40.0, x)), max(-40.0, min(height + 40.0, y))
            if last and abs(x - last[0]) < 1.6 and abs(y - last[1]) < 1.6:
                continue
            out.append(f"{x:.0f} {y:.0f}")
            last = (x, y)
        return ("M" + "L".join(out) + "Z") if len(out) > 3 else ""

    land = "".join(p for p in (ring_path(r) for r in rings) if p)
    title = "Map of the US Southeast coast with AISWire\'s station at Charleston"
    parts = [
        f'<svg class="map map-{kind}" viewBox="0 0 {WIDTH} {height}" role="img" aria-label="{title}">',
        f'<rect class="map-water" width="{WIDTH}" height="{height}"/>',
        f'<path class="map-land" d="{land}"/>',
    ]
    for name, lat, lon, side in f["places"]:
        x, y = xy(lon, lat)
        if side == "mid":
            parts.append(f'<text class="map-sea" x="{x:.0f}" y="{y:.0f}" text-anchor="middle">{name}</text>')
            continue
        anchor, dx = ("end", -9 * z) if side == "left" else ("start", 9 * z)
        parts.append(f'<circle class="map-place" cx="{x:.1f}" cy="{y:.1f}" r="{3 * z:.1f}"/>'
                     f'<text class="map-label" x="{x + dx:.0f}" y="{y + 5 * z:.0f}" text-anchor="{anchor}">{name}</text>')
    for name, lat, lon in STATIONS:
        x, y = xy(lon, lat)
        r = 7 * min(z, 1.8)
        parts.append(f'<g class="map-station"><circle class="map-ping" cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}"/>'
                     f'<circle class="map-dot" cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}"/>'
                     f'<text class="map-name" x="{x + 16 * z:.0f}" y="{y - 3 * z:.0f}">{name}</text>'
                     f'<text class="map-state" x="{x + 16 * z:.0f}" y="{y + 18 * z:.0f}">Charleston Harbor</text></g>')
    parts.append("</svg>")
    return "".join(parts)


def main() -> None:
    page = PAGE.read_text()
    rings = json.loads(LAND.read_text())["rings"]
    svg = build("wide", rings) + build("phone", rings)
    new, n = re.subn(r"<!-- map:start -->.*?<!-- map:end -->", lambda _: f"<!-- map:start -->{svg}<!-- map:end -->",
                     page, flags=re.S)
    if n != 1:
        raise SystemExit("site/index.html needs one <!-- map:start --><!-- map:end --> pair")
    PAGE.write_text(new)
    print(f"map: wide and phone frames, {len(svg) // 1024} KB inline")


if __name__ == "__main__":
    main()
