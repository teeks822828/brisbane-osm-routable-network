"""Unit tests for the OSM car rules. Run: python -m pytest scripts -q"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import osm_rules as R  # noqa: E402


def test_busway_and_paths_excluded():
    for hw in ("busway", "footway", "cycleway", "path", "steps",
               "pedestrian", "construction", "proposed", "bus_guideway"):
        assert R.car_access({"highway": hw})[0] is False


def test_bus_only_access_excluded():
    assert R.car_access({"highway": "primary", "access": "no",
                         "bus": "yes"})[0] is False
    assert R.car_access({"highway": "service", "motor_vehicle": "no",
                         "psv": "designated"})[0] is False


def test_private_service_excluded_but_parking_kept():
    assert R.car_access({"highway": "service", "access": "private"})[0] \
        is False
    assert R.car_access({"highway": "service",
                         "service": "parking_aisle"})[0] is True
    assert R.car_access({"highway": "service", "service": "driveway"})[0]


def test_private_residential_kept_flagged():
    assert R.car_access({"highway": "residential",
                         "access": "private"}) == (True, "private")


def test_motorcar_overrides_access():
    assert R.car_access({"highway": "service", "access": "no",
                         "motorcar": "yes"})[0] is True


def test_ferry_needs_motor_vehicle():
    assert R.car_access({"route": "ferry", "motor_vehicle": "yes"})[0]
    assert R.car_access({"route": "ferry"})[0] is False


def test_track_only_with_explicit_access():
    assert R.car_access({"highway": "track"})[0] is False
    assert R.car_access({"highway": "track", "motor_vehicle": "yes"})[0]


def test_oneway():
    assert R.oneway_dir({"oneway": "yes"}) == 1
    assert R.oneway_dir({"oneway": "-1"}) == -1
    assert R.oneway_dir({"junction": "roundabout"}) == 1
    assert R.oneway_dir({"junction": "roundabout", "oneway": "no"}) == 0
    assert R.oneway_dir({"highway": "motorway"}) == 1
    assert R.oneway_dir({"highway": "residential"}) == 0
    assert R.oneway_dir({"oneway": "yes", "oneway:motorcar": "no"}) == 0


def test_speed_parse_and_defaults():
    assert R.parse_speed("60") == 60
    assert R.parse_speed("AU:urban") == 50
    assert round(R.parse_speed("30 mph")) == 48
    assert R.speeds({}, "motorway")[0] == 100
    assert R.speeds({}, "residential")[0] == 50
    assert R.speeds({"service": "parking_aisle"}, "service")[0] == 10


def test_turn_classification():
    # heading north, then east = right turn (+90)
    a = R.turn_angle(0, 90)
    assert R.classify(a) == "right_turn"
    assert R.classify(R.turn_angle(0, 270)) == "left_turn"
    assert R.classify(R.turn_angle(0, 5)) == "straight_on"
    assert R.classify(R.turn_angle(0, 180)) == "u_turn"


def _cross_graph():
    # + junction at node 5; ways: 1 west->5, 2 5->east, 3 south->5, 4 5->north
    ways = {
        1: ((1, 5), ((0.0, 0.0), (0.001, 0.0)), {"highway": "residential"}),
        2: ((5, 2), ((0.001, 0.0), (0.002, 0.0)), {"highway": "residential"}),
        3: ((3, 5), ((0.001, -0.001), (0.001, 0.0)),
            {"highway": "residential"}),
        4: ((5, 4), ((0.001, 0.0), (0.001, 0.001)),
            {"highway": "residential"}),
    }
    return R.build_graph(ways, {})


def test_split_and_z_shared():
    g = _cross_graph()
    assert len(g.segments) == 4
    zs = {(s.tnode if s.tnode == 5 else s.fnode, s.t_z if s.tnode == 5
           else s.f_z) for s in g.segments}
    assert zs == {(5, 0)}


def test_no_left_turn_conversion():
    g = _cross_graph()
    # travelling east on way 1, left = north (way 4)
    rel = {"id": 9, "tags": {"type": "restriction",
                             "restriction": "no_left_turn"},
           "members": [("w", 1, "from"), ("n", 5, "via"), ("w", 4, "to")]}
    turns, bad, _ = R.convert_restrictions(g, [rel])
    assert not bad and len(turns) == 1
    assert [g.segments[i].way_id for i in turns[0].edges] == [1, 4]


def test_only_straight_bans_alternatives():
    g = _cross_graph()
    rel = {"id": 9, "tags": {"type": "restriction",
                             "restriction": "only_straight_on"},
           "members": [("w", 1, "from"), ("n", 5, "via"), ("w", 2, "to")]}
    turns, bad, _ = R.convert_restrictions(g, [rel])
    assert not bad
    assert sorted(g.segments[t.edges[1]].way_id for t in turns) == [3, 4]


def test_blocking_bollard_disconnects():
    ways = {
        1: ((1, 5, 2), ((0.0, 0.0), (0.001, 0.0), (0.002, 0.0)),
            {"highway": "residential"}),
    }
    g = R.build_graph(ways, {5: {"barrier": "bollard"}})
    assert len(g.segments) == 2
    a, b = g.segments
    assert a.t_z != b.f_z


def test_signal_delay_counts_arriving_direction_only():
    ways = {1: ((1, 2, 3), ((0.0, 0.0), (0.0005, 0.0), (0.001, 0.0)),
                {"highway": "primary"})}
    g = R.build_graph(ways, {})
    seg = g.segments[0]
    ft, tf = R.junction_delays(seg, {3: {"highway": "traffic_signals"}})
    assert ft == 12.0 and tf == 0.0
    ft, tf = R.junction_delays(seg, {2: {"highway": "traffic_signals",
                                         "traffic_signals:direction":
                                         "backward"}})
    assert ft == 0.0 and tf == 12.0


def test_untagged_stop_sign_only_on_approach_half():
    ways = {1: ((1, 2, 3, 4), ((0.0, 0.0), (0.0003, 0.0), (0.0006, 0.0),
                               (0.001, 0.0)), {"highway": "residential"})}
    g = R.build_graph(ways, {})
    ft, tf = R.junction_delays(g.segments[0], {3: {"highway": "stop"}})
    assert ft == 5.0 and tf == 0.0


def test_service_trap_removed_but_street_kept():
    # two-way street 1-2-3; one-way driveway 2->4 dead-ends (trap)
    ways = {
        1: ((1, 2, 3), ((0.0, 0.0), (0.001, 0.0), (0.002, 0.0)),
            {"highway": "residential"}),
        2: ((2, 4), ((0.001, 0.0), (0.001, 0.001)),
            {"highway": "service", "oneway": "yes"}),
    }
    g = R.build_graph(ways, {})
    dropped = R.split_service_traps(g)
    assert [s.way_id for s in dropped] == [2]
    assert {s.way_id for s in g.segments} == {1}


def test_traffic_factors():
    import traffic_model as T
    assert T.group_of("motorway_link", 153.2, -27.6) == "mwy"
    assert T.group_of("residential", 153.0234, -27.4684) == "cbd"
    assert T.group_of("secondary", 152.9, -27.6) == "secondary"
    # a=1, b=1, congestion 1.0 -> time doubles -> factor 0.5
    assert T.class_factors(1.0, 1.0, [0.0, 1.0]) == [1.0, 0.5]
    # observed twice our free flow -> 0.5; zero -> no data -> 1.0
    assert T.tmr_factors(1.0, [120.0, 0.0], 1.0) == [0.5, 1.0]
    assert T.slot_of(8 * 60 + 14) == 32 and T.slot_of(24 * 60) == 0
    shape = T.congestion_shape([([10.0] * 96, 10.0), ([20.0] * 96, 10.0)])
    assert shape[0] == 0.5


def test_bus_access_rules():
    assert R.bus_access({"highway": "busway"})
    assert R.bus_access({"highway": "service", "access": "no", "bus": "yes"})
    assert R.bus_access({"highway": "residential"})
    assert not R.bus_access({"highway": "residential", "bus": "no"})
    assert not R.bus_access({"highway": "platform", "bus": "yes"})
    assert not R.bus_access({"highway": "busway", "bus": "no"})


def test_bus_oneway_and_limits():
    assert R.bus_oneway_dir({"oneway": "yes", "oneway:bus": "no"}, 1) == 0
    assert R.bus_oneway_dir({"oneway": "yes",
                             "busway:right": "opposite_lane"}, 1) == 0
    assert R.bus_oneway_dir({"oneway": "yes"}, 1) == 1
    assert R.parse_metres("3.5 m") == 3.5
    assert R.parse_metres("12'6\"") == 3.81
    assert R.parse_metres("default") is None
    assert R.parse_tonnes("5000 kg") == 5.0
    assert R.dims({"maxheight": "4.0", "maxheight:physical": "3.9"}) == (
        3.9, 0.0, 0.0)


def test_bus_only_ways_do_not_change_car_network():
    ways = {
        1: ((1, 2, 3), ((0.0, 0.0), (0.001, 0.0), (0.002, 0.0)),
            {"highway": "residential"}),
        2: ((3, 4), ((0.002, 0.0), (0.003, 0.0)), {"highway": "busway"}),
        3: ((4, 5), ((0.003, 0.0), (0.004, 0.0)),
            {"highway": "service", "access": "no", "bus": "yes"}),
        4: ((8, 9), ((0.01, 0.01), (0.011, 0.01)), {"highway": "busway"}),
    }
    car = R.build_graph(ways, {})
    R.split_islands(car)
    g = R.build_graph(ways, {}, with_bus=True)
    iso, traps, bus_drop = R.prune_with_bus(g)
    car_ids = sorted(s.way_id for s in g.segments if s.car)
    assert car_ids == sorted(s.way_id for s in car.segments)
    assert sorted(s.way_id for s in g.segments if not s.car) == [2, 3]
    assert [s.way_id for s in bus_drop] == [4]     # unconnected busway


def test_turn_bus_exempt_flag():
    t = R.TurnRec(1, "no_right_turn", [0, 1], True)
    assert t.bus_exempt is False
