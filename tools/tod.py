"""Time-of-day turn bans for the Brisbane OSM network (standalone copy).

Some turn bans only apply at certain times, e.g. "no right turn
Mon-Fri 07:00-09:00". In the network each time window is a restriction
attribute "TOD Turns <n>" (n = 1..19). They are OFF in every travel mode.
To route at a given time, add the attributes that are in force at that
time to the travel mode. The windows are listed in tod_windows.json (next
to the geodatabase).

Use from the Python window in ArcGIS Pro:

    import sys; sys.path.insert(0, r"<release folder>\\tools")
    import tod, datetime
    when = datetime.datetime(2026, 12, 8, 8, 0)          # Tue 08:00
    tm = tod.mode_for(r"<release folder>\\BrisbaneOSM.gdb\\Transport\\BrisbaneOSM_ND",
                      "Driving Time", when)
    rt = arcpy.nax.Route(nd); rt.travelMode = tm; rt.timeOfDay = when

or use the "Apply timed turn bans" tool in the toolbox on a Route / VRP
layer. Public / school holidays are ignored: every Monday-Friday is a
normal weekday.
"""
import json
import os
from datetime import datetime

ATTR_PREFIX = "TOD Turns "
DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
HERE = os.path.dirname(os.path.abspath(__file__))
WINDOWS_JSON = os.path.join(os.path.dirname(HERE), "tod_windows.json")


def load_windows(path: str = WINDOWS_JSON) -> list:
    """The time windows: [{"win", "key", "days", "spans" (minutes)}]."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"tod_windows.json not found: {path}")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def active_windows(when: datetime, windows: list | None = None) -> list:
    """Window numbers in force at `when` (local Brisbane time)."""
    day = DAYS[when.weekday()]
    m = when.hour * 60 + when.minute
    return [w["win"] for w in (windows if windows is not None
                               else load_windows())
            if day in w["days"] and any(a <= m < b for a, b in w["spans"])]


def active_attributes(when: datetime, windows: list | None = None) -> list:
    """Restriction attribute names to switch on at `when`."""
    return [f"{ATTR_PREFIX}{k}" for k in active_windows(when, windows)]


def mode_for(nd: str, mode_name: str, when: datetime,
             windows_json: str = WINDOWS_JSON):
    """Copy of a travel mode with the timed bans in force at `when`."""
    import arcpy
    tm = arcpy.nax.TravelMode(arcpy.nax.GetTravelModes(nd)[mode_name])
    names = {a.name for a in arcpy.Describe(nd).attributes}
    extra = [a for a in active_attributes(when, load_windows(windows_json))
             if a in names]
    tm.restrictions = list(tm.restrictions) + extra
    return tm
