"""Step 1b: build BrisbaneOSM.gdb (EPSG:7856) with Streets and Turns.

Reads data/osm/brisbane_extract.pkl (from 01_extract_osm.py), applies the
car rules in osm_rules.py, writes:
  Transport/Streets   split at shared OSM nodes only, attributes + z-levels
  Transport/Turns     turn feature class from OSM restrictions
  build_logs/turns_unconverted.csv   OSM restrictions that could not be
                                     converted to turns
  build_logs/build_stats.json
Run with ArcGIS Pro python (brn-osm clone or arcgispro-py3).
"""
import csv
import json
import os
import pickle
import sys
import time

import arcpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402
import osm_rules as R
import overrides as O  # noqa: E402
import tod as TOD  # noqa: E402


STREET_FIELDS = [
    ("osm_id", "DOUBLE", None), ("osm_seq", "SHORT", None),
    ("name", "TEXT", 150), ("ref", "TEXT", 40), ("highway", "TEXT", 30),
    ("service", "TEXT", 30), ("road_class", "SHORT", None),
    ("hierarchy", "SHORT", None), ("oneway", "TEXT", 2),
    ("roundabout", "SHORT", None), ("speed_ft", "SHORT", None),
    ("speed_tf", "SHORT", None), ("speed_src", "TEXT", 10),
    ("length_m", "DOUBLE", None), ("km", "DOUBLE", None),
    ("ft_minutes", "DOUBLE", None), ("tf_minutes", "DOUBLE", None),
    ("bridge", "SHORT", None), ("tunnel", "SHORT", None),
    ("layer", "SHORT", None), ("f_zlev", "LONG", None),
    ("t_zlev", "LONG", None), ("car_access", "TEXT", 20),
    ("acc_private", "SHORT", None), ("acc_dest", "SHORT", None),
    ("toll", "SHORT", None), ("ferry", "SHORT", None),
    ("surface", "TEXT", 30), ("delay_ft_s", "DOUBLE", None),
    ("delay_tf_s", "DOUBLE", None), ("from_node", "DOUBLE", None),
    ("to_node", "DOUBLE", None),
    # bus mode + vehicle limits (0 = no limit tagged)
    ("car_ok", "SHORT", None), ("bus_ok", "SHORT", None),
    ("bus_oneway", "TEXT", 2), ("maxheight_m", "DOUBLE", None),
    ("maxweight_t", "DOUBLE", None), ("maxlength_m", "DOUBLE", None),
    ("height_src", "TEXT", 20),
]


def _service(t, hw):
    """OSM service value; a service road signed for buses (bus/psv = yes or
    designated) is stored as 'bus' so the Bus mode does not avoid it."""
    bv = (t.get("bus") or t.get("psv") or "").split(";")[0].strip()
    if hw == "service" and bv in ("yes", "designated"):
        return "bus"
    return (t.get("service") or "")[:30]


def ensure_gdb() -> None:
    if arcpy.Exists(C.GDB):
        arcpy.management.Delete(C.GDB)
    arcpy.management.CreateFileGDB(os.path.dirname(C.GDB),
                                   os.path.basename(C.GDB))
    sr = arcpy.SpatialReference(C.OUT_WKID)
    arcpy.management.CreateFeatureDataset(C.GDB, C.FDS_NAME, sr)


def create_streets(ws: str = C.FDS, name: str = "Streets") -> str:
    arcpy.management.CreateFeatureclass(ws, name, "POLYLINE",
                                        spatial_reference=C.OUT_WKID)
    fc = os.path.join(ws, name)
    for fname, ftype, flen in STREET_FIELDS:
        arcpy.management.AddField(fc, fname, ftype, field_length=flen)
    return fc


def seg_row(seg: R.Segment, ferry_minutes: dict, geo_sr, node_tags: dict,
            sig: dict):
    t = seg.tags
    is_ferry = t.get("route") == "ferry"
    hw = "ferry" if is_ferry else t.get("highway", "")
    length = R.seg_length_m(seg.coords)
    sft, stf, src = R.speeds(t, hw)
    if is_ferry:
        ftm = tfm = ferry_minutes.get(id(seg), 0.0)
        src = "ferry"
    dft, dtf = 0.0, 0.0
    if not is_ferry:
        dft, dtf = R.junction_delays(seg, node_tags, sig)
        ftm = length / (sft * 1000 / 60) + dft / 60
        tfm = length / (stf * 1000 / 60) + dtf / 60
    ow = {1: "FT", -1: "TF", 0: "B"}[seg.oneway]
    mh, mw, ml = R.dims(t)
    hsrc = "osm_way" if mh else ""
    for n in seg.nodes:          # barrier=height_restrictor etc. on a node
        nh, nw, nl = R.dims(node_tags.get(n, {}))
        if nh and (not mh or nh < mh):
            mh, hsrc = nh, "osm_node"
        if nw and (not mw or nw < mw):
            mw = nw
        if nl and (not ml or nl < ml):
            ml = nl
    arr = arcpy.Array([arcpy.Point(x, y) for x, y in seg.coords])
    shape = arcpy.Polyline(arr, geo_sr)
    return (shape, float(seg.way_id), seg.seq, (t.get("name") or "")[:150],
            (t.get("ref") or "")[:40], hw, _service(t, hw),
            C.ROAD_CLASS.get(hw, 14), C.HIERARCHY.get(hw, 3), ow,
            1 if t.get("junction") in ("roundabout", "circular") else 0,
            int(round(sft)), int(round(stf)), src, length, length / 1000,
            ftm, tfm, R.flag(t, "bridge"), R.flag(t, "tunnel"),
            R.layer_of(t), seg.f_z, seg.t_z,
            (R.access_value(t) or "")[:20],
            1 if seg.flag == "private" else 0,
            1 if seg.flag == "destination" else 0,
            R.flag(t, "toll"), 1 if is_ferry else 0,
            (t.get("surface") or "")[:30], dft, dtf, float(seg.fnode),
            float(seg.tnode), 1 if seg.car else 0, 1 if seg.bus else 0,
            {1: "FT", -1: "TF", 0: "B"}[seg.bus_oneway], mh, mw, ml, hsrc)


def ferry_minutes_by_seg(g: R.Graph) -> dict:
    """Spread FERRY_TOTAL_MINUTES over each ferry way's segments by length."""
    out = {}
    for wid, idxs in g.way_segs.items():
        segs = [g.segments[i] for i in idxs]
        if not segs or segs[0].tags.get("route") != "ferry":
            continue
        lens = [R.seg_length_m(s.coords) for s in segs]
        tot = sum(lens) or 1.0
        for s, ln in zip(segs, lens):
            out[id(s)] = C.FERRY_TOTAL_MINUTES * ln / tot
    return out


def write_streets(g: R.Graph, node_tags: dict, fc: str = C.STREETS,
                  segs=None) -> None:
    geo_sr = arcpy.SpatialReference(C.GEO_WKID)
    fm = ferry_minutes_by_seg(g)
    sig = R.cluster_signal_delays(g, node_tags)
    fields = ["SHAPE@"] + [f[0] for f in STREET_FIELDS]
    with arcpy.da.InsertCursor(fc, fields) as cur:
        for seg in (g.segments if segs is None else segs):
            oid = cur.insertRow(seg_row(seg, fm, geo_sr, node_tags, sig))
            if segs is None:
                seg.oid = oid


def _sub_line(coords, from_end_to: bool):
    """Half of an edge next to the junction. from_end_to=True -> the half
    ending at the edge's to-end (edge 1 entering via its to-end)."""
    n = len(coords)
    if n == 2:
        mid = ((coords[0][0] + coords[1][0]) / 2,
               (coords[0][1] + coords[1][1]) / 2)
        return [mid, coords[1]] if from_end_to else [coords[0], mid]
    k = n // 2
    return coords[k:] if from_end_to else coords[:k + 1]


def write_turns(g: R.Graph, turns: list) -> int:
    max_edges = max([len(t.edges) for t in turns] + [2])
    arcpy.na.CreateTurnFeatureClass(C.FDS, "Turns", max_edges)
    arcpy.management.AddField(C.TURNS, "osm_rel", "DOUBLE")
    arcpy.management.AddField(C.TURNS, "rtype", "TEXT", field_length=30)
    arcpy.management.AddField(C.TURNS, "bus_exempt", "SHORT")
    if TOD.ENABLED:
        arcpy.management.AddField(C.TURNS, "tod_win", "SHORT")
    fcid = arcpy.Describe(C.STREETS).DSID
    geo_sr = arcpy.SpatialReference(C.GEO_WKID)
    fields = ["SHAPE@", "Edge1End", "osm_rel", "rtype", "bus_exempt"]
    if TOD.ENABLED:
        fields.append("tod_win")
    for i in range(1, max_edges + 1):
        fields += [f"Edge{i}FCID", f"Edge{i}FID", f"Edge{i}Pos"]
    n = 0
    with arcpy.da.InsertCursor(C.TURNS, fields) as cur:
        for t in turns:
            segs = [g.segments[i] for i in t.edges]
            pts = _turn_geometry(segs, t.first_end_is_to)
            if pts is None:
                continue
            row = [arcpy.Polyline(arcpy.Array([arcpy.Point(x, y)
                                               for x, y in pts]), geo_sr),
                   "Y" if t.first_end_is_to else "N", float(t.rel_id),
                   t.rtype, 1 if t.bus_exempt else 0]
            if TOD.ENABLED:
                row.append(t.tod)
            for i in range(max_edges):
                if i < len(segs):
                    row += [fcid, segs[i].oid, 0.5]
                else:
                    row += [None, None, None]
            cur.insertRow(row)
            n += 1
    return n


def _turn_geometry(segs, first_to: bool):
    """Midpoint of edge 1 -> junctions -> midpoint of last edge."""
    first = segs[0]
    pts = list(_sub_line(first.coords, first_to))
    node = first.tnode if first_to else first.fnode
    for s in segs[1:-1]:
        if s.fnode == node:
            pts += s.coords[1:]
            node = s.tnode
        elif s.tnode == node:
            pts += list(reversed(s.coords))[1:]
            node = s.fnode
        else:
            return None
    last = segs[-1]
    if last.fnode == node:
        pts += _sub_line(last.coords, False)[1:]
    elif last.tnode == node:
        pts += list(reversed(_sub_line(last.coords, True)))[1:]
    else:
        return None
    return pts


def write_unconverted(bad: list) -> None:
    os.makedirs(C.LOG_DIR, exist_ok=True)
    with open(os.path.join(C.LOG_DIR, "turns_unconverted.csv"), "w",
              newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["osm_relation_id", "restriction", "lon", "lat", "reason",
                    "osm_url"])
        for b in bad:
            w.writerow([b.rel_id, b.rtype,
                        "" if b.lon is None else round(b.lon, 7),
                        "" if b.lat is None else round(b.lat, 7), b.reason,
                        f"https://www.openstreetmap.org/relation/{b.rel_id}"])


def main() -> None:
    t0 = time.time()
    with open(C.EXTRACT_PKL, "rb") as f:
        ex = pickle.load(f)
    ex, applied = O.apply(ex)
    print(f"local overrides applied: {len(applied)} "
          f"(mode {O.MODE})")
    rels, rel_win = TOD.prepare(ex["restrictions"])
    ex = {**ex, "restrictions": rels}
    if TOD.ENABLED:
        print(f"time-of-day bans: {len(rel_win)} relations in "
              f"{len(set(rel_win.values()))} windows")
    g = R.build_graph(ex["ways"], ex["node_tags"], with_bus=True)
    print(f"segments {len(g.segments)}  blocked barrier nodes "
          f"{len(g.blocked_nodes)}  excluded ways {sum(g.excluded.values())}")
    isolated, traps, bus_drop = R.prune_with_bus(g)
    print(f"isolated segments removed {len(isolated)}  service-trap "
          f"segments removed {len(traps)}  unconnected bus-only removed "
          f"{len(bus_drop)}  kept {len(g.segments)} "
          f"(bus-only {sum(1 for s in g.segments if not s.car)})")
    turns, bad, policy = R.convert_restrictions(g, ex["restrictions"])
    for t in turns:
        t.tod = rel_win.get(t.rel_id, 0)
    turns, clash = R.resolve_turn_conflicts(turns)
    for t in clash:
        seg = g.segments[t.edges[1]]
        lon, lat = seg.coords[0]
        bad.append(R.Unconverted(t.rel_id, t.rtype, lon, lat,
                                 "multi-edge turn clashes with another turn "
                                 "on the same edges (Network Analyst turn model)"))
    print(f"turn features {len(turns)}  unconverted {len(bad)}  "
          f"covered by U-turn policy {policy}")
    arcpy.env.overwriteOutput = True
    ensure_gdb()
    create_streets()
    write_streets(g, ex["node_tags"])
    nt = write_turns(g, turns)
    write_unconverted(bad)
    stats = {"segments": len(g.segments), "turn_features": nt,
             "isolated_segments_removed": len(isolated),
             "service_trap_segments_removed": len(traps),
             "bus_only_segments": sum(1 for s in g.segments if not s.car),
             "bus_only_unconnected_removed": len(bus_drop),
             "car_no_bus_segments": sum(1 for s in g.segments
                                        if s.car and not s.bus),
             "segments_with_maxheight_tag": sum(
                 1 for s in g.segments if R.dims(s.tags)[0] > 0),
             "turns_bus_exempt": sum(1 for t in turns if t.bus_exempt),
             "restriction_relations": len(ex["restrictions"]),
             "restrictions_unconverted": len(bad),
             "restrictions_uturn_policy": policy,
             "local_overrides_applied": len(applied),
             "barrier_nodes_blocking": len(g.blocked_nodes),
             "excluded_ways_by_highway": dict(g.excluded.most_common()),
             "seconds": round(time.time() - t0, 1)}
    with open(os.path.join(C.LOG_DIR, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1)
    print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
