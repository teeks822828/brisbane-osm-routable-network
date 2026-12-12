"""Historical-traffic model shared by 07_traffic.py and 08_fit_tmr.py.

Pure Python (no arcpy) so it can be unit-tested.

Speed factors follow the Network Analyst DailyProfiles convention: travel time on an
edge in slot k = free-flow time / factor[k].  Slot k = 15-minute interval
starting k*15 minutes after midnight (96 slots).

Two kinds of profile:
  * TMR corridor profiles: an edge direction covered by a TMR Bluetooth link
    gets factor[k] = our free-flow link time / (a_tmr * TMR observed time[k]).
  * Class profiles for everything else: travel-time multiplier
    m[k] = a_g + b_g * c[k], factor = 1 / m, where c[k] is the TMR
    congestion index (observed / free-flow - 1, median over links) for the
    motorway or arterial shape, and a_g, b_g are fitted on the TMR
    links (08_fit_tmr.py; data/traffic_params.json).
"""
from __future__ import annotations

import math
from statistics import median

SLOTS = 96
FACTOR_MIN, FACTOR_MAX = 0.08, 1.6

GROUPS = ["mwy", "trunk", "primary", "secondary", "tertiary", "local", "cbd"]
GROUP_SHAPE = {"mwy": "mwy", "trunk": "mwy", "primary": "art",
               "secondary": "art", "tertiary": "art", "local": "art",
               "cbd": "art"}
DEFAULT_PARAMS = {  # used when data/traffic_params.json is missing
    "a_tmr": 1.0,
    "mwy": [1.0, 0.6], "trunk": [1.0, 0.6], "primary": [1.0, 0.6],
    "secondary": [1.0, 0.5], "tertiary": [1.0, 0.4], "local": [1.0, 0.2],
    "cbd": [1.0, 0.6],
}
KGS = (153.02337, -27.468401)
CBD_RADIUS_KM = 2.0
MWY = {"motorway", "motorway_link", "trunk", "trunk_link"}


def group_of(highway: str, lon: float, lat: float) -> str:
    h = (highway or "").replace("_link", "")
    if h == "motorway":
        return "mwy"
    if h == "trunk":
        return "trunk"
    dx = (lon - KGS[0]) * 98.6
    dy = (lat - KGS[1]) * 111.0
    if math.hypot(dx, dy) <= CBD_RADIUS_KM:
        return "cbd"
    if h in ("primary", "secondary", "tertiary"):
        return h
    return "local"


def clip(v: float) -> float:
    return max(FACTOR_MIN, min(FACTOR_MAX, v))


def congestion_shape(links: list) -> list:
    """Median congestion index per slot over TMR link profiles
    (each a list of 96 seconds with its free-flow seconds)."""
    out = []
    for k in range(SLOTS):
        vals = [max(0.0, p[k] / ff - 1.0) for p, ff in links if ff > 0]
        out.append(median(vals) if vals else 0.0)
    return out


def class_factors(a: float, b: float, shape: list) -> list:
    return [round(clip(1.0 / (a + b * c)), 4) for c in shape]


def tmr_factors(our_ff_min: float, observed_s: list, a_tmr: float) -> list:
    our_s = our_ff_min * 60.0
    return [round(clip(our_s / (a_tmr * t)), 4) if t > 0 else 1.0
            for t in observed_s]


def slot_of(minutes_after_midnight: float) -> int:
    return int(minutes_after_midnight // 15) % SLOTS
