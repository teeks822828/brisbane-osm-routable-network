"""Pure-Python OSM -> car network rules (no arcpy), so they can be unit tested.

build_graph() turns the raw extract into split segments with car attributes,
node z-levels and converted turn restrictions.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import config as C

# ----------------------------------------------------------------- tags

_TRUE = {"yes", "true", "1"}
_REV = {"-1", "reverse"}
_FALSE = {"no", "false", "0"}


def access_value(tags: dict) -> str | None:
    """Most specific car access value (motorcar > motor_vehicle > vehicle >
    access). Returns None when nothing is tagged."""
    for k in ("motorcar", "motor_vehicle", "vehicle", "access"):
        v = tags.get(k)
        if v:
            return v.split(";")[0].strip()
    return None


def car_access(tags: dict) -> tuple[bool, str]:
    """(usable_by_car, flag). flag is '', 'private' or 'destination'."""
    if tags.get("route") == "ferry":
        v = tags.get("motorcar") or tags.get("motor_vehicle")
        return (v in C.YES_ACCESS, "") if v else (False, "")
    hw = tags.get("highway", "")
    if tags.get("area") == "yes":
        return False, ""
    if hw not in C.CAR_HIGHWAYS and hw not in C.CONDITIONAL_HIGHWAYS:
        return False, ""
    v = access_value(tags)
    if hw in C.CONDITIONAL_HIGHWAYS:
        return (v in C.YES_ACCESS, "") if v else (False, "")
    if v is None or v in C.YES_ACCESS:
        flag = "destination" if v in ("destination", "customers",
                                      "delivery") else ""
        return True, flag
    if v == "private":
        if hw == "service":
            return False, ""
        return True, "private"
    if v in C.NO_ACCESS:
        return False, ""
    return True, ""          # unknown values (e.g. 'unknown') -> keep


def _dir_access(tags: dict, suffix: str) -> str | None:
    for k in ("motorcar", "motor_vehicle", "vehicle", "access"):
        v = tags.get(f"{k}:{suffix}")
        if v:
            return v
    return None


def oneway_dir(tags: dict) -> int:
    """1 = digitised direction only, -1 = against only, 0 = both."""
    o = None
    for k in ("oneway:motorcar", "oneway:motor_vehicle", "oneway:vehicle",
              "oneway"):
        if tags.get(k):
            o = tags[k].strip().lower()
            break
    if o in _TRUE:
        d = 1
    elif o in _REV:
        d = -1
    elif o in _FALSE or o in ("alternating", "reversible"):
        d = 0
    elif tags.get("junction") in ("roundabout", "circular"):
        d = 1
    elif tags.get("highway") == "motorway":
        d = 1
    else:
        d = 0
    fwd = _dir_access(tags, "forward")
    bwd = _dir_access(tags, "backward")
    if d == 0 and fwd in C.NO_ACCESS and bwd not in C.NO_ACCESS:
        d = -1
    elif d == 0 and bwd in C.NO_ACCESS and fwd not in C.NO_ACCESS:
        d = 1
    return d


def bus_access(tags: dict) -> bool:
    """Can a (council) bus use this way?  Busways and car roads, unless the
    way says bus/psv=no; car-closed roads only when bus/psv allows it."""
    if tags.get("area") == "yes" or tags.get("route") == "ferry":
        return False
    hw = tags.get("highway", "")
    bv = (tags.get("bus") or tags.get("psv") or "").split(";")[0].strip()
    if hw in C.BUS_HIGHWAYS:
        return bv not in C.NO_ACCESS
    if hw not in C.CAR_HIGHWAYS:
        return False
    if bv in ("yes", "designated", "permissive"):
        return True
    if bv in C.NO_ACCESS:
        return False
    ok, flag = car_access(tags)
    return ok


def bus_oneway_dir(tags: dict, car_dir: int) -> int:
    """Oneway for buses: oneway:bus / oneway:psv, contraflow bus lanes
    (busway*=opposite_lane, bus/psv:backward or :forward = designated),
    otherwise the general oneway."""
    for k in ("oneway:bus", "oneway:psv"):
        v = (tags.get(k) or "").strip().lower()
        if v in _TRUE:
            return 1
        if v in _REV:
            return -1
        if v in _FALSE:
            return 0
    if any((tags.get(k) or "") == "opposite_lane"
           for k in ("busway", "busway:left", "busway:right",
                     "busway:both")):
        return 0
    if car_dir == 1 and (tags.get("bus:backward") or tags.get(
            "psv:backward")) in ("yes", "designated"):
        return 0
    if car_dir == -1 and (tags.get("bus:forward") or tags.get(
            "psv:forward")) in ("yes", "designated"):
        return 0
    return car_dir


_DIM_NONE = {"none", "default", "below_default", "no_sign", "no_indications",
             "unsigned", "unknown"}


def parse_metres(v: str | None) -> float | None:
    """OSM maxheight / maxlength -> metres ('3.5', '3.5 m', "12'6\"",
    '3.8m'); None for none/default/unparseable."""
    if not v:
        return None
    v = v.strip().lower().split(";")[0].replace(",", ".")
    if v in _DIM_NONE:
        return None
    m = re.match(r"^\s*(\d+)\s*'\s*(?:(\d+(?:\.\d+)?)\s*\")?\s*$", v)
    if m:
        return round(float(m.group(1)) * 0.3048 +
                     float(m.group(2) or 0) * 0.0254, 2)
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(m|metres?|meters?)?\s*$", v)
    if m:
        x = float(m.group(1))
        return x if 1.0 <= x <= 60 else None
    return None


def parse_tonnes(v: str | None) -> float | None:
    if not v:
        return None
    v = v.strip().lower().split(";")[0]
    if v in _DIM_NONE:
        return None
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(t|tonnes?|kg|lbs?|st)?\s*$", v)
    if not m:
        return None
    x = float(m.group(1))
    u = m.group(2) or "t"
    if u == "kg":
        x /= 1000
    elif u.startswith("lb"):
        x *= 0.000453592
    elif u == "st":
        x *= 0.907185
    return round(x, 2) if 0.5 <= x <= 200 else None


def dims(tags: dict) -> tuple[float, float, float]:
    """(maxheight m, maxweight t, maxlength m); 0 = no limit tagged.
    Physical clearance wins over the signed height when both exist."""
    h = parse_metres(tags.get("maxheight:physical")) or parse_metres(
        tags.get("maxheight"))
    w = parse_tonnes(tags.get("maxweight")) or parse_tonnes(
        tags.get("maxweight:signed"))
    ln = parse_metres(tags.get("maxlength"))
    return h or 0.0, w or 0.0, ln or 0.0


_SPEED_ZONES = {"au:urban": 50, "au:rural": 100, "au:motorway": 110,
                "au:living_street": 10, "au:school_zone": 40,
                "walk": 5, "none": 110}


def parse_speed(v: str | None) -> float | None:
    if not v:
        return None
    v = v.strip().lower()
    if v in _SPEED_ZONES:
        return float(_SPEED_ZONES[v])
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(mph|km/h|kmh|kph)?", v)
    if not m:
        return None
    s = float(m.group(1))
    if m.group(2) == "mph":
        s *= 1.609344
    return s if 3 <= s <= 130 else None


def speeds(tags: dict, hw: str) -> tuple[float, float, str]:
    """(speed_ft, speed_tf, source) in km/h."""
    base = parse_speed(tags.get("maxspeed"))
    src = "osm" if base else "default"
    if base is None:
        if hw == "service" and tags.get("service") in C.SERVICE_SPEED:
            base = float(C.SERVICE_SPEED[tags["service"]])
        else:
            base = float(C.DEFAULT_SPEED.get(hw, 40))
    ft = parse_speed(tags.get("maxspeed:forward")) or base
    tf = parse_speed(tags.get("maxspeed:backward")) or base
    return ft, tf, src


def layer_of(tags: dict) -> int:
    try:
        return int(float(tags.get("layer", "0").split(";")[0]))
    except ValueError:
        return 0


def flag(tags: dict, key: str) -> int:
    v = tags.get(key)
    return 0 if (v is None or v in ("no", "0", "false")) else 1


# ----------------------------------------------------------------- geometry

_A = 6378137.0
_F = 1 / 298.257222101
_E2 = _F * (2 - _F)


def seg_length_m(coords) -> float:
    """Ellipsoidal (GRS80) length via local radii; accurate for short legs."""
    tot = 0.0
    for (x1, y1), (x2, y2) in zip(coords, coords[1:]):
        lat = math.radians((y1 + y2) / 2)
        s = math.sin(lat)
        w = math.sqrt(1 - _E2 * s * s)
        n = _A / w
        m = _A * (1 - _E2) / w ** 3
        dx = math.radians(x2 - x1) * n * math.cos(lat)
        dy = math.radians(y2 - y1) * m
        tot += math.hypot(dx, dy)
    return tot


def bearing(p, q) -> float:
    lat = math.radians((p[1] + q[1]) / 2)
    dx = (q[0] - p[0]) * math.cos(lat)
    dy = q[1] - p[1]
    return math.degrees(math.atan2(dx, dy)) % 360


def turn_angle(b_in: float, b_out: float) -> float:
    """Signed turn angle, +ve = right, -ve = left, in (-180, 180]."""
    d = (b_out - b_in + 540) % 360 - 180
    return 180.0 if d == -180 else d


def classify(angle: float) -> str:
    a = abs(angle)
    if a >= 150:
        return "u_turn"
    if a <= 35:
        return "straight_on"
    return "right_turn" if angle > 0 else "left_turn"


# ----------------------------------------------------------------- graph

@dataclass
class Segment:
    way_id: int
    seq: int
    nodes: list           # OSM node ids
    coords: list          # [(lon, lat)]
    tags: dict
    oneway: int
    flag: str
    f_z: int = 0
    t_z: int = 0
    oid: int = -1         # set after insert
    car: bool = True      # usable by car
    bus: bool = True      # usable by bus
    bus_oneway: int = 0

    @property
    def fnode(self):
        return self.nodes[0]

    @property
    def tnode(self):
        return self.nodes[-1]


@dataclass
class Graph:
    segments: list = field(default_factory=list)
    incident: dict = field(default_factory=dict)  # node -> [(seg_idx, end)]
    way_segs: dict = field(default_factory=dict)  # way -> [seg_idx]
    blocked_nodes: set = field(default_factory=set)
    excluded: Counter = field(default_factory=Counter)


def _blocking(ntags: dict) -> bool:
    b = ntags.get("barrier")
    if not b:
        return False
    v = access_value(ntags)
    if b in C.BLOCKING_BARRIERS:
        return v not in C.YES_ACCESS
    if b in C.GATE_BARRIERS:
        return v in ("no", "private")
    return False


def build_graph(ways: dict, node_tags: dict, with_bus: bool = False
                ) -> Graph:
    """Split ways into segments.  with_bus=True also keeps ways only buses
    may use (seg.car False); seg.car / seg.bus say who may drive each."""
    g = Graph()
    car = {}
    for wid, (refs, coords, tags) in ways.items():
        ok, fl = car_access(tags)
        bus_ok = with_bus and bus_access(tags)
        if not ok and not bus_ok:
            key = tags.get("highway") or ("ferry" if tags.get("route") ==
                                          "ferry" else "?")
            g.excluded[key] += 1
            continue
        car[wid] = (refs, coords, tags, fl if ok else "", ok,
                    bus_access(tags))

    use = Counter()
    for refs, *_ in car.values():
        use.update(refs)
    blocked = {n for n, t in node_tags.items() if _blocking(t) and use[n]}
    g.blocked_nodes = blocked

    for wid in sorted(car):
        refs, coords, tags, fl, car_ok, bus_ok = car[wid]
        ow = oneway_dir(tags)
        bow = bus_oneway_dir(tags, ow)
        cuts = [0]
        for i in range(1, len(refs) - 1):
            if use[refs[i]] > 1 or refs[i] in blocked:
                cuts.append(i)
        cuts.append(len(refs) - 1)
        pieces = []
        for a, b in zip(cuts, cuts[1:]):
            if b <= a:
                continue
            if refs[a] == refs[b] and b - a >= 2:      # closed loop piece
                mid = (a + b) // 2
                pieces += [(a, mid), (mid, b)]
            else:
                pieces.append((a, b))
        idxs = []
        for seq, (a, b) in enumerate(pieces):
            if refs[a] == refs[b]:                      # degenerate 2-node loop
                continue
            seg = Segment(wid, seq, list(refs[a:b + 1]),
                          list(coords[a:b + 1]), tags, ow, fl,
                          car=car_ok, bus=bus_ok, bus_oneway=bow)
            idx = len(g.segments)
            g.segments.append(seg)
            idxs.append(idx)
            g.incident.setdefault(seg.fnode, []).append((idx, "F"))
            g.incident.setdefault(seg.tnode, []).append((idx, "T"))
        g.way_segs[wid] = idxs
    _assign_z(g)
    return g


def prune_with_bus(g: Graph, max_segs: int = 80, rounds: int = 6):
    """Islands / driveway traps decided on the CAR network exactly as for a
    car-only build, then bus-only segments are added back and kept when
    they join the main network.  Returns (removed car segments, removed
    service traps, removed bus-only segments)."""
    bus_only = [s for s in g.segments if not s.car]
    _reindex(g, [s for s in g.segments if s.car])
    isolated = split_islands(g)
    traps = split_service_traps(g, max_segs, rounds)
    _reindex(g, g.segments + bus_only)
    dropped = split_islands(g)
    bus_drop = [s for s in dropped if not s.car]
    car_back = [s for s in dropped if s.car]   # car pieces only reachable
    if car_back:                               # via busways: keep for bus
        for s in car_back:
            s.car = False
        _reindex(g, g.segments + car_back)
    return isolated, traps, bus_drop


def _assign_z(g: Graph) -> None:
    """One z per junction so that endpoint connectivity == shared OSM node.
    z follows the dominant OSM layer; distinct nodes at identical coordinates
    get distinct z; barrier nodes give every incident segment its own z."""
    node_xy = {}
    node_z = {}
    for n, inc in g.incident.items():
        layers = Counter(layer_of(g.segments[i].tags) for i, _ in inc)
        top = max(layers.values())
        node_z[n] = min(lv for lv, c in layers.items() if c == top)
        s, end = inc[0]
        seg = g.segments[s]
        node_xy[n] = seg.coords[0] if end == "F" else seg.coords[-1]
    used = defaultdict(set)   # (x, y) -> used z values
    for n in sorted(g.incident):
        xy = (round(node_xy[n][0], 7), round(node_xy[n][1], 7))
        if n in g.blocked_nodes:
            for s, end in g.incident[n]:
                z = node_z[n]
                while z in used[xy]:
                    z += 1
                used[xy].add(z)
                _set_z(g.segments[s], end, z)
            continue
        z = node_z[n]
        while z in used[xy]:
            z += 1
        used[xy].add(z)
        for s, end in g.incident[n]:
            _set_z(g.segments[s], end, z)


def _set_z(seg: Segment, end: str, z: int) -> None:
    if end == "F":
        seg.f_z = z
    else:
        seg.t_z = z


def cluster_signal_delays(g: Graph, node_tags: dict,
                          radius_m: float = 35.0) -> dict:
    """Spread one intersection's signal delay over its signal nodes.

    OSM maps signals per approach/carriageway, so a big intersection has
    2-4 signal nodes and a vehicle passes 1-2 of them. Nodes within
    radius_m are clustered; each gets base * min(1, 1.5 / cluster_size)."""
    base = C.DELAY_NODES["traffic_signals"]
    pts = {}
    for n, t in node_tags.items():
        if t.get("highway") == "traffic_signals":
            xy = _node_xy(g, n)
            if xy is None:   # interior node: find it on a segment
                continue
            pts[n] = xy
    # interior signal nodes are not junctions: locate via segment scan
    want = {n for n, t in node_tags.items()
            if t.get("highway") == "traffic_signals"} - set(pts)
    if want:
        for s in g.segments:
            for n, xy in zip(s.nodes, s.coords):
                if n in want:
                    pts[n] = xy
    cell = radius_m / 111000.0
    grid = defaultdict(list)
    for n, (x, y) in pts.items():
        grid[(int(x / cell), int(y / cell))].append(n)
    parent = {n: n for n in pts}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for n, (x, y) in pts.items():
        cx, cy = int(x / cell), int(y / cell)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for m in grid.get((cx + dx, cy + dy), []):
                    if m <= n:
                        continue
                    if seg_length_m([pts[n], pts[m]]) <= radius_m:
                        parent[find(m)] = find(n)
    size = Counter(find(n) for n in pts)
    return {n: base * min(1.0, 1.5 / size[find(n)]) for n in pts}


def junction_delays(seg: Segment, node_tags: dict,
                    signal_delay: dict | None = None) -> tuple[float, float]:
    """Control delay (seconds) for (along, against) digitised direction from
    traffic signals, stop and give-way nodes on the segment. A node counts
    for the direction that arrives at it (the start node of a direction is
    counted on the previous edge). Direction tags are honoured; untagged
    stop/give-way signs only count on the half of the edge that approaches
    the end of travel."""
    length = seg_length_m(seg.coords)
    n = len(seg.nodes)
    out = [0.0, 0.0]
    for d, idxs in ((0, range(1, n)), (1, range(0, n - 1))):
        signals = 0
        for i in idxs:
            t = node_tags.get(seg.nodes[i])
            if not t:
                continue
            kind = t.get("highway")
            if kind not in C.DELAY_NODES:
                continue
            dirn = (t.get("traffic_signals:direction") or
                    t.get("direction") or "").lower()
            if (d == 0 and dirn == "backward") or \
                    (d == 1 and dirn == "forward"):
                continue
            if kind == "traffic_signals":
                if length < C.DELAY_MIN_SEG_M or signals >= 2:
                    continue
                signals += 1
            elif not dirn:
                pos = i / (n - 1)
                if (d == 0 and pos < 0.5) or (d == 1 and pos > 0.5):
                    continue
            if kind == "traffic_signals" and signal_delay is not None:
                out[d] += signal_delay.get(seg.nodes[i], C.DELAY_NODES[kind])
            else:
                out[d] += C.DELAY_NODES[kind]
    return out[0], out[1]


def split_islands(g: Graph) -> list:
    """Remove segments not weakly connected to the main network (car parks
    behind private roads, gated estates, pockets cut off by barriers).
    They can never be routed to, and would only capture network locations.
    Returns the removed segments; g is rebuilt in place without them."""
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for s in g.segments:
        a, b = find((s.fnode, s.f_z)), find((s.tnode, s.t_z))
        if a != b:
            parent[a] = b
    roots = Counter(find((s.fnode, s.f_z)) for s in g.segments)
    main = roots.most_common(1)[0][0]
    keep, drop = [], []
    for s in g.segments:
        (keep if find((s.fnode, s.f_z)) == main else drop).append(s)
    _reindex(g, keep)
    return drop


def _reindex(g: Graph, keep: list) -> None:
    g.segments = keep
    g.incident = {}
    g.way_segs = {}
    for idx, s in enumerate(keep):
        g.incident.setdefault(s.fnode, []).append((idx, "F"))
        g.incident.setdefault(s.tnode, []).append((idx, "T"))
        g.way_segs.setdefault(s.way_id, []).append(idx)


TRAP_HIGHWAYS = {"service", "track"}


def strong_labels(g: Graph):
    """Strongly connected component label per (node, z) junction.
    Returns (labels array, [(a, b)] junction index per segment, main label)."""
    import numpy as np
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import connected_components
    keys, ends = {}, []
    for s in g.segments:
        a = keys.setdefault((s.fnode, s.f_z), len(keys))
        b = keys.setdefault((s.tnode, s.t_z), len(keys))
        ends.append((a, b))
    rows, cols = [], []
    for s, (a, b) in zip(g.segments, ends):
        if s.oneway in (0, 1):
            rows.append(a)
            cols.append(b)
        if s.oneway in (0, -1):
            rows.append(b)
            cols.append(a)
    n = len(keys)
    m = csr_matrix((np.ones(len(rows), dtype=np.int8), (rows, cols)),
                   shape=(n, n))
    _, lab = connected_components(m, directed=True, connection="strong")
    return lab, ends, int(np.bincount(lab).argmax())


def split_service_traps(g: Graph, max_segs: int = 80,
                        rounds: int = 6) -> list:
    """Remove small service-road pockets you can enter but not leave (or
    leave but not enter): one-way driveway stubs whose continuation is a
    private / gated / footway link that is not in the car network.  Left in,
    they capture stop locations that then cannot be routed both ways; out,
    the stop snaps to the nearest street in the main strongly connected
    network.  Only pockets made entirely of service/track segments are
    removed; anything with a public street in it is kept (and reported by
    QA).  Returns the removed segments; g is rebuilt in place."""
    dropped = []
    for _ in range(rounds):
        lab, ends, main = strong_labels(g)
        comp_segs = {}
        for i, (a, b) in enumerate(ends):
            for c in {int(lab[a]), int(lab[b])} - {main}:
                comp_segs.setdefault(c, []).append(i)
        drop = set()
        for c, segs in comp_segs.items():
            if len(segs) > max_segs:
                continue
            if all(g.segments[i].tags.get("highway") in TRAP_HIGHWAYS
                   for i in segs):
                drop.update(segs)
        if not drop:
            break
        dropped += [g.segments[i] for i in sorted(drop)]
        _reindex(g, [s for i, s in enumerate(g.segments) if i not in drop])
    return dropped


# ----------------------------------------------------------------- turns

@dataclass
class TurnRec:
    rel_id: int
    rtype: str
    edges: list           # [seg_idx, ...] in travel order
    first_end_is_to: bool  # turn passes the to-end of edge 1
    bus_exempt: bool = False   # except=bus/psv: buses may make the turn
    tod: int = 0               # time-of-day window (tod.py); 0 = always


@dataclass
class Unconverted:
    rel_id: int
    rtype: str
    lon: float
    lat: float
    reason: str


def _approach(seg: Segment, node) -> tuple[float, bool] | None:
    """Bearing arriving at node along seg, and whether node is seg's to-end."""
    if seg.tnode == node:
        return bearing(seg.coords[-2], seg.coords[-1]), True
    if seg.fnode == node:
        return bearing(seg.coords[1], seg.coords[0]), False
    return None


def _depart(seg: Segment, node) -> float | None:
    if seg.fnode == node:
        return bearing(seg.coords[0], seg.coords[1])
    if seg.tnode == node:
        return bearing(seg.coords[-1], seg.coords[-2])
    return None


def can_enter_from(seg: Segment, node) -> bool:
    """Can a car travel along seg INTO node?"""
    if seg.tnode == node:
        return seg.oneway in (0, 1)
    return seg.oneway in (0, -1)


def can_leave_to(seg: Segment, node) -> bool:
    """Can a car leave node along seg?"""
    if seg.fnode == node:
        return seg.oneway in (0, 1)
    return seg.oneway in (0, -1)


def restriction_type(tags: dict) -> tuple[str | None, str | None]:
    """(type, skip_reason)."""
    for k in ("restriction:motorcar", "restriction:motor_vehicle",
              "restriction:vehicle", "restriction"):
        if tags.get(k):
            ex = tags.get("except", "")
            if any(x in ex for x in ("motorcar", "motor_vehicle", "vehicle")):
                return None, "except includes cars"
            if any(t in tags for t in ("day_on", "hour_on", "day_off",
                                       "hour_off")):
                return None, "time-limited restriction (not applied)"
            return tags[k].strip(), None
    if tags.get("restriction:conditional"):
        return None, "conditional restriction (not applied)"
    keys = [k for k in tags if k.startswith("restriction:")]
    if keys:
        return None, "not applicable to cars (" + ",".join(keys) + ")"
    return None, "no restriction value"


def _node_xy(g: Graph, node):
    inc = g.incident.get(node)
    if not inc:
        return None
    s, end = inc[0]
    seg = g.segments[s]
    return seg.coords[0] if end == "F" else seg.coords[-1]


def _shared_node(g: Graph, way_a: int, way_b: int):
    na = set()
    for s in g.way_segs.get(way_a, []):
        na.update((g.segments[s].fnode, g.segments[s].tnode))
    nb = set()
    for s in g.way_segs.get(way_b, []):
        nb.update((g.segments[s].fnode, g.segments[s].tnode))
    common = na & nb
    return common


def _via_path(g: Graph, via_ways: list, start, end):
    """Ordered segments along via ways from junction start to end."""
    allowed = set()
    for w in via_ways:
        allowed.update(g.way_segs.get(w, []))
    # BFS over allowed segments
    prev = {start: None}
    frontier = [start]
    while frontier:
        nxt = []
        for n in frontier:
            for s, _ in g.incident.get(n, []):
                if s not in allowed:
                    continue
                seg = g.segments[s]
                o = seg.tnode if seg.fnode == n else seg.fnode
                if o not in prev:
                    prev[o] = (n, s)
                    nxt.append(o)
        frontier = nxt
    if end not in prev:
        return None
    path = []
    n = end
    while prev[n] is not None:
        p, s = prev[n]
        path.append(s)
        n = p
    return list(reversed(path))


def convert_restrictions(g: Graph, restrictions: list):
    turns: list[TurnRec] = []
    bad: list[Unconverted] = []
    policy = 0
    for r in restrictions:
        rid = r["id"]
        rtype, skip = restriction_type(r["tags"])
        froms = [m[1] for m in r["members"] if m[2] == "from" and m[0] == "w"]
        tos = [m[1] for m in r["members"] if m[2] == "to" and m[0] == "w"]
        via_n = [m[1] for m in r["members"] if m[2] == "via" and m[0] == "n"]
        via_w = [m[1] for m in r["members"] if m[2] == "via" and m[0] == "w"]
        loc = _node_xy(g, via_n[0]) if via_n else None
        if loc is None:
            for w in via_w + froms + tos:
                if g.way_segs.get(w):
                    loc = g.segments[g.way_segs[w][0]].coords[0]
                    break
        lon, lat = loc if loc else (None, None)

        def fail(reason):
            bad.append(Unconverted(rid, rtype or "", lon, lat, reason))

        if skip:
            fail(skip)
            continue
        if not (rtype.startswith("no_") or rtype.startswith("only_")):
            fail(f"unknown restriction type '{rtype}'")
            continue
        if not froms or not tos or not (via_n or via_w):
            fail("missing from/to/via member")
            continue
        if via_n and via_w:
            fail("mixed node and way via")
            continue
        missing = [w for w in froms + tos + via_w if not g.way_segs.get(w)]
        if missing:
            fail("member way not in car network: " +
                 ",".join(str(w) for w in missing[:5]))
            continue
        kind = rtype.split("_", 1)[1]           # e.g. left_turn
        if via_n:
            res = _convert_via_node(g, rid, rtype, kind, froms, tos, via_n[0])
        else:
            res = _convert_via_way(g, rid, rtype, kind, froms, tos, via_w)
        if isinstance(res, str):
            if res == "policy":
                policy += 1
            else:
                fail(res)
        else:
            ex = r["tags"].get("except", "")
            if "bus" in ex or "psv" in ex:
                for t in res:
                    t.bus_exempt = True
            turns.extend(res)
    return turns, bad, policy


def _pick(g, cands_from, cands_to, node, kind):
    """Choose (from_seg, to_seg) pairs consistent with the restriction kind
    when a member way passes through the via node."""
    pairs = []
    for fs in cands_from:
        a = _approach(g.segments[fs], node)
        for ts in cands_to:
            if ts == fs:
                continue
            d = _depart(g.segments[ts], node)
            ang = turn_angle(a[0], d)
            pairs.append((fs, ts, classify(ang), ang))
    if len(pairs) <= 1 or kind not in ("left_turn", "right_turn",
                                       "straight_on", "u_turn"):
        return [(p[0], p[1]) for p in pairs] if len(pairs) <= 1 else None
    match = [p for p in pairs if p[2] == kind]
    if len(match) == 1:
        return [(match[0][0], match[0][1])]
    return None


def _segs_at(g, way, node):
    return [s for s in g.way_segs.get(way, [])
            if node in (g.segments[s].fnode, g.segments[s].tnode)]


def _convert_via_node(g, rid, rtype, kind, froms, tos, node):
    if node not in g.incident:
        return "via node not in car network"
    out = []
    for fw in froms:
        for tw in tos:
            cf = [s for s in _segs_at(g, fw, node)
                  if can_enter_from(g.segments[s], node)]
            ct = _segs_at(g, tw, node)
            if not cf:
                return "from way cannot enter via node (oneway) or not connected"
            if not ct:
                return "to way not connected at via node"
            if fw == tw and kind == "u_turn" and rtype.startswith("no_"):
                return "policy"
            if len(cf) > 1 or len(ct) > 1:
                pairs = _pick(g, cf, ct, node, kind)
                if not pairs:
                    return "ambiguous: member way passes through via node"
            else:
                if cf[0] == ct[0]:
                    return "policy"
                pairs = [(cf[0], ct[0])]
            for fs, ts in pairs:
                end_to = g.segments[fs].tnode == node
                if rtype.startswith("no_"):
                    out.append(TurnRec(rid, rtype, [fs, ts], end_to))
                else:
                    for s, _ in g.incident[node]:
                        if s in (fs, ts):
                            continue
                        if not can_leave_to(g.segments[s], node):
                            continue
                        out.append(TurnRec(rid, rtype, [fs, s], end_to))
    return out


def _convert_via_way(g, rid, rtype, kind, froms, tos, via_w):
    out = []
    for fw in froms:
        for tw in tos:
            a = _shared_node(g, fw, via_w[0])
            b = _shared_node(g, via_w[-1], tw)
            if len(a) != 1 or len(b) != 1:
                return "via-way junctions not unique"
            a, b = a.pop(), b.pop()
            path = _via_path(g, via_w, a, b)
            if not path:
                return "no path along via ways"
            cf = [s for s in _segs_at(g, fw, a)
                  if can_enter_from(g.segments[s], a) and s not in path]
            ct = [s for s in _segs_at(g, tw, b) if s not in path]
            if len(cf) != 1 or len(ct) != 1:
                return "ambiguous from/to edge at via way"
            fs, ts = cf[0], ct[0]
            edges = [fs] + path
            if len(edges) + 1 > C_MAX_TURN_EDGES:
                return f"via path too long ({len(edges) + 1} edges)"
            end_to = g.segments[fs].tnode == a
            if rtype.startswith("no_"):
                out.append(TurnRec(rid, rtype, edges + [ts], end_to))
            else:
                last = path[-1]
                for s, _ in g.incident[b]:
                    if s in (last, ts):
                        continue
                    if not can_leave_to(g.segments[s], b):
                        continue
                    out.append(TurnRec(rid, rtype, edges + [s], end_to))
    return out


C_MAX_TURN_EDGES = 8


def resolve_turn_conflicts(turns: list):
    """Network Analyst turns cannot use an edge as an interior edge of one turn and the
    first/last edge of another, and duplicates are rejected. Accept turns
    greedily, simple 2-edge turns first, and return (kept, dropped)."""
    seen = set()
    interior, exterior = set(), set()
    kept, dropped = [], []
    for t in sorted(turns, key=lambda t: (len(t.edges), t.tod,
                                          t.rel_id)):
        key = tuple(t.edges)
        if key in seen:
            continue                      # exact duplicate: already banned
        ins, ext = set(t.edges[1:-1]), {t.edges[0], t.edges[-1]}
        if ins & exterior or ext & interior:
            dropped.append(t)
            continue
        seen.add(key)
        interior |= ins
        exterior |= ext
        kept.append(t)
    return kept, dropped
