"""Time-of-day turn bans (candidate build only, env BRN_TOD=1).

OSM tags some turn bans only for certain hours, e.g.
  restriction:conditional = no_right_turn @ (Mo-Fr 07:00-09:00,16:00-18:00)
The main build skips these. With BRN_TOD=1 the street build turns each
timed ban into an ordinary turn feature with a window number (tod_win > 0)
and the network gets one restriction attribute per window,
"TOD Turns <k>", off by default. Before a solve, add the attributes active at
the departure time to the travel mode (active_attributes / mode_for).

Ignored: the 248 "no_u_turn @ (If the u-turn permitted sign has been
removed)" (not in force while the sign is there), size conditions such as
"length > 6" (trucks and buses only) and PH/SH off (public / school holiday
exceptions; we route a normal weekday).
"""
import json
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

ENABLED = os.environ.get("BRN_TOD", "1") == "1"   # BRN_TOD=0 drops timed bans
WINDOWS_JSON = os.path.join(C.WORK or C.ROOT, "tod_windows.json")
ATTR_PREFIX = "TOD Turns "
DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
_COND = re.compile(r"^\s*([a-z_]+)\s*@\s*\((.*)\)\s*$")
_TIME = re.compile(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})")
_DAYSPEC = re.compile(r"^(Mo|Tu|We|Th|Fr|Sa|Su)(?:-(Mo|Tu|We|Th|Fr|Sa|Su))?$")
CAR_EXEMPT = ("motorcar", "motor_vehicle", "vehicle")


def _days(spec: str) -> tuple | None:
    out = set()
    for part in spec.split(","):
        m = _DAYSPEC.match(part.strip())
        if not m:
            return None
        a = DAYS.index(m.group(1))
        b = DAYS.index(m.group(2)) if m.group(2) else a
        out.update(DAYS[i % 7] for i in range(a, (b if b >= a else b + 7) + 1))
    return tuple(d for d in DAYS if d in out)


def parse_window(cond: str) -> dict | None:
    """'Mo-Fr 07:00-09:00,16:00-18:00; PH off' -> {"days": [...],
    "spans": [[420, 540], [960, 1080]]}; None if not a plain time window."""
    rule = cond.split(";")[0].strip()
    times = _TIME.findall(rule)
    if not times:
        return None
    head = rule[:_TIME.search(rule).start()].strip()
    days = _days(head) if head else tuple(DAYS)
    if days is None:
        return None
    spans = sorted([int(a) * 60 + int(b), int(c) * 60 + int(d)]
                   for a, b, c, d in times)
    return {"days": list(days), "spans": spans}


def window_key(w: dict) -> str:
    d = w["days"]
    days = (f"{d[0]}-{d[-1]}" if len(d) > 1 and
            DAYS.index(d[-1]) - DAYS.index(d[0]) == len(d) - 1
            else ",".join(d))
    spans = ",".join(f"{a // 60:02d}:{a % 60:02d}-{b // 60:02d}:{b % 60:02d}"
                     for a, b in w["spans"])
    return f"{days} {spans}"


def timed_ban(tags: dict) -> tuple | None:
    """-> (rtype, window) for a timed car ban, else None."""
    if any(x in tags.get("except", "") for x in CAR_EXEMPT):
        return None
    for k, v in tags.items():
        if k not in ("restriction:conditional",
                     "restriction:motorcar:conditional",
                     "restriction:motor_vehicle:conditional"):
            continue
        m = _COND.match(v)
        if not m:
            continue
        w = parse_window(m.group(2))
        if w:
            return m.group(1), w
    return None


def prepare(restrictions: list) -> tuple[list, dict]:
    """Timed bans -> plain restriction copies; returns (new list,
    {rel_id: window number}) and writes WINDOWS_JSON."""
    out, rel_win, keys = [], {}, {}
    for r in restrictions:
        tb = timed_ban(r["tags"]) if ENABLED else None
        if not tb:
            out.append(r)
            continue
        rtype, w = tb
        key = window_key(w)
        if key not in keys:
            keys[key] = {"win": len(keys) + 1, "key": key, **w, "rels": []}
        keys[key]["rels"].append(r["id"])
        rel_win[r["id"]] = keys[key]["win"]
        tags = {k: v for k, v in r["tags"].items() if ":conditional" not in k}
        tags["restriction"] = rtype
        out.append({**r, "tags": tags})
    if ENABLED:
        os.makedirs(os.path.dirname(WINDOWS_JSON), exist_ok=True)
        with open(WINDOWS_JSON, "w", encoding="utf-8") as f:
            json.dump(sorted(keys.values(), key=lambda x: x["win"]), f,
                      indent=1)
    return out, rel_win


def load_windows(path: str = WINDOWS_JSON) -> list:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def active_windows(when: datetime, windows: list | None = None) -> list:
    """Window numbers in force at `when` (local time)."""
    day = DAYS[when.weekday()]
    m = when.hour * 60 + when.minute
    return [w["win"] for w in (windows if windows is not None
                               else load_windows())
            if day in w["days"] and any(a <= m < b for a, b in w["spans"])]


def active_attributes(when: datetime, windows: list | None = None) -> list:
    return [f"{ATTR_PREFIX}{k}" for k in active_windows(when, windows)]


def mode_for(nd: str, mode_name: str, when: datetime):
    """Copy of a travel mode with the time-of-day bans active at `when`."""
    import arcpy
    tm = arcpy.nax.TravelMode(arcpy.nax.GetTravelModes(nd)[mode_name])
    names = [a.name for a in arcpy.Describe(nd).attributes]
    extra = [a for a in active_attributes(when) if a in names]
    tm.restrictions = list(tm.restrictions) + extra
    return tm
