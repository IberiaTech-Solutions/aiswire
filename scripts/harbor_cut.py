# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cut one day of NOAA's AIS (MarineCadastre.gov, public domain) down to Charleston Harbor, for the home page's replay.

    python3 scripts/harbor_cut.py AIS_2024_10_12.zip /tmp/chs_raw.json

The day file comes from https://coast.noaa.gov/htdata/CMSP/AISDataHandler/2024/AIS_2024_10_12.zip (about 350 MB).
It is not kept in this repo; only site/harbor.json, built from this cut by scripts/build_harbor.py, is.
"""
import csv, io, sys, zipfile, json
src, out = sys.argv[1], sys.argv[2]
S, N, W, E = 32.62, 32.92, -80.02, -79.70
rows = []
with zipfile.ZipFile(src) as z:
    with z.open(z.namelist()[0]) as f:
        for r in csv.DictReader(io.TextIOWrapper(f, "utf-8")):
            try:
                la, lo = float(r["LAT"]), float(r["LON"])
            except ValueError:
                continue
            if S <= la <= N and W <= lo <= E:
                rows.append(r)
json.dump(rows, open(out, "w"))
print(len(rows), "rows,", len({r["MMSI"] for r in rows}), "vessels")
