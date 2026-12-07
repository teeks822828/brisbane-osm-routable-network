"""Step 4c (optional): fit the road-class traffic factors from TMR data only.

  python 08_fit_tmr.py            -> data/traffic_params.json

Roads covered by a TMR Bluetooth link get that link's own observed profile
(07_traffic.py). Every other road gets a class profile:

    travel-time multiplier m[k] = a_g + b_g * c[k]

where c[k] is the TMR congestion index for the slot (median over the TMR
links of observed / free-flow - 1, motorway or arterial shape) and a_g, b_g
are per road group (traffic_model.GROUPS).

This script fits a_g, b_g by least squares on the TMR links themselves: for
every mapped link (data/tmr/link_edges.json from `07_traffic.py map`) and
every weekday 15-minute slot with data,

    m_link[k] = TMR observed seconds[k] / our free-flow seconds on the link

and the link counts for the road group that makes up most of its length.
Groups with fewer than MIN_LINKS links (secondary, tertiary, local
streets and the CBD in the 2023 data) use a fallback (FALLBACK below). a_tmr = 1.0: TMR-covered roads use
the TMR times as observed.

Inputs: data/tmr/link_profiles.json (06_tmr_profiles.py),
        data/tmr/link_edges.json (07_traffic.py map), Transport/Streets.
"""
import json
import os
import sys
from collections import defaultdict

import arcpy
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402
import traffic_model as TM  # noqa: E402

TMR_JSON = os.path.join(C.DATA, "tmr", "link_profiles.json")
LINK_EDGES = os.path.join(C.WORK_DATA, "tmr", "link_edges.json")
OUT = os.path.join(C.DATA, "traffic_params.json")
REPORT = os.path.join(C.LOG_DIR, "traffic_fit.json")
MIN_LINKS = 5
# groups without enough TMR links borrow from the next arterial class up
# (secondary <- primary, tertiary <- secondary); CBD streets behave like
# the arterials around them; local streets keep the model default
# (posted speed, mild peak effect)
FALLBACK = {"secondary": "primary", "tertiary": "secondary", "cbd": "primary",
            "local": None}
GEO = arcpy.SpatialReference(C.GEO_WKID)


def read_streets():
    out = {}
    with arcpy.da.SearchCursor(C.STREETS, ["OID@", "highway", "length_m",
                                           "SHAPE@XY"],
                               spatial_reference=GEO) as cur:
        for oid, hw, ln, xy in cur:
            out[oid] = (hw, ln or 0.0, xy)
    return out


def link_group(edges, st):
    w = defaultdict(float)
    mwy = tot = 0.0
    for oid, _, frac in edges:
        if oid not in st:
            continue
        hw, ln, (x, y) = st[oid]
        L = ln * (frac or 1.0)
        w[TM.group_of(hw, x, y)] += L
        tot += L
        if hw in TM.MWY:
            mwy += L
    if not w:
        return None, None
    return max(w, key=w.get), ("mwy" if tot and mwy / tot >= 0.5 else "art")


def main():
    links = json.load(open(TMR_JSON))
    mapped = {k: v for k, v in json.load(open(LINK_EDGES)).items()
              if v["ok"]}
    st = read_streets()
    info = {lk: link_group(m["edges"], st) for lk, m in mapped.items()}
    shapes = {}
    for kind in ("mwy", "art"):
        shapes[kind] = TM.congestion_shape(
            [(links[lk]["wkday_s"], links[lk]["ff_s"])
             for lk, (g, k) in info.items() if k == kind])
    rows = defaultdict(list)          # group -> [(c, m)]
    nlinks = defaultdict(int)
    for lk, m in mapped.items():
        g, kind = info[lk]
        if g is None or not m["ff_min"]:
            continue
        ours = m["ff_min"] * 60.0
        obs = links[lk]["wkday_s"]
        pts = [(shapes[kind][k], t / ours) for k, t in enumerate(obs) if t > 0]
        if pts:
            rows[g].extend(pts)
            nlinks[g] += 1
    params = {"a_tmr": 1.0}
    report = {}
    for g in TM.GROUPS:
        if nlinks[g] >= MIN_LINKS:
            c = np.array([p[0] for p in rows[g]])
            y = np.array([p[1] for p in rows[g]])
            A = np.vstack([np.ones_like(c), c]).T
            a, b = np.linalg.lstsq(A, y, rcond=None)[0]
            b = max(0.0, float(b))
            a = float(np.mean(y - b * c)) if b == 0.0 else float(a)
            params[g] = [round(a, 4), round(b, 4)]
            resid = y - (a + b * c)
            report[g] = {"links": nlinks[g], "points": len(y),
                         "a": params[g][0], "b": params[g][1],
                         "rmse": round(float(np.sqrt(np.mean(resid ** 2))), 4)}
    for g in TM.GROUPS:
        if g in params:
            continue
        src = FALLBACK.get(g)
        params[g] = list(params[src]) if src in params else \
            list(TM.DEFAULT_PARAMS[g])
        report[g] = {"links": nlinks[g],
                     "fallback": src if src in params else "default",
                     "a": params[g][0], "b": params[g][1]}
    os.makedirs(C.LOG_DIR, exist_ok=True)
    json.dump(params, open(OUT, "w"), indent=1)
    json.dump(report, open(REPORT, "w"), indent=1)
    print(json.dumps(report, indent=1))
    print("->", OUT)


if __name__ == "__main__":
    main()
