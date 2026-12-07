"""Add public low-clearance data to Streets.maxheight_m (minimum of the OSM
maxheight tag and these sources). Run after 02_build_streets.py, before
04_build_network.py.

  python 14_clearances.py [--refresh]

Sources (cached in data/clearance/, re-downloaded with --refresh):
  bcc  Brisbane City Council "Road height restrictions" (Brisbane Open Data,
       road-restrictions): signed clearance <= 4.6 m of BCC-owned structures
       over roads in the Brisbane LGA (points on the road underneath).
  qr   Brisbane City Council "road-restrictions-qr": Queensland Rail bridges
       < 4.6 m over Brisbane roads (points, with the street name).
  tmr  TMR "Structure clearance" (QLD spatial-gis StateRoadInformation
       MapServer layers 21 (< 4.6 m) and 22 (4.6-5.4 m)): state-controlled
       structures. A record is used only when it names a road passing
       underneath (over_roads); the rest are bridges over water/rail.
Matching (conservative, so a stray match never blocks a normal road):
  points: Streets edges within POINT_TOL_M that are not bridges; when the
          record names a street, only edges with that name (first word);
          otherwise only the nearest edge.
  tmr:    non-bridge edges that cross the structure line (within 5 m) and
          do not run along it.
Writes build_logs/clearance_match.csv (one row per record and what it matched).
"""
import argparse
import csv
import json
import os
import sys

import arcpy
import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

DIR = os.path.join(C.DATA, "clearance")
BCC = "https://data.brisbane.qld.gov.au/api/explore/v2.1/catalog/datasets/{}/exports/geojson"
TMR = ("https://spatial-gis.information.qld.gov.au/arcgis/rest/services/"
       "Transportation/StateRoadInformation/MapServer/{}/query?where=1%3D1"
       "&outFields=*&returnGeometry=true&outSR=4326&f=json")
POINT_TOL_M = 20
LINE_TOL_M = 5
ALONG_MAX_M = 40
END_M = 8
OUT_CSV = os.path.join(C.LOG_DIR, "clearance_match.csv")
GEO = arcpy.SpatialReference(4326)
OUT = arcpy.SpatialReference(C.OUT_WKID)


def fetch(refresh):
    os.makedirs(DIR, exist_ok=True)
    files = {f"{d}.geojson": BCC.format(d)
             for d in ("road-restrictions", "road-restrictions-qr")}
    files.update({f"tmr_clearance_L{n}.json": TMR.format(n) for n in (21, 22)})
    for name, url in files.items():
        p = os.path.join(DIR, name)
        if refresh or not os.path.exists(p):
            r = requests.get(url, timeout=180)
            r.raise_for_status()
            with open(p, "w", encoding="utf-8") as f:
                f.write(r.text)


def load(name):
    with open(os.path.join(DIR, name), encoding="utf-8-sig") as f:
        return json.load(f)


def in_bbox(x, y):
    W, S, E, N = C.BBOX
    return W <= x <= E and S <= y <= N


def records():
    """[{src, id, label, clr, geom (projected), street}]"""
    out = []
    for ft in load("road-restrictions.geojson")["features"]:
        p = ft["properties"]
        clr = p.get("signed_clearance_min") or 0
        x, y = ft["geometry"]["coordinates"]
        if clr > 0 and in_bbox(x, y):
            out.append({"src": "bcc", "id": p.get("restriction_id"),
                        "label": p.get("description", ""), "clr": clr,
                        "pt": (x, y), "street": ""})
    for ft in load("road-restrictions-qr.geojson")["features"]:
        p = ft["properties"]
        clr = p.get("road_clearance_m") or 0
        x, y = ft["geometry"]["coordinates"]
        if clr > 0 and in_bbox(x, y):
            out.append({"src": "qr", "id": f"QR-{p.get('street')}",
                        "label": f"{p.get('street')}, {p.get('suburb')}",
                        "clr": clr, "pt": (x, y),
                        "street": p.get("street") or ""})
    seen = set()
    for n in (21, 22):
        for ft in load(f"tmr_clearance_L{n}.json").get("features", []):
            a = ft["attributes"]
            paths = (ft.get("geometry") or {}).get("paths")
            if not paths or not (a.get("over_roads") or "").strip():
                continue
            if not in_bbox(a["longitude"], a["latitude"]):
                continue
            key = (a["structure_id"], a["vertical_clearance_m"])
            if key in seen:
                continue
            seen.add(key)
            out.append({"src": "tmr", "id": a["structure_id"],
                        "label": f"{a['structure_name']} (over "
                                 f"{a['over_roads']})",
                        "clr": a["vertical_clearance_m"], "paths": paths,
                        "street": ""})
    return out


def word(s):
    s = (s or "").lower().replace("subway", "").strip()
    return s.split()[0] if s.split() else ""


def crosses_inside(edge, struct, end_m=END_M):
    """The edge passes under the structure: it meets the structure line
    (within LINE_TOL_M) at a point that is not at the structure's ends,
    where only its own approach roads join."""
    near = edge.intersect(struct.buffer(LINE_TOL_M), 2)
    if near.length == 0:
        return False
    mid = near.positionAlongLine(0.5, True)
    m = struct.measureOnLine(mid)
    return end_m < m < struct.length - end_m


def match(recs):
    edges = {}
    with arcpy.da.SearchCursor(C.STREETS, ["OID@", "SHAPE@", "name",
                                           "bridge"]) as cur:
        for oid, g, nm, br in cur:
            edges[oid] = (g, nm or "", br == 1)
    lyr = arcpy.management.MakeFeatureLayer(C.STREETS, "clr_streets",
                                            "bridge <> 1 OR bridge IS NULL")[0]
    hits = {}
    for r in recs:
        if "pt" in r:
            g = arcpy.PointGeometry(arcpy.Point(*r["pt"]), GEO).projectAs(OUT)
        else:
            arr = arcpy.Array([arcpy.Array([arcpy.Point(*p) for p in path])
                               for path in r["paths"]])
            g = arcpy.Polyline(arr, GEO).projectAs(OUT)
        tol = POINT_TOL_M if "pt" in r else LINE_TOL_M
        arcpy.management.SelectLayerByLocation(lyr, "WITHIN_A_DISTANCE", g,
                                               f"{tol} Meters")
        cand = [o for (o,) in arcpy.da.SearchCursor(lyr, ["OID@"])]
        if "pt" in r:
            want = word(r["street"])
            named = [o for o in cand if want and word(edges[o][1]) == want]
            if named:
                cand = named
            elif cand:
                cand = [min(cand, key=lambda o: edges[o][0].distanceTo(g))]
        else:
            buf = g.buffer(10)
            own = word(r["label"])
            cand = [o for o in cand
                    if edges[o][0].intersect(buf, 2).length <= ALONG_MAX_M
                    and word(edges[o][1]) != own
                    and crosses_inside(edges[o][0], g)]
        hits[id(r)] = cand
    return edges, hits


def apply(recs, edges, hits):
    lim = {}
    for r in recs:
        for o in hits[id(r)]:
            if o not in lim or r["clr"] < lim[o][0]:
                lim[o] = (r["clr"], r["src"])
    n = 0
    with arcpy.da.UpdateCursor(C.STREETS, ["OID@", "maxheight_m",
                                           "height_src"]) as cur:
        for oid, h, s in cur:
            if oid in lim and (not h or h <= 0 or lim[oid][0] < h):
                cur.updateRow([oid, lim[oid][0], lim[oid][1]])
                n += 1
    os.makedirs(C.LOG_DIR, exist_ok=True)
    with open(OUT_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["src", "id", "label", "clearance_m", "edges_matched",
                    "street_names"])
        for r in recs:
            hs = hits[id(r)]
            w.writerow([r["src"], r["id"], r["label"], r["clr"], len(hs),
                        "; ".join(sorted({edges[o][1] for o in hs}))])
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    arcpy.env.overwriteOutput = True
    fetch(a.refresh)
    recs = records()
    edges, hits = match(recs)
    n = apply(recs, edges, hits)
    from collections import Counter
    tot = Counter(r["src"] for r in recs)
    ok = Counter(r["src"] for r in recs if hits[id(r)])
    print("records:", dict(tot), "matched:", dict(ok),
          "edges updated:", n, "->", OUT_CSV)
    st = os.path.join(C.LOG_DIR, "build_stats.json")
    try:
        s = json.load(open(st))
        s["clearance_records"] = dict(tot)
        s["clearance_matched"] = dict(ok)
        s["clearance_edges_updated"] = n
        json.dump(s, open(st, "w"), indent=1)
    except OSError:
        pass


if __name__ == "__main__":
    main()
