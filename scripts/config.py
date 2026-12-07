"""Shared configuration for the Brisbane OSM car network build.

Every script in this folder imports from here so the build can be re-run
end-to-end with one set of paths and rules.
"""
import os

# Paths are relative to the release folder (the parent of scripts/).
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
DATA = os.path.join(ROOT, "data")
OSM_DIR = os.path.join(DATA, "osm")
PBF = os.path.join(OSM_DIR, "australia-latest.osm.pbf")
EXTRACT_PKL = os.path.join(OSM_DIR, "brisbane_extract.pkl")
EXTRACT_META = os.path.join(OSM_DIR, "extract_meta.json")

# BRN_WORK = another folder for a side build: its gdb, logs and build data
# go there instead.
WORK = os.environ.get("BRN_WORK", "")
WORK_DATA = os.path.join(WORK, "data") if WORK else DATA
GDB = os.path.join(WORK or ROOT, "BrisbaneOSM.gdb")
FDS_NAME = "Transport"
FDS = os.path.join(GDB, FDS_NAME)
STREETS = os.path.join(FDS, "Streets")
TURNS = os.path.join(FDS, "Turns")
ND_NAME = "BrisbaneOSM_ND"
ND = os.path.join(FDS, ND_NAME)

# build statistics and the list of OSM turn restrictions that could not be
# converted
LOG_DIR = os.path.join(WORK or ROOT, "build_logs")

# Brisbane City LGA + ~15 km buffer (lon/lat, WGS84 ~ GDA2020)
BBOX = (152.65, -27.80, 153.35, -27.15)
OUT_WKID = 7856      # GDA2020 / MGA zone 56
GEO_WKID = 7844      # GDA2020 geographic (OSM WGS84 treated as GDA2020)

# ---------------------------------------------------------------- car rules
CAR_HIGHWAYS = {
    "motorway", "motorway_link", "trunk", "trunk_link",
    "primary", "primary_link", "secondary", "secondary_link",
    "tertiary", "tertiary_link", "unclassified", "residential",
    "living_street", "service", "road",
}
# highway=track is only kept when cars are explicitly allowed
CONDITIONAL_HIGHWAYS = {"track"}

DEFAULT_SPEED = {          # km/h when maxspeed is missing
    "motorway": 100, "motorway_link": 60,
    "trunk": 80, "trunk_link": 50,
    "primary": 70, "primary_link": 50,
    "secondary": 60, "secondary_link": 40,
    "tertiary": 60, "tertiary_link": 40,
    "unclassified": 50, "residential": 50, "road": 40,
    "living_street": 10, "service": 20, "track": 20,
    "ferry": 5, "busway": 70, "bus_guideway": 70,
}
SERVICE_SPEED = {"parking_aisle": 10, "driveway": 10, "drive-through": 10}

HIERARCHY = {  # Esri hierarchy 1 = major ... 3 = local
    "motorway": 1, "motorway_link": 1, "trunk": 1, "trunk_link": 1,
    "primary": 2, "primary_link": 2, "secondary": 2, "secondary_link": 2,
    "busway": 2, "bus_guideway": 2,
}
ROAD_CLASS = {  # integer class code used for symbology
    "motorway": 1, "motorway_link": 2, "trunk": 3, "trunk_link": 4,
    "primary": 5, "primary_link": 6, "secondary": 7, "secondary_link": 8,
    "tertiary": 9, "tertiary_link": 10, "unclassified": 11,
    "residential": 12, "living_street": 13, "road": 14, "service": 15,
    "track": 16, "ferry": 20, "busway": 17, "bus_guideway": 17,
}

FERRY_TOTAL_MINUTES = 10.0   # Moggill ferry crossing incl. typical wait

NO_ACCESS = {"no", "private", "agricultural", "forestry", "emergency",
             "military", "discouraged_no"}
YES_ACCESS = {"yes", "permissive", "designated", "destination",
              "customers", "delivery"}

# barrier nodes that stop a car (unless an access tag on the node allows cars)
BLOCKING_BARRIERS = {
    "bollard", "block", "jersey_barrier", "bus_trap", "sump_buster",
    "chain", "kissing_gate", "stile", "turnstile", "log", "debris",
    "planter", "fence", "wall", "full-height_turnstile",
    "motorcycle_barrier", "barrier_board", "rope",
}
GATE_BARRIERS = {"gate", "swing_gate", "sliding_gate", "lift_gate"}

TAG_KEYS = {  # way tags carried through the extract
    "highway", "name", "ref", "oneway", "oneway:motor_vehicle",
    "oneway:motorcar", "oneway:vehicle", "junction", "maxspeed",
    "maxspeed:forward", "maxspeed:backward", "bridge", "tunnel", "layer",
    "access", "vehicle", "motor_vehicle", "motorcar", "bus", "psv",
    "service", "route", "toll", "surface", "tracktype", "area",
    "access:conditional", "motor_vehicle:conditional",
    "motorcar:conditional", "covered", "lanes", "construction",
    "foot", "bicycle", "noexit", "4wd_only",
    "motor_vehicle:forward", "motor_vehicle:backward",
    "motorcar:forward", "motorcar:backward",
    "vehicle:forward", "vehicle:backward", "access:forward",
    "access:backward",
    # bus mode
    "oneway:bus", "oneway:psv", "bus:forward", "bus:backward",
    "psv:forward", "psv:backward", "busway", "busway:left",
    "busway:right", "busway:both", "lanes:bus", "lanes:psv",
    "bus:lanes", "psv:lanes",
    # vehicle dimension limits (parameterised restrictions)
    "maxheight", "maxheight:physical", "maxweight", "maxweight:signed",
    "maxlength", "hgv",
    # lane arrows, motorroad
    "turn:lanes", "turn:lanes:forward", "turn:lanes:backward", "motorroad",
}
NODE_TAG_KEYS = {"barrier", "access", "vehicle", "motor_vehicle",
                 "motorcar", "highway", "bus", "psv", "direction",
                 "traffic_signals:direction", "crossing",
                 "maxheight", "maxheight:physical", "maxweight", "maxlength"}

# ---------------------------------------------------------------- bus mode
# Ways buses may use beyond the car network: highway=busway / bus_guideway,
# and car roads closed to general traffic but open to bus / psv.
BUS_HIGHWAYS = {"busway", "bus_guideway"}
BUS_DEFAULT_HEIGHT_M = 3.5     # typical city bus; travel-mode parameter

# junction delays (seconds) added to the approach direction of an edge.
# Network modelling of control delay, not traffic calibration.
DELAY_NODES = {"traffic_signals": 12.0, "stop": 5.0, "give_way": 3.0}
DELAY_MIN_SEG_M = 25.0   # skip on very short links (inside signal boxes)

# Global turn delays (04_build_network.TURN_DELAYS) on the time attributes.
TURN_DELAYS = True
