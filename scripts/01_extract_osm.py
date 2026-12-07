"""Step 1a: read the Geofabrik Australia PBF and keep only what the car
network needs inside the Brisbane bbox.

Output: data/osm/brisbane_extract.pkl with
  ways:         {way_id: (node_ids tuple, coords tuple[(lon,lat)], tags dict)}
  node_tags:    {node_id: tags}   barrier / access tagged nodes on kept ways
  restrictions: [ {id, tags, members:[(type, ref, role)]} ]
plus extract_meta.json (OSM data timestamp, counts).

Run with the brn-osm env (pyosmium):
  brn-osm\\python.exe -I scripts\\01_extract_osm.py
"""
import json
import os
import pickle
import sys
import time

import osmium

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

W, S, E, N = C.BBOX


def in_bbox(lon: float, lat: float) -> bool:
    return W <= lon <= E and S <= lat <= N


def keep_way_tags(tags) -> bool:
    if "highway" in tags:
        return True
    return tags.get("route") == "ferry"


def is_restriction(tags) -> bool:
    t = tags.get("type", "")
    return t in ("restriction", "restriction:motorcar",
                 "restriction:motor_vehicle", "restriction:vehicle")


def main() -> None:
    t0 = time.time()
    hdr = osmium.io.Reader(C.PBF, osmium.osm.osm_entity_bits.NOTHING).header()
    data_ts = hdr.get("osmosis_replication_timestamp", "")
    print("PBF header timestamp:", data_ts)

    ways = {}
    barrier_nodes = {}
    restrictions = []
    n_seen = 0

    fp = (osmium.FileProcessor(C.PBF)
          .with_locations("flex_mem")
          .with_filter(osmium.filter.KeyFilter("highway", "route",
                                               "type", "barrier")))
    for obj in fp:
        if obj.is_node():
            tags = obj.tags
            wanted = ("barrier" in tags or
                      tags.get("highway") in C.DELAY_NODES)
            if wanted and in_bbox(obj.location.lon, obj.location.lat):
                barrier_nodes[obj.id] = {k: v for k, v in tags
                                         if k in C.NODE_TAG_KEYS}
        elif obj.is_way():
            tags = obj.tags
            if not keep_way_tags(tags):
                continue
            n_seen += 1
            refs, coords, inside = [], [], False
            ok = True
            for nd in obj.nodes:
                loc = nd.location
                if not loc.valid():
                    ok = False
                    break
                refs.append(nd.ref)
                coords.append((loc.lon, loc.lat))
                if not inside and in_bbox(loc.lon, loc.lat):
                    inside = True
            if ok and inside and len(refs) >= 2:
                ways[obj.id] = (tuple(refs), tuple(coords),
                                {k: v for k, v in tags if k in C.TAG_KEYS})
        elif obj.is_relation():
            tags = obj.tags
            if not is_restriction(tags):
                continue
            members = [(m.type, m.ref, m.role) for m in obj.members]
            restrictions.append({"id": obj.id, "tags": dict(tags),
                                 "members": members})

    # keep only barrier nodes that sit on kept ways
    used = set()
    for refs, _, _ in ways.values():
        used.update(refs)
    node_tags = {k: v for k, v in barrier_nodes.items() if k in used}
    # keep only restrictions that reference a kept way
    restrictions = [r for r in restrictions
                    if any(m[0] == "w" and m[1] in ways for m in r["members"])]

    with open(C.EXTRACT_PKL, "wb") as f:
        pickle.dump({"ways": ways, "node_tags": node_tags,
                     "restrictions": restrictions}, f,
                    protocol=pickle.HIGHEST_PROTOCOL)
    meta = {"pbf": C.PBF, "pbf_size": os.path.getsize(C.PBF),
            "osm_data_timestamp": data_ts, "bbox": C.BBOX,
            "highway_or_ferry_ways_au": n_seen, "ways_kept": len(ways),
            "tagged_nodes": len(node_tags),
            "restriction_relations": len(restrictions),
            "seconds": round(time.time() - t0, 1)}
    with open(C.EXTRACT_META, "w") as f:
        json.dump(meta, f, indent=1)
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
