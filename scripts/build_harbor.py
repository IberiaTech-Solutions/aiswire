# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build site/harbor.json, the home page's replay: Charleston Harbor's water (US Census TIGER/Line 2024 area water,
Charleston and Berkeley counties, public domain) and four hours of real AIS tracks (NOAA MarineCadastre, Oct 12, 2024,
public domain), with AISWire's suppression rule applied (docs/SUPPRESSION.md: MMSI 3669... and 111..., types 35 and 55)
and Navy, Coast Guard and NOAA ships left out by name too.

    python3 scripts/harbor_cut.py AIS_2024_10_12.zip /tmp/chs_raw.json
    python3 scripts/build_harbor.py /tmp/chs_raw.json site/harbor.json \
        tl_2024_45019_areawater.shp tl_2024_45015_areawater.shp

The shapefiles come from https://www2.census.gov/geo/tiger/TIGER2024/AREAWATER/ (tl_2024_45019_areawater.zip and
tl_2024_45015_areawater.zip). Private boats under 30 m keep no name. A moving report that falls on land is left out, and
a line between two reports that would cross land is marked so the page never draws it.
"""
import json, struct, sys, math
raw_path, out_path, *shps = sys.argv[1:]
W, E, S, N = -80.02, -79.66, 32.62, 32.90
T0, T1 = "2024-10-12T12:00:00", "2024-10-12T16:00:00"

def read_dbf(path):
    b = open(path, "rb").read()
    n, hl, rl = struct.unpack("<IHH", b[4:12]); fields = []; o = 32
    while b[o] != 0x0D:
        name = b[o:o+11].split(b"\0")[0].decode(); ln = b[o+16]; fields.append((name, ln)); o += 32
    recs = []
    for i in range(n):
        p = hl + i*rl + 1; r = {}
        for name, ln in fields:
            r[name] = b[p:p+ln].decode("latin-1").strip(); p += ln
        recs.append(r)
    return recs

def read_shp(path):
    b = open(path, "rb").read(); o = 100; polys = []
    while o < len(b):
        _, clen = struct.unpack(">II", b[o:o+8]); o += 8; rec = b[o:o+clen*2]; o += clen*2
        st = struct.unpack("<i", rec[:4])[0]
        if st != 5: polys.append(None); continue
        nparts, npts = struct.unpack("<ii", rec[36:44])
        parts = list(struct.unpack(f"<{nparts}i", rec[44:44+4*nparts])); po = 44+4*nparts
        pts = [struct.unpack("<dd", rec[po+16*k:po+16*k+16]) for k in range(npts)]
        parts.append(npts); polys.append([pts[parts[k]:parts[k+1]] for k in range(nparts)])
    return polys

KX = math.cos(math.radians(32.77))
def dp(pts, tol):
    if len(pts) < 4: return pts
    keep = [False]*len(pts); keep[0] = keep[-1] = True; stack = [(0, len(pts)-1)]
    while stack:
        a, z = stack.pop(); ax, ay = pts[a][0]*KX, pts[a][1]; zx, zy = pts[z][0]*KX, pts[z][1]
        dx, dy = zx-ax, zy-ay; L = math.hypot(dx, dy); best, bi = -1, -1
        for i in range(a+1, z):
            px, py = pts[i][0]*KX, pts[i][1]
            d = abs(dy*(px-ax) - dx*(py-ay)) / L if L > 1e-9 else math.hypot(px-ax, py-ay)
            if d > best: best, bi = d, i
        if best > tol: keep[bi] = True; stack += [(a, bi), (bi, z)]
    return [p for p, k in zip(pts, keep) if k]

def in_box(ring, pad=0.02):
    xs = [p[0] for p in ring]; ys = [p[1] for p in ring]
    return max(xs) >= W-pad and min(xs) <= E+pad and max(ys) >= S-pad and min(ys) <= N+pad


CW, CE, CS, CN = -80.10, -79.62, 32.58, 32.93     # the widest frame any screen draws, with room
def clip(ring):
    """Sutherland-Hodgman against the frame's box: a filled polygon keeps its shape inside, and nothing outside."""
    def cut(pts, inside, meet):
        out = []
        for i, cur in enumerate(pts):
            prev = pts[i - 1]
            if inside(cur):
                if not inside(prev): out.append(meet(prev, cur))
                out.append(cur)
            elif inside(prev): out.append(meet(prev, cur))
        return out
    def at_x(x):
        return lambda a, b: (x, a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0]))
    def at_y(y):
        return lambda a, b: (a[0] + (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]), y)
    pts = list(ring)
    for inside, meet in ((lambda p: p[0] >= CW, at_x(CW)), (lambda p: p[0] <= CE, at_x(CE)),
                         (lambda p: p[1] >= CS, at_y(CS)), (lambda p: p[1] <= CN, at_y(CN))):
        if not pts: break
        pts = cut(pts, inside, meet)
    return pts

q = lambda v: round(v * 1e5)
TOL = 0.00007   # about 7 m: narrow creeks keep their banks
water = []
for shp in shps:
    recs = read_dbf(shp[:-4] + ".dbf"); polys = read_shp(shp)
    for rec, poly in zip(recs, polys):
        if not poly: continue
        if int(rec.get("AWATER", "0") or 0) < 4000: continue       # only the smallest ponds
        rings = [dp(clip(r), TOL) for r in poly if in_box(r)]
        rings = [r for r in rings if len(r) >= 4]
        if rings: water.append([[c for p in r for c in (q(p[0]), q(p[1]))] for r in rings])
land = []   # the counties' water reaches past every edge of the frame: land is what is not water

rows = json.load(open(raw_path))
NAVY = ("USNS", "USCG", "USS ", "NOAA", "LEWIS AND CLARK")
# Government ships in this day's record that the MMSI and type rule alone does not catch, left out by number:
# MARAD's Ready Reserve ro-ros CAPE DECISION, CAPE DOMINGO, CAPE DOUGLAS and CAPE EDMONT; the Navy oiler JOSHUA HUMPHREYS;
# NOAA Ship THOMAS JEFFERSON; and two small survey boats (SURVEY VESSEL 3, SAFE BOAT) with consecutive numbers.
GOVERNMENT = {366698000, 366235000, 366670000, 366206000, 367862000, 369958000, 338422682, 338422684}
def excluded(r):
    m = r["MMSI"]
    return (len(m) == 9 and (m.startswith("3669") or m.startswith("111"))) or r["VesselType"] in ("35", "55") \
        or r["VesselName"].upper().startswith(NAVY) or int(m) in GOVERNMENT
def kind(t):
    t = int(t or 0)
    if 60 <= t <= 69: return "passenger"
    if 70 <= t <= 79: return "cargo"
    if 80 <= t <= 89: return "tanker"
    if t in (31, 32, 52): return "tug"
    if t == 50: return "pilot"
    if t == 37 or t == 36: return "pleasure"
    if t == 30: return "fishing"
    return "other"
from datetime import datetime
t0 = datetime.fromisoformat(T0)
ships = {}
for r in sorted(rows, key=lambda r: r["BaseDateTime"]):
    if not (T0 <= r["BaseDateTime"] < T1) or excluded(r): continue
    s = ships.setdefault(r["MMSI"], {"mmsi": int(r["MMSI"]), "name": r["VesselName"].strip(), "kind": kind(r["VesselType"]),
                                     "len": int(float(r["Length"] or 0)), "p": []})
    t = int((datetime.fromisoformat(r["BaseDateTime"]) - t0).total_seconds())
    if s["p"] and t - s["p"][-1][0] < 20: continue
    f = lambda k, d=0.0: float(r[k]) if r[k] not in ("", None) else d
    s["p"].append([t, q(f("LON")), q(f("LAT")), round(f("SOG")*10), round(f("COG")*10), int(f("Heading", 511))])
_rings = [r for poly in water for r in poly]
_boxes = [(min(r[0::2]), max(r[0::2]), min(r[1::2]), max(r[1::2])) for r in _rings]
def wet(x, y):
    n = 0
    for r, (x0, x1, y0, y1) in zip(_rings, _boxes):
        if not (x0 <= x <= x1 and y0 <= y <= y1): continue
        c = False; m = len(r) // 2
        for i in range(m):
            ax, ay = r[2*i], r[2*i+1]; j = (i - 1) % m; bx, by = r[2*j], r[2*j+1]
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax: c = not c
        if c: n += 1
    return n % 2 == 1
dropped = breaks = 0
for s in ships.values():
    # A moving report on land is a bad fix or a creek the Census doesn't draw: left out. Moored at a wharf stays.
    keep = [r for r in s["p"] if r[3] < 15 or wet(r[1], r[2])]
    dropped += len(s["p"]) - len(keep); s["p"] = keep
    # A straight line between two reports that crosses land is never drawn: the later report starts a new run.
    for a_, b_ in zip(keep, keep[1:]):
        if any(not wet(a_[1] + (b_[1]-a_[1]) * k / 8, a_[2] + (b_[2]-a_[2]) * k / 8) for k in range(1, 8)):
            b_.append(1); breaks += 1
print("moving reports on land dropped", dropped, "; runs broken where a line would cross land", breaks)
out = []
for s in ships.values():
    if len(s["p"]) < 3: continue
    if s["kind"] in ("pleasure", "fishing", "other") and s["len"] < 30:
        s["name"] = ""                                   # private boats: no names on the page
    out.append(s)
doc = {"source": {"ais": "NOAA Office for Coastal Management, MarineCadastre.gov AIS, 2024-10-12 (public domain)",
                  "water": "US Census Bureau TIGER/Line 2024 area water, Charleston and Berkeley counties (public domain)"},
       "bbox": [q(W), q(S), q(E), q(N)], "t0": T0 + "Z", "span": int((datetime.fromisoformat(T1) - t0).total_seconds()),
       "land": land, "water": water, "ships": out}
json.dump(doc, open(out_path, "w"), separators=(",", ":"))
moving = sum(1 for s in out if max(p[3] for p in s["p"]) > 20)
print(f"water polys {len(water)}, land rings {len(land)}, ships {len(out)} (moving {moving}), points {sum(len(s['p']) for s in out)}")
