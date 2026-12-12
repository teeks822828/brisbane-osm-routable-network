"""Step 2: create and build the network dataset BrisbaneOSM_ND.

Approach: let arcpy create a bare network dataset (so class ids are right),
export its template, rewrite the template XML with our attributes, travel
modes, elevation fields and directions settings, then recreate the network
dataset from that template and build it.

Attributes
  costs:        Minutes (free-flow, per direction), Kilometers
  restrictions: Oneway, Turn Restrictions (prohibit),
                Avoid Private Roads, Through Traffic Prohibited (avoid),
                Avoid Ferries, Avoid Toll Roads (off in default modes)
  hierarchy:    Hierarchy (1 motorway/trunk, 2 primary/secondary, 3 other)
Travel modes: "Driving Time" (VRP default) and "Driving Distance";
U-turns at dead ends only, hierarchy on.
"""
import json
import os
import sys
import tempfile
import xml.etree.ElementTree as ET

import arcpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

XSI = "http://www.w3.org/2001/XMLSchema-instance"
CONST = "{318C4B91-F5D2-467A-996C-0AB51B0D8FF2}"
FIELD = "{68055FC4-37D5-4BD0-81A5-CD177A29759C}"
TRAFFIC = "{848AA108-2899-4830-9405-4B02AD3CD312}"   # historical traffic
FUNC = "{92B433F5-556E-4A39-B674-D02213634CC4}"      # function evaluator
PROFILES = os.path.join(C.GDB, "DailyProfiles")
JOIN = os.path.join(C.GDB, "Streets_DailyProfiles")
HAS_TRAFFIC = arcpy.Exists(PROFILES) and arcpy.Exists(JOIN)
ET.register_namespace("xsi", XSI)
ET.register_namespace("xs", "http://www.w3.org/2001/XMLSchema")

# (name, usage, datatype, units, params[(name, default)], use_by_default)
ATTRS = [
    ("Minutes", "Cost", "Double", "Minutes", [], False),
    ("Kilometers", "Cost", "Double", "Kilometers", [], False),
    ("Oneway", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", -1)], True),
    ("Turn Restrictions", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", -1)], True),
    ("Avoid Private Roads", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", 5)], False),
    ("Through Traffic Prohibited", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", 2)], False),
    ("Avoid Ferries", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", 2)], False),
    ("Avoid Toll Roads", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", 2)], False),
    ("Hierarchy", "Hierarchy", "Integer", "Unknown", [], False),
]
# historical traffic (standard Network Analyst layout): length for the evaluator,
# weekday/weekend fallbacks and the time-aware TravelTime cost
TRAFFIC_ATTRS = [
    ("Meters", "Cost", "Double", "Meters", [], False),
    ("WeekdayFallbackTravelTime", "Cost", "Double", "Minutes", [], False),
    ("WeekendFallbackTravelTime", "Cost", "Double", "Minutes", [], False),
    ("TravelTime", "Cost", "Double", "Minutes", [], False),
]
if HAS_TRAFFIC:
    ATTRS = ATTRS + TRAFFIC_ATTRS

HAS_BUS = "bus_ok" in [f.name for f in arcpy.ListFields(C.STREETS)]
H_PARAM, W_PARAM, L_PARAM = ("Vehicle Height (meters)",
                             "Vehicle Weight (tonnes)",
                             "Vehicle Length (meters)")
# Bus mode (same network, own travel mode).  Car modes add "Bus Only
# Roads"; the Bus mode uses its own oneway / turn / suitability rules.
# Dimension restrictions compare a descriptor with a travel-mode parameter
# (function evaluator: restricted when limit < vehicle value); 0 = off.
BUS_ATTRS = [
    ("Bus Only Roads", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", -1)], True),
    ("No Buses", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", -1)], False),
    ("Bus Oneway", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", -1)], False),
    ("Bus Turn Restrictions", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", -1)], False),
    ("Bus Unsuitable Roads", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", -1)], False),
    ("Bus Avoid Service Roads", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", 5)], False),
    ("Bus Avoid Local Streets", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", 1.3)], False),
    # usage < 1 = prefer (0.8 = prefer low; 0.5 overshot): express trips with few
    # stops otherwise take the parallel motorway instead of the busway
    ("Bus Prefer Busways", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", 0.8)], False),
    ("Max Height (meters)", "Descriptor", "Double", "Meters", [], False),
    ("Max Weight (tonnes)", "Descriptor", "Double", "Unknown", [], False),
    ("Max Length (meters)", "Descriptor", "Double", "Meters", [], False),
    ("Height Restriction", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", -1), (H_PARAM, 0, "General")], False),
    ("Weight Restriction", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", -1), (W_PARAM, 0, "General")], False),
    ("Length Restriction", "Restriction", "Boolean", "Unknown",
     [("Restriction Usage", -1), (L_PARAM, 0, "General")], False),
]
if HAS_BUS:
    ATTRS = ATTRS + BUS_ATTRS
_NOLIM = "99 if !{f}! <= 0 else !{f}!"

# per attribute: {"FT": expr, "TF": expr} on Streets, or {"TURN": expr}
EXPR = {
    "Minutes": {"FT": "!ft_minutes!", "TF": "!tf_minutes!"},
    "Kilometers": {"FT": "!km!", "TF": "!km!"},
    "Oneway": {"FT": "!oneway! == 'TF'", "TF": "!oneway! == 'FT'"},
    "Turn Restrictions": {"TURN": "True"},
    "Avoid Private Roads": {"FT": "!acc_private! == 1",
                            "TF": "!acc_private! == 1"},
    "Through Traffic Prohibited": {"FT": "!acc_dest! == 1",
                                   "TF": "!acc_dest! == 1"},
    "Avoid Ferries": {"FT": "!ferry! == 1", "TF": "!ferry! == 1"},
    "Avoid Toll Roads": {"FT": "!toll! == 1", "TF": "!toll! == 1"},
    "Hierarchy": {"FT": "!hierarchy!", "TF": "!hierarchy!"},
    "Meters": {"FT": "!length_m!", "TF": "!length_m!"},
    "WeekdayFallbackTravelTime": {"FT": "!ft_minutes!", "TF": "!tf_minutes!"},
    "WeekendFallbackTravelTime": {"FT": "!ft_minutes!", "TF": "!tf_minutes!"},
    "TravelTime": {"FT": "TRAFFIC", "TF": "TRAFFIC"},
    "Bus Only Roads": {"FT": "!car_ok! == 0", "TF": "!car_ok! == 0"},
    "No Buses": {"FT": "!bus_ok! == 0", "TF": "!bus_ok! == 0"},
    "Bus Oneway": {"FT": "!bus_oneway! == 'TF'", "TF": "!bus_oneway! == 'FT'"},
    "Bus Turn Restrictions": {"TURN": "!bus_exempt! != 1"},
    "Bus Unsuitable Roads": {
        "FT": "!service! in ('parking_aisle', 'drive-through', 'driveway') "
              "and !car_ok! == 1",
        "TF": "!service! in ('parking_aisle', 'drive-through', 'driveway') "
              "and !car_ok! == 1"},
    "Bus Avoid Service Roads": {
        "FT": "!highway! == 'service' and !car_ok! == 1 and "
              "!service! != 'bus'",
        "TF": "!highway! == 'service' and !car_ok! == 1 and "
              "!service! != 'bus'"},
    "Bus Avoid Local Streets": {
        "FT": "!highway! in ('residential', 'unclassified', "
              "'living_street', 'road')",
        "TF": "!highway! in ('residential', 'unclassified', "
              "'living_street', 'road')"},
    "Bus Prefer Busways": {
        "FT": "!highway! in ('busway', 'bus_guideway')",
        "TF": "!highway! in ('busway', 'bus_guideway')"},
    "Max Height (meters)": {"FT": _NOLIM.format(f="maxheight_m"),
                            "TF": _NOLIM.format(f="maxheight_m")},
    "Max Weight (tonnes)": {"FT": _NOLIM.format(f="maxweight_t").replace(
        "99", "999"), "TF": _NOLIM.format(f="maxweight_t").replace(
        "99", "999")},
    "Max Length (meters)": {"FT": _NOLIM.format(f="maxlength_m"),
                            "TF": _NOLIM.format(f="maxlength_m")},
    "Height Restriction": {"FT": ("FUNC", "Max Height (meters)", "<",
                                  H_PARAM),
                           "TF": ("FUNC", "Max Height (meters)", "<",
                                  H_PARAM)},
    "Weight Restriction": {"FT": ("FUNC", "Max Weight (tonnes)", "<",
                                  W_PARAM),
                           "TF": ("FUNC", "Max Weight (tonnes)", "<",
                                  W_PARAM)},
    "Length Restriction": {"FT": ("FUNC", "Max Length (meters)", "<",
                                  L_PARAM),
                           "TF": ("FUNC", "Max Length (meters)", "<",
                                  L_PARAM)},
}
TIME_AWARE = {"TravelTime"}

# time-of-day turn bans (tod.py, candidate build with BRN_TOD=1): timed
# turns carry tod_win > 0; the always-on turn attributes skip them and each
# window gets its own restriction, off by default, switched on per solve
HAS_TOD = "tod_win" in [f.name for f in arcpy.ListFields(C.TURNS)]
if HAS_TOD:
    import tod as TOD  # noqa: E402
    EXPR["Turn Restrictions"] = {"TURN": "!tod_win! == 0"}
    if "Bus Turn Restrictions" in EXPR:
        EXPR["Bus Turn Restrictions"] = {
            "TURN": "!bus_exempt! != 1 and !tod_win! == 0"}
    for w in TOD.load_windows():
        name = f"{TOD.ATTR_PREFIX}{w['win']}"
        ATTRS = ATTRS + [(name, "Restriction", "Boolean", "Unknown",
                          [("Restriction Usage", -1)], False)]
        EXPR[name] = {"TURN": f"!tod_win! == {w['win']}"}

COMMON_RESTRICTIONS = ["Oneway", "Turn Restrictions", "Avoid Private Roads",
                       "Through Traffic Prohibited"]


def travel_mode(name, impedance, desc, time_attr=None, restrictions=None,
                overrides=None, mode_type="AUTOMOBILE"):
    params = []
    for a in ATTRS:
        for pname, val, *_ in a[4]:
            v = (overrides or {}).get((a[0], pname), val)
            params.append({"attributeName": a[0], "parameterName": pname,
                           "value": v})
    return {"name": name, "type": mode_type, "description": desc,
            "impedanceAttributeName": impedance,
            "timeAttributeName": time_attr or "Minutes",
            "distanceAttributeName": "Kilometers",
            "restrictionAttributeNames": restrictions or (
                COMMON_RESTRICTIONS + (["Bus Only Roads"] if HAS_BUS
                                       else [])),
            "attributeParameterValues": params, "useHierarchy": False,
            "uturnAtJunctions": "esriNFSBAtDeadEndsOnly",
            "simplificationTolerance": 2,
            "simplificationToleranceUnits": "esriMeters"}


BUS_RESTRICTIONS = ["Bus Oneway", "Bus Turn Restrictions", "No Buses",
                    "Avoid Private Roads", "Bus Unsuitable Roads",
                    "Bus Avoid Service Roads", "Bus Avoid Local Streets",
                    "Bus Prefer Busways",
                    "Height Restriction"]


_RULES = ("Obeys oneway and turn restrictions; avoids private and "
          "destination-only roads; U-turns at dead ends only; exact solve "
          "(hierarchy attribute present but not used).")
if HAS_TRAFFIC:
    TRAVEL_MODES = [
        travel_mode("Driving Time", "TravelTime",
                    "Car, fastest route with historical traffic (15-minute "
                    "weekday/weekend profiles from TMR Bluetooth travel times "
                    "2022-23). Set a time of day to use traffic; "
                    "without one it uses free-flow minutes. " + _RULES,
                    "TravelTime"),
        travel_mode("Driving Time Free-flow", "Minutes",
                    "Car, fastest route on free-flow minutes. " + _RULES),
        travel_mode("Driving Distance", "Kilometers",
                    "Car, shortest route by distance (times reported with "
                    "historical traffic). " + _RULES, "TravelTime"),
    ]
    if HAS_BUS:
        TRAVEL_MODES.append(travel_mode(
            "Bus", "TravelTime",
            "Council bus: busways and bus-only roads allowed; bus oneway "
            "and turn rules (OSM except=bus honoured); no parking aisles / "
            "driveways; service roads strongly and local streets mildly "
            "avoided (prefers arterials); height restriction on with "
            f"vehicle height {C.BUS_DEFAULT_HEIGHT_M} m (change the 'Vehicle "
            "Height (meters)' parameter); weight / length restrictions "
            "available but off; U-turns at dead ends only; historical "
            "traffic as for cars (busways uncongested).",
            "TravelTime", BUS_RESTRICTIONS,
            {("Height Restriction", H_PARAM): C.BUS_DEFAULT_HEIGHT_M},
            "TRUCK"))
else:
    TRAVEL_MODES = [
        travel_mode("Driving Time", "Minutes",
                    "Car, fastest route on free-flow minutes. " + _RULES),
        travel_mode("Driving Distance", "Kilometers",
                    "Car, shortest route by distance. " + _RULES),
    ]


# ------------------------------------------------------------ xml helpers

def el(parent, tag, text=None, xtype=None, nil=False):
    e = ET.SubElement(parent, tag)
    if xtype:
        e.set(f"{{{XSI}}}type", xtype)
    if nil:
        e.set(f"{{{XSI}}}nil", "true")
    if text is not None:
        e.text = str(text)
    return e


def prop(arr, key, value, vtype):
    p = el(arr, "PropertySetProperty", xtype="typens:PropertySetProperty")
    el(p, "Key", key)
    el(p, "Value", value, xtype=vtype)
    return p


def evaluator_data(parent, items):
    d = el(parent, "NetworkEvaluatorData", xtype="typens:PropertySet")
    arr = el(d, "PropertyArray", xtype="typens:ArrayOfPropertySetProperty")
    for k, v, t in items:
        prop(arr, k, v, t)


def add_attribute(root_attrs, aid, spec):
    name, usage, dtype, units, params, by_default = spec
    a = el(root_attrs, "EvaluatedNetworkAttribute",
           xtype="typens:EvaluatedNetworkAttribute")
    el(a, "ID", aid)
    el(a, "Name", name)
    el(a, "Units", units)
    el(a, "DataType", f"esriNADT{dtype}")
    el(a, "UsageType", f"esriNAUT{usage}")
    el(a, "UserData", nil=True)
    el(a, "UseByDefault", "true" if by_default else "false")
    ps = el(a, "AttributeParameters",
            xtype="typens:ArrayOfNetworkAttributeParameter")
    for pname, val, *usage in params:
        p = el(ps, "NetworkAttributeParameter",
               xtype="typens:NetworkAttributeParameter")
        el(p, "Name", pname)
        el(p, "VarType", 5)
        el(p, "Value", val, xtype="xs:double")
        el(p, "DefaultValue", val, xtype="xs:double")
        el(p, "ParameterUsageType",
           f"esriNAPUT{usage[0] if usage else 'Restriction'}")
    el(a, "TimeAware", "true" if name in TIME_AWARE else "false")


def default_value(dtype):
    if dtype == "Boolean":
        return "false", "xs:boolean"
    if dtype == "Integer":
        return "0", "xs:int"
    return "0", "xs:double"


# Global turn delay evaluator (as in Pro's Indoors templates).
# Road categories come from the Hierarchy attribute: 1 = primary
# (motorway/trunk), 2 = secondary (primary/secondary roads), 3 = local;
# "Major" = primary or secondary.  Queensland drives on the left, so RIGHT
# turns cross oncoming traffic and get the larger delay.  Signal delays are
# already in the edge times (osm_rules.junction_delays); these are the extra
# turning seconds.  (angle, from, to, cross, seconds) - specific rows first.
GLOBAL_TURN = "{CE072DE5-8C43-4D4F-945B-5FCEB34A7281}"
TURN_DELAY_ATTRS = {"Minutes", "TravelTime"}
# Network Analyst road categories come from the Hierarchy attribute: Primary = 1
# (motorway / trunk), Secondary = 2 (primary / secondary), Local = 3.
# From/To take Local / Secondary / Primary; the cross category takes None /
# Local / Major (= primary or secondary) / Any.  Rows match top-down.
_L, _S, _M = "esriNRCLocal", "esriNRCSecondary", "esriNRCPrimary"
_XMAJ = "esriNRCMajor"
_RIGHT = {(_L, _L): 3, (_L, _S): 10, (_L, _M): 8, (_S, _L): 6, (_S, _S): 8,
          (_S, _M): 6, (_M, _L): 4, (_M, _S): 5, (_M, _M): 2}
_LEFT = {(_L, _L): 1, (_L, _S): 4, (_L, _M): 3, (_S, _L): 2, (_S, _S): 3,
         (_S, _M): 2, (_M, _L): 1, (_M, _S): 2, (_M, _M): 1}
TURN_DELAYS = (
    [("esriNTACStraight", _L, _L, _XMAJ, 4)]   # local across a major road
    + [("esriNTACRight", f, t, "esriNRCAny", v) for (f, t), v in
       _RIGHT.items()]
    + [("esriNTACLeft", f, t, "esriNRCAny", v) for (f, t), v in
       _LEFT.items()]
    + [("esriNTACReverse", f, t, "esriNRCAny", 20) for f in (_L, _S, _M)
       for t in (_L, _S, _M)])


def global_turn_delay(na):
    el(na, "NetworkEvaluatorCLSID", GLOBAL_TURN)
    el(na, "NetworkEdgeDirection", "esriNEDNone")
    d = el(na, "NetworkEvaluatorData", xtype="typens:PropertySet")
    arr = el(d, "PropertyArray", xtype="typens:ArrayOfPropertySetProperty")
    for k, v, t in (("Version", 1, "xs:short"),
                    ("MaxStraightTurnDeflectionAngle", 30, "xs:int"),
                    ("MaxReverseTurnDeflectionAngle", 30, "xs:int"),
                    ("UseCustomRoadCategoryRanges", "false", "xs:boolean"),
                    ("CustomPrimaryRoadCategoryMaxValue", 1, "xs:int"),
                    ("CustomSecondaryRoadCategoryMaxValue", 2, "xs:int"),
                    ("DefaultSeconds", 0, "xs:double")):
        prop(arr, k, v, t)
    p = el(arr, "PropertySetProperty", xtype="typens:PropertySetProperty")
    el(p, "Key", "NetworkGlobalTurnDelayCategories")
    v = el(p, "Value", xtype="typens:ArrayOfNetworkGlobalTurnDelayCategory")
    for ang, fr, to, cr, sec in TURN_DELAYS:
        c = el(v, "NetworkGlobalTurnDelayCategory",
               xtype="typens:NetworkGlobalTurnDelayCategory")
        el(c, "AngleCategory", ang)
        el(c, "FromRoadCategory", fr)
        el(c, "ToRoadCategory", to)
        el(c, "CrossRoadCategory", cr)
        el(c, "Seconds", sec)


def add_assignments(assigns, spec):
    name, _, dtype, *_ = spec
    val, vtype = default_value(dtype)
    for etype in ("esriNETJunction", "esriNETEdge", "esriNETTurn"):
        na = el(assigns, "NetworkAssignment", xtype="typens:NetworkAssignment")
        if (etype == "esriNETTurn" and getattr(C, "TURN_DELAYS", False)
                and name in TURN_DELAY_ATTRS):
            el(na, "IsDefault", "true")
            el(na, "ID", -1)
            el(na, "NetworkAttributeName", name)
            el(na, "NetworkElementType", etype)
            global_turn_delay(na)
            continue
        el(na, "IsDefault", "true")
        el(na, "ID", -1)
        el(na, "NetworkAttributeName", name)
        el(na, "NetworkElementType", etype)
        el(na, "NetworkEvaluatorCLSID", CONST)
        el(na, "NetworkEdgeDirection", "esriNEDNone")
        evaluator_data(na, [("Version", 1, "xs:short"),
                            ("ConstantValue", val, vtype)])
    for key, expr in EXPR[name].items():
        src = "Turns" if key == "TURN" else "Streets"
        direction = {"FT": "esriNEDAlongDigitized",
                     "TF": "esriNEDAgainstDigitized",
                     "TURN": "esriNEDNone"}[key]
        na = el(assigns, "NetworkAssignment", xtype="typens:NetworkAssignment")
        el(na, "IsDefault", "false")
        el(na, "ID", -1)
        el(na, "NetworkAttributeName", name)
        el(na, "NetworkSourceName", src)
        if isinstance(expr, tuple) and expr[0] == "FUNC":
            el(na, "NetworkEvaluatorCLSID", FUNC)
            el(na, "NetworkEdgeDirection", direction)
            evaluator_data(na, [
                ("Version", 1, "xs:short"),
                ("Arg1AttributeNameOrConstantValue", expr[1], "xs:string"),
                ("Operator", expr[2], "xs:string"),
                ("Arg2ParameterNameOrConstantValue", expr[3], "xs:string")])
            continue
        if expr == "TRAFFIC":
            el(na, "NetworkEvaluatorCLSID", TRAFFIC)
            el(na, "NetworkEdgeDirection", direction)
            evaluator_data(na, [
                ("Version", 1, "xs:short"),
                ("WeekdayFallbackAttributeName",
                 "WeekdayFallbackTravelTime", "xs:string"),
                ("WeekendFallbackAttributeName",
                 "WeekendFallbackTravelTime", "xs:string"),
                ("TimeNeutralAttributeName", "Minutes", "xs:string")])
            continue
        el(na, "NetworkEvaluatorCLSID", FIELD)
        el(na, "NetworkEdgeDirection", direction)
        evaluator_data(na, [("Version", 2, "xs:short"),
                            ("Expression", expr, "xs:string"),
                            ("PreLogic", "", "xs:string"),
                            ("Language", "Python", "xs:string")])


def replace_child(root, tag, new):
    old = root.find(tag)
    idx = list(root).index(old)
    root.remove(old)
    root.insert(idx, new)


def _root_namespaces(xml_path):
    """Namespace declarations of the source root (ElementTree drops the ones
    only used inside attribute values, e.g. typens)."""
    with open(xml_path, encoding="utf-8") as f:
        head = f.read(2000)
    start = head.index("<DENetworkDataset")
    tag = head[start:head.index(">", start)]
    import re
    return dict(re.findall(r'xmlns:(\w+)="([^"]+)"', tag) +
                re.findall(r"xmlns:(\w+)='([^']+)'", tag))


def add_traffic_data(root):
    """TrafficData block following the standard Network Analyst layout
    with 15-minute slices instead of 5."""
    td = ET.Element("TrafficData")
    td.set(f"{{{XSI}}}type", "typens:TrafficData")
    el(td, "ProfilesTableName", "DailyProfiles")
    el(td, "TimeSliceDurationInMinutes", 15)
    el(td, "FirstTimeSliceStartTime", "1899-12-30T00:00:00")
    el(td, "FirstTimeSliceFieldName", "SpeedFactor_0000")
    el(td, "LastTimeSliceFieldName", "SpeedFactor_2345")
    el(td, "JoinTableName", "Streets_DailyProfiles")
    el(td, "JoinTableBaseTravelTimeFieldName", "")
    el(td, "JoinTableBaseTravelTimeUnits", "Minutes")
    ids = el(td, "JoinTableProfileIDFieldNames", xtype="typens:ArrayOfString")
    for i in range(1, 8):
        el(ids, "String", f"PROFILE_{i}")
    el(td, "TrafficLengthAttributeName", "Meters")
    el(td, "JoinTableBaseSpeedFieldName", "SPFREEFLOW")
    el(td, "JoinTableBaseSpeedUnits", "KilometersPerHour")
    el(td, "DynamicTrafficTableName", "")
    el(td, "DynamicTrafficTMCFieldName", "")
    el(td, "TrafficFeedLocation", nil=True)
    old = root.find("TrafficData")
    if old is not None:
        root.remove(old)
    bt = root.find("BuildTime")
    if bt is not None:
        root.insert(list(root).index(bt), td)
    else:
        root.append(td)


def rewrite_template(src_xml, dst_xml):
    nss = _root_namespaces(src_xml)
    tree = ET.parse(src_xml)
    root = tree.getroot()
    root.find("CatalogPath").text = f"/FD={C.FDS_NAME}/ND={C.ND_NAME}"
    root.find("Name").text = C.ND_NAME
    root.find("LogicalNetworkName").text = C.ND_NAME
    root.find("SystemJunctionSources/SystemJunctionSource/Name").text = \
        f"{C.ND_NAME}_Junctions"

    # directions (inserted after SupportsTurns)
    nd = ET.Element("NetworkDirections")
    nd.set(f"{{{XSI}}}type", "typens:NetworkDirections")
    el(nd, "DefaultOutputLengthUnits", "esriNAUKilometers")
    el(nd, "LengthAttributeName", "Kilometers")
    el(nd, "TimeAttributeName", "Minutes")
    el(nd, "RoadClassAttributeName", "")
    el(nd, "SignpostFeatureClassName", "")
    el(nd, "SignpostStreetsTableName", "")
    root.insert(list(root).index(root.find("SupportsTurns")) + 1, nd)

    # travel modes
    props = ET.Element("Properties")
    props.set(f"{{{XSI}}}type", "typens:PropertySet")
    arr = el(props, "PropertyArray", xtype="typens:ArrayOfPropertySetProperty")
    tm = el(arr, "PropertySetProperty", xtype="typens:PropertySetProperty")
    el(tm, "Key", "NetworkTravelModes")
    tv = el(tm, "Value", xtype="typens:PropertySet")
    tarr = el(tv, "PropertyArray", xtype="typens:ArrayOfPropertySetProperty")
    prop(tarr, "TravelModeCount", len(TRAVEL_MODES), "xs:int")
    for i, m in enumerate(TRAVEL_MODES):
        prop(tarr, f"TravelMode{i}", json.dumps(m), "xs:string")
    prop(arr, "DefaultTravelModeName", TRAVEL_MODES[0]["name"], "xs:string")
    replace_child(root, "Properties", props)

    # edge source: elevation fields + street names for directions
    efs = root.find("EdgeFeatureSources/EdgeFeatureSource")
    efs.find("FromElevationFieldName").text = "f_zlev"
    efs.find("ToElevationFieldName").text = "t_zlev"
    nsd = ET.Element("NetworkSourceDirections")
    nsd.set(f"{{{XSI}}}type", "typens:NetworkSourceDirections")
    el(nsd, "AdminAreaFieldName", "")
    el(nsd, "Shields", nil=True)
    snf = el(nsd, "StreetNameFields", xtype="typens:ArrayOfStreetNameFields")
    s = el(snf, "StreetNameFields", xtype="typens:StreetNameFields")
    for t in ("PrefixDirectionFieldName", "PrefixTypeFieldName",
              "StreetNameFieldName", "SuffixDirectionsFieldName",
              "SuffixTypeFieldName"):
        el(s, t, "")
    el(s, "Priority", 1)
    for t in ("HighwayDirectionFieldName", "LanguageFieldName"):
        el(s, t, "")
    el(s, "FullNameFieldName", "name")
    el(nsd, "FieldMappings", xtype="typens:ArrayOfDirectionsFieldMapping")
    efs.insert(list(efs).index(efs.find("FromElevationFieldName")), nsd)

    # attributes + assignments
    attrs = ET.Element("EvaluatedNetworkAttributes")
    attrs.set(f"{{{XSI}}}type", "typens:ArrayOfEvaluatedNetworkAttribute")
    assigns = ET.Element("NetworkAssignments")
    assigns.set(f"{{{XSI}}}type", "typens:ArrayOfNetworkAssignment")
    for i, spec in enumerate(ATTRS, start=1):
        add_attribute(attrs, i, spec)
        add_assignments(assigns, spec)
    replace_child(root, "EvaluatedNetworkAttributes", attrs)
    replace_child(root, "NetworkAssignments", assigns)

    # hierarchy
    han = ET.Element("HierarchyAttributeName")
    han.text = "Hierarchy"
    root.insert(list(root).index(root.find("HierarchyMaxValues")), han)
    hmv = root.find("HierarchyMaxValues")
    for v in (1, 2, 2147483647):
        el(hmv, "Int", v)
    if HAS_TRAFFIC:
        add_traffic_data(root)
    body = ET.tostring(root, encoding="unicode")
    decl = " ".join(f'xmlns:{k}="{v}"' for k, v in nss.items()
                    if k != "xsi")
    body = body.replace("<DENetworkDataset ", f"<DENetworkDataset {decl} ", 1)
    with open(dst_xml, "w", encoding="utf-8") as f:
        f.write(body)


def main():
    arcpy.CheckOutExtension("Network")
    arcpy.env.overwriteOutput = True
    for name in (C.ND_NAME, "Base_ND"):
        p = os.path.join(C.FDS, name)
        if arcpy.Exists(p):
            arcpy.management.Delete(p)
    arcpy.na.CreateNetworkDataset(C.FDS, "Base_ND", ["Streets", "Turns"],
                                  "ELEVATION_FIELDS")
    tmp = tempfile.mkdtemp()
    base_xml = os.path.join(tmp, "base.xml")
    arcpy.na.CreateTemplateFromNetworkDataset(os.path.join(C.FDS, "Base_ND"),
                                              base_xml)
    arcpy.management.Delete(os.path.join(C.FDS, "Base_ND"))
    tpl = os.path.join(C.WORK or C.ROOT, "network_template.xml")
    rewrite_template(base_xml, tpl)
    arcpy.na.CreateNetworkDatasetFromTemplate(tpl, C.FDS)
    res = arcpy.na.BuildNetwork(C.ND)
    print(res.getMessages())
    d = arcpy.Describe(C.ND)
    print("attributes:", [a.name for a in d.attributes])
    print("travel modes:", list(arcpy.na.GetTravelModes(C.ND).keys()))


if __name__ == "__main__":
    main()
