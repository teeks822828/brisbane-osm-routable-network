"""Local fixes to OSM data, applied by 02_build_streets.py before the graph
is built, so the network is right before OSM itself is fixed.

data/overrides.csv, one row per change:
  fix_id     short id of the fix (several rows can share one)
  osm_type   way | node | relation
  osm_id     OSM id
  action     set_tag   key=value on the way/node (value "" removes the key)
             drop      relation: ignore this turn restriction
             member    relation: replace the member with role=key by way
                       id value
             add_restriction  new turn restriction: osm_type relation,
                       osm_id a local negative id, key = restriction type
                       (no_right_turn ...), value "from_way,via_node,to_way"
  key, value see action
  reason     plain English

Env BRN_OVERRIDES=none builds from OSM as is (default: apply every row).
The extract dict is not modified; a changed copy is returned.
"""
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

OVERRIDES = os.path.join(C.DATA, "overrides.csv")
MODE = os.environ.get("BRN_OVERRIDES", "all")
COLS = ["fix_id", "osm_type", "osm_id", "action", "key", "value", "reason"]


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def active_rows(mode=MODE):
    return [] if mode == "none" else read_csv(OVERRIDES)


def apply(ex, mode=MODE):
    """-> (new extract dict, applied rows)."""
    rows = active_rows(mode)
    if not rows:
        return ex, []
    ways = dict(ex["ways"])
    node_tags = dict(ex["node_tags"])
    rels = list(ex["restrictions"])
    applied = []
    for r in rows:
        oid = int(r["osm_id"])
        if r["action"] == "set_tag" and r["osm_type"] == "way" and \
                oid in ways:
            refs, coords, tags = ways[oid]
            tags = dict(tags)
            if r["value"] == "":
                tags.pop(r["key"], None)
            else:
                tags[r["key"]] = r["value"]
            ways[oid] = (refs, coords, tags)
        elif r["action"] == "set_tag" and r["osm_type"] == "node":
            tags = dict(node_tags.get(oid, {}))
            if r["value"] == "":
                tags.pop(r["key"], None)
            else:
                tags[r["key"]] = r["value"]
            node_tags[oid] = tags
        elif r["action"] == "drop" and r["osm_type"] == "relation":
            rels = [x for x in rels if x["id"] != oid]
        elif r["action"] == "add_restriction":
            # key = restriction type, value = "from_way,via_node,to_way";
            # osm_id is a local negative id
            # A key like "no_right_turn @ (Mo-Fr 07:00-09:00)" is a timed
            # ban: restriction:conditional (handled by tod.py).
            frm, via, to = (int(x) for x in r["value"].split(","))
            rkey = ("restriction:conditional" if " @ " in r["key"]
                    else "restriction")
            rels.append({"id": oid, "tags": {"type": "restriction",
                                             rkey: r["key"]},
                         "members": [("w", frm, "from"), ("n", via, "via"),
                                     ("w", to, "to")]})
        elif r["action"] == "member" and r["osm_type"] == "relation":
            new = []
            for x in rels:
                if x["id"] == oid:
                    x = {**x, "members": [
                        ("w", int(r["value"]), role) if role == r["key"]
                        else (t, ref, role)
                        for t, ref, role in x["members"]]}
                new.append(x)
            rels = new
        else:
            continue
        applied.append(r)
    return {**ex, "ways": ways, "node_tags": node_tags,
            "restrictions": rels}, applied
