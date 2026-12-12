"""Step 4b: historical traffic tables for BrisbaneOSM_ND (Network Analyst DailyProfiles
model, as in the Network Analyst tutorial data), from TMR Bluetooth link
travel times (2022-23 release, Feb-Jul 2023 months).

  python 07_traffic.py map      route every TMR link on the free-flow
                                network -> data/tmr/link_edges.json and
                                BrisbaneOSM.gdb/TMR_Links (for the map)
  python 07_traffic.py tables   write BrisbaneOSM.gdb/DailyProfiles and
                                Streets_DailyProfiles using
                                data/traffic_params.json (or the defaults)

Then rebuild the network (04_build_network.py adds the TrafficData config
and the time-aware TravelTime attribute when the tables exist).
"""
import json
import math
import os
import sys
from collections import defaultdict

import arcpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402
import traffic_model as TM  # noqa: E402

TMR_JSON = os.path.join(C.DATA, "tmr", "link_profiles.json")
LINK_EDGES = os.path.join(C.WORK_DATA, "tmr", "link_edges.json")
PARAMS = os.path.join(C.DATA, "traffic_params.json")
PROFILES = os.path.join(C.GDB, "DailyProfiles")
JOIN = os.path.join(C.GDB, "Streets_DailyProfiles")
TMR_FC = os.path.join(C.GDB, "TMR_Links")
MAJOR_SQL = ("highway IN ('motorway','motorway_link','trunk','trunk_link',"
             "'primary','primary_link','secondary','secondary_link',"
             "'tertiary','tertiary_link')")
FF_RATIO_OK = (0.45, 2.5)    # TMR free-flow / our free-flow
DETOUR_OK = 1.8              # our route km / straight-line km
GEO = arcpy.SpatialReference(C.GEO_WKID)
OUT = arcpy.SpatialReference(C.OUT_WKID)


def slot_field(k: int) -> str:
    m = k * 15
    return f"SpeedFactor_{m // 60:02d}{m % 60:02d}"


def free_flow_mode():
    modes = arcpy.nax.GetTravelModes(C.ND)
    for name in ("Driving Time Free-flow", "Driving Time"):
        if name in modes:
            m = arcpy.nax.TravelMode(modes[name])
            return m
    raise RuntimeError("no driving travel mode on the network")


def mga(lon, lat):
    p = arcpy.PointGeometry(arcpy.Point(lon, lat), GEO).projectAs(OUT)
    return p.firstPoint.X, p.firstPoint.Y


def straight_km(a, b):
    return math.hypot((a[0] - b[0]) * 98.6, (a[1] - b[1]) * 111.0)


# ------------------------------------------------------------------ map
LEFT_OFFSETS_M = (0, 12, 25)   # retry with points nudged to the left side


def offset_left(o, d, m):
    """Shift both link ends m metres to the left of the o->d direction
    (traffic keeps left in Queensland, so this picks the correct
    carriageway of a divided road)."""
    if not m:
        return mga(*o), mga(*d)
    (x1, y1), (x2, y2) = mga(*o), mga(*d)
    dx, dy = x2 - x1, y2 - y1
    n = math.hypot(dx, dy) or 1.0
    lx, ly = -dy / n * m, dx / n * m
    return (x1 + lx, y1 + ly), (x2 + lx, y2 + ly)


def solve_links(links, offset_m):
    rt = arcpy.nax.Route(C.ND)
    rt.travelMode = free_flow_mode()
    rt.returnRouteEdges = True
    rt.returnDirections = False
    rt.searchQuery = [["Streets", MAJOR_SQL]]
    rt.searchTolerance = 150
    rt.searchToleranceUnits = arcpy.nax.DistanceUnits.Meters
    with rt.insertCursor(arcpy.nax.RouteInputDataType.Stops,
                         ["Name", "RouteName", "Sequence",
                          "SHAPE@XY"]) as cur:
        for lk, v in links.items():
            a, b = offset_left(v["origin"], v["dest"], offset_m)
            cur.insertRow(["o", lk, 1, a])
            cur.insertRow(["d", lk, 2, b])
    res = rt.solve()
    imp = rt.travelMode.impedance
    routes = {}
    for oid, name, mins, km_, shp in res.searchCursor(
            arcpy.nax.RouteOutputDataType.Routes,
            ["ObjectID", "Name", "Total_Minutes", "Total_Kilometers",
             "SHAPE@"]):
        routes[oid] = {"name": name, "ff_min": mins, "km": km_,
                       "shape": shp, "edges": []}
    for rid, soid, fp, tp in res.searchCursor(
            arcpy.nax.RouteOutputDataType.RouteEdges,
            ["RouteID", "SourceOID", "FromPosition", "ToPosition"]):
        if rid in routes:
            routes[rid]["edges"].append([int(soid),
                                         "FT" if tp >= fp else "TF",
                                         round(abs(tp - fp), 4)])
    out = {}
    for r in routes.values():
        v = links[r["name"]]
        ratio = (v["ff_s"] / 60) / r["ff_min"] if r["ff_min"] else 0
        detour = r["km"] / max(0.05, straight_km(v["origin"], v["dest"]))
        reason = ""
        if detour > DETOUR_OK:
            reason = f"route {detour:.1f}x straight line (snap/U-turn)"
        elif not FF_RATIO_OK[0] <= ratio <= FF_RATIO_OK[1]:
            reason = f"free-flow ratio {ratio:.2f} out of range"
        out[r["name"]] = {"ok": not reason, "reason": reason,
                          "ff_min": r["ff_min"], "km": r["km"],
                          "ratio": round(ratio, 3), "edges": r["edges"],
                          "offset_m": offset_m, "shape": r["shape"]}
    return out


def map_links():
    arcpy.CheckOutExtension("Network")
    links = json.load(open(TMR_JSON))
    out, todo = {}, dict(links)
    for off in LEFT_OFFSETS_M:
        res = solve_links(todo, off)
        for lk, r in res.items():
            if r["ok"] or lk not in out:
                out[lk] = r
        todo = {k: v for k, v in links.items()
                if k not in out or not out[k]["ok"]}
        print(f"offset {off} m: mapped {len(links) - len(todo)} / "
              f"{len(links)}")
        if not todo:
            break
    for lk in links:
        out.setdefault(lk, {"ok": False, "reason": "no route", "edges": []})
    arcpy.env.overwriteOutput = True
    arcpy.management.CreateFeatureclass(C.GDB, "TMR_Links", "POLYLINE",
                                        spatial_reference=OUT)
    for f, t in (("link", "TEXT"), ("descr", "TEXT"),
                 ("tmr_ff_min", "DOUBLE"), ("osm_ff_min", "DOUBLE"),
                 ("osm_km", "DOUBLE"), ("ff_ratio", "DOUBLE"),
                 ("am_peak_ratio", "DOUBLE"), ("used", "SHORT"),
                 ("reason", "TEXT")):
        arcpy.management.AddField(TMR_FC, f, t,
                                  field_length=200 if t == "TEXT" else None)
    with arcpy.da.InsertCursor(TMR_FC, ["SHAPE@", "link", "descr",
                                        "tmr_ff_min", "osm_ff_min", "osm_km",
                                        "ff_ratio", "am_peak_ratio", "used",
                                        "reason"]) as cur:
        for lk, r in out.items():
            if not r.get("shape"):
                continue
            v = links[lk]
            cur.insertRow([r["shape"], lk, v["desc"][:200], v["ff_s"] / 60,
                           r["ff_min"], r["km"], r["ratio"],
                           max(v["wkday_s"][28:36]) / v["ff_s"],
                           1 if r["ok"] else 0, r["reason"][:200]])
    for r in out.values():
        r.pop("shape", None)
    json.dump(out, open(LINK_EDGES, "w"))
    print(f"links mapped {sum(r['ok'] for r in out.values())} / {len(out)}")
    for k, v in sorted(out.items()):
        if not v["ok"]:
            print("  rejected", k, v["reason"])


# ---------------------------------------------------------------- tables
def load_params():
    p = dict(TM.DEFAULT_PARAMS)
    if os.path.exists(PARAMS):
        p.update(json.load(open(PARAMS)))
    return p


def link_shapes(links, mapped, streets_hw):
    """Weekday / weekend congestion shapes for motorway and arterial
    corridors, from the mapped TMR links."""
    buckets = {("mwy", "wkday"): [], ("mwy", "wkend"): [],
               ("art", "wkday"): [], ("art", "wkend"): []}
    for lk, m in mapped.items():
        tot = sum(f for _, _, f in m["edges"]) or 1
        mw = sum(f for oid, _, f in m["edges"]
                 if streets_hw.get(oid) in TM.MWY)
        kind = "mwy" if mw / tot >= 0.5 else "art"
        v = links[lk]
        buckets[(kind, "wkday")].append((v["wkday_s"], v["ff_s"]))
        buckets[(kind, "wkend")].append((v["wkend_s"], v["ff_s"]))
    return {k: TM.congestion_shape(b) for k, b in buckets.items()}


def read_streets():
    rows = {}
    with arcpy.da.SearchCursor(C.STREETS, ["OID@", "highway", "oneway",
                                           "length_m", "ft_minutes",
                                           "tf_minutes", "SHAPE@XY"],
                               spatial_reference=GEO) as cur:
        for oid, hw, ow, ln, ftm, tfm, xy in cur:
            rows[oid] = (hw, ow, ln, ftm, tfm, xy)
    return rows


def build_tables():
    # the profile tables are part of the network dataset's traffic config and
    # cannot be replaced while it exists; 04_build_network.py recreates it
    if arcpy.Exists(C.ND):
        arcpy.management.Delete(C.ND)
    params = load_params()
    links = json.load(open(TMR_JSON))
    mapped = {k: v for k, v in json.load(open(LINK_EDGES)).items()
              if v["ok"]}
    st = read_streets()
    shapes = link_shapes(links, mapped, {k: v[0] for k, v in st.items()})
    json.dump({f"{a}_{b}": s for (a, b), s in shapes.items()},
              open(os.path.join(C.WORK_DATA, "tmr", "congestion_shapes.json"),
                   "w"))
    profiles = [[1.0] * TM.SLOTS]          # id 1 = flat (ferry)
    grp_ids = {}
    for g in TM.GROUPS:
        a, b = params[g]
        for day in ("wkday", "wkend"):
            profiles.append(TM.class_factors(
                a, b, shapes[(TM.GROUP_SHAPE[g], day)]))
            grp_ids[(g, day)] = len(profiles)
    # edge direction -> covering link (the shortest one wins)
    cover = {}
    for lk, m in sorted(mapped.items(), key=lambda kv: -kv[1]["ff_min"]):
        for oid, d, _ in m["edges"]:
            cover[(oid, d)] = lk
    link_ids = {}
    for lk in sorted(set(cover.values())):
        m, v = mapped[lk], links[lk]
        for day, key in (("wkday", "wkday_s"), ("wkend", "wkend_s")):
            profiles.append(TM.tmr_factors(m["ff_min"], v[key],
                                           params["a_tmr"]))
            link_ids[(lk, day)] = len(profiles)
    write_profiles(profiles)
    n = write_join(st, cover, grp_ids, link_ids)
    print(f"profiles {len(profiles)}  join rows {n}  TMR-covered edge "
          f"directions {len(cover)}")


def write_profiles(profiles):
    arcpy.env.overwriteOutput = True
    if arcpy.Exists(PROFILES):
        arcpy.management.Delete(PROFILES)
    arcpy.management.CreateTable(C.GDB, "DailyProfiles")
    flds = [slot_field(k) for k in range(TM.SLOTS)]
    arcpy.management.AddFields(PROFILES, [[f, "FLOAT"] for f in flds])
    with arcpy.da.InsertCursor(PROFILES, flds) as cur:
        for p in profiles:
            cur.insertRow(p)
    oids = [r[0] for r in arcpy.da.SearchCursor(PROFILES, ["OID@"])]
    if oids != list(range(1, len(profiles) + 1)):
        raise RuntimeError("DailyProfiles OBJECTIDs are not 1..n")


def write_join(st, cover, grp_ids, link_ids):
    if arcpy.Exists(JOIN):
        arcpy.management.Delete(JOIN)
    arcpy.management.CreateTable(C.GDB, "Streets_DailyProfiles")
    defs = [["EdgeFCID", "LONG"], ["EdgeFID", "LONG"],
            ["EdgeFrmPos", "DOUBLE"], ["EdgeToPos", "DOUBLE"],
            ["SPFREEFLOW", "FLOAT"]] + \
        [[f"PROFILE_{i}", "LONG"] for i in range(1, 8)] + \
        [["grp", "TEXT", "grp", 12], ["tmr_link", "TEXT", "tmr_link", 20]]
    arcpy.management.AddFields(JOIN, defs)
    fcid = arcpy.Describe(C.STREETS).DSID
    flds = [d[0] for d in defs]
    n = 0
    with arcpy.da.InsertCursor(JOIN, flds) as cur:
        for oid, (hw, ow, ln, ftm, tfm, xy) in st.items():
            for d, mins, pos in (("FT", ftm, (0.0, 1.0)),
                                 ("TF", tfm, (1.0, 0.0))):
                if (d == "FT" and ow == "TF") or (d == "TF" and ow == "FT"):
                    continue
                speed = (ln / 1000) / (mins / 60) if mins > 0 else 50.0
                lk = cover.get((oid, d))
                if hw in ("ferry", "busway", "bus_guideway"):
                    wd = we = 1          # flat: no general-traffic delay
                    grp = "ferry" if hw == "ferry" else "busway"
                elif lk:
                    wd, we = link_ids[(lk, "wkday")], link_ids[(lk, "wkend")]
                    grp = "tmr"
                else:
                    grp = TM.group_of(hw, xy[0], xy[1])
                    wd, we = grp_ids[(grp, "wkday")], grp_ids[(grp, "wkend")]
                # PROFILE_1 = Sunday ... PROFILE_7 = Saturday
                cur.insertRow([fcid, oid, pos[0], pos[1], speed,
                               we, wd, wd, wd, wd, wd, we, grp, lk or ""])
                n += 1
    return n


def drop_traffic():
    """Remove the network and its traffic tables (free-flow rebuild)."""
    for p in (C.ND, PROFILES, JOIN):
        if arcpy.Exists(p):
            arcpy.management.Delete(p)
    print("network and traffic tables removed")


if __name__ == "__main__":
    {"map": map_links, "tables": build_tables,
     "drop": drop_traffic}[sys.argv[1]]()
