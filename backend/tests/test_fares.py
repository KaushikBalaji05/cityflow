import math
import pytest

from app.core.config import settings
from app.routing.engine import MultimodalRoutingEngine
from app.routing.fares import (
    BMRCL_PROPOSED_SLABS_FEB_2026_ON_HOLD,
    BMRCL_SLABS_FEB_2025,
    BMTC_ORDINARY_SLABS_NOV_2026,
    BMTC_VAJRA_SLABS_NOV_2026,
    calculate_bmrcl_fare,
    calculate_bmtc_fare,
)
from app.routing.graph import TransitNetwork
from app.routing.multimodal_graph import (
    EdgeType,
    GraphEdge,
    GraphNode,
    MultimodalGraph,
)
from app.routing.pareto_router import ParetoDijkstraRouter
from app.schemas.journey import Location, PlanRequest, RoutingObjective, TransportMode


@pytest.mark.parametrize(
    "distance_m,expected_inr",
    [
        (0.0, 10.0),
        (500.0, 10.0),
        (2000.0, 10.0),
        (2000.1, 20.0),
        (4000.0, 20.0),
        (4001.0, 30.0),
        (6000.0, 30.0),
        (8000.0, 40.0),
        (10000.0, 50.0),
        (15000.0, 60.0),
        (20000.0, 70.0),
        (25000.0, 80.0),
        (25000.1, 90.0),
        (50000.0, 90.0),
    ],
)
def test_bmrcl_feb_2025_active_fare_slabs_and_boundaries(distance_m, expected_inr):
    assert calculate_bmrcl_fare(distance_m, BMRCL_SLABS_FEB_2025) == expected_inr


def test_bmrcl_proposed_feb_2026_on_hold_table_documented():
    assert calculate_bmrcl_fare(1500.0, BMRCL_PROPOSED_SLABS_FEB_2026_ON_HOLD) == 11.0
    assert calculate_bmrcl_fare(27000.0, BMRCL_PROPOSED_SLABS_FEB_2026_ON_HOLD) == 90.0
    assert calculate_bmrcl_fare(32000.0, BMRCL_PROPOSED_SLABS_FEB_2026_ON_HOLD) == 95.0


@pytest.mark.parametrize("bad_distance", [None, True, False, "2000", -0.1, -100, float("nan"), float("inf"), float("-inf")])
def test_invalid_or_missing_distance_raises(bad_distance):
    with pytest.raises(ValueError):
        calculate_bmrcl_fare(bad_distance)  # type: ignore[arg-type]


def test_same_physical_metro_journey_invariant_to_graph_segmentation():
    """
    A 12 km metro journey represented as 1 edge vs 12 x 1 km edges must produce
    the exact same BMRCL slab fare (₹60.0).
    """
    def run_with_hops(hops: int):
        g = MultimodalGraph()
        for i in range(hops + 1):
            g.add_node(GraphNode(f"S{i}", f"S{i}", 12.97, 77.59 + i * 0.001, "metro"))
        seg_dist = 12000.0 / hops
        for i in range(hops):
            g.add_edge(
                GraphEdge(
                    f"m_{i}", f"S{i}", f"S{i+1}", EdgeType.TRANSIT, "metro",
                    distance_meters=seg_dist, base_duration_sec=int(1200 / hops),
                    base_fare_inr=0.0, route_id="purple", headway_sec=0,
                )
            )
        res = ParetoDijkstraRouter(g, transfer_penalty_sec=120).search("S0", f"S{hops}", 0, {"metro", "walk"})
        assert len(res) == 1
        return res[0].fare_inr, res[0].metro_dist_m

    fare_1, dist_1 = run_with_hops(1)
    fare_12, dist_12 = run_with_hops(12)
    assert fare_1 == fare_12 == 60.0
    assert dist_1 == pytest.approx(dist_12, abs=1e-4)


def test_continuous_metro_interchange_vs_separate_metro_runs_after_bus():
    """
    A. Purple -> Green interchange (continuous paid metro): 1.5 km + 1.5 km = 3.0 km -> ₹20 once.
    B. Purple -> exit/bus -> Green (two separate metro entries): ₹10 + ₹15(bus) + ₹10 = ₹35.
    """
    g = MultimodalGraph()
    for nid, mode in (("O", "metro"), ("M", "metro"), ("B", "bus"), ("G", "metro"), ("D", "metro")):
        g.add_node(GraphNode(nid, nid, 12.97, 77.59, mode))

    # Route A: O -> M (purple, 1.5km) -> D (green, 1.5km)
    g.add_edge(GraphEdge("p_OM", "O", "M", EdgeType.TRANSIT, "metro", 1500.0, 120, 0.0, route_id="purple"))
    g.add_edge(GraphEdge("g_MD", "M", "D", EdgeType.TRANSIT, "metro", 1500.0, 120, 0.0, route_id="green"))

    res_a = ParetoDijkstraRouter(g, transfer_penalty_sec=120).search("O", "D", 0, {"metro", "walk"})
    assert len(res_a) == 1
    assert res_a[0].fare_inr == 20.0  # Single 3.0 km slab, NOT ₹10 + ₹10 (actually 3km = ₹20, test 1.2km+0.6km!)

    # Verify with 0.8 km + 0.8 km = 1.6 km (< 2 km): continuous must be ₹10 (NOT ₹10 + ₹10 = ₹20!)
    g_short = MultimodalGraph()
    for nid, mode in (("O", "metro"), ("M", "metro"), ("D", "metro")):
        g_short.add_node(GraphNode(nid, nid, 12.97, 77.59, mode))
    g_short.add_edge(GraphEdge("p_OM", "O", "M", EdgeType.TRANSIT, "metro", 800.0, 90, 0.0, route_id="purple"))
    g_short.add_edge(GraphEdge("g_MD", "M", "D", EdgeType.TRANSIT, "metro", 800.0, 90, 0.0, route_id="green"))
    res_short = ParetoDijkstraRouter(g_short, transfer_penalty_sec=120).search("O", "D", 0, {"metro", "walk"})
    assert res_short[0].fare_inr == 10.0

    # Route B: O -> M (purple, 0.8km) -> B (bus exit, ₹15) -> G (metro) -> D (green, 0.8km)
    g_sep = MultimodalGraph()
    for nid, mode in (("O", "metro"), ("M", "metro"), ("B", "bus"), ("G", "metro"), ("D", "metro")):
        g_sep.add_node(GraphNode(nid, nid, 12.97, 77.59, mode))
    g_sep.add_edge(GraphEdge("p_OM", "O", "M", EdgeType.TRANSIT, "metro", 800.0, 90, 0.0, route_id="purple"))
    g_sep.add_edge(GraphEdge("t_MB", "M", "B", EdgeType.TRANSFER, "walk", 50.0, 40, 0.0))
    g_sep.add_edge(GraphEdge("b_BG", "B", "G", EdgeType.TRANSIT, "bus", 1000.0, 120, 15.0, route_id="bus1"))
    g_sep.add_edge(GraphEdge("g_GD", "G", "D", EdgeType.TRANSIT, "metro", 800.0, 90, 0.0, route_id="green"))
    res_sep = ParetoDijkstraRouter(g_sep, transfer_penalty_sec=120).search("O", "D", 0, {"metro", "bus", "walk"})
    assert len(res_sep) == 1
    assert res_sep[0].fare_inr == 35.0  # ₹10 (metro 1) + ₹15 (bus) + ₹10 (metro 2)


def test_internal_metro_transfer_keeps_single_paid_journey():
    g = MultimodalGraph()
    for nid in ("O", "P1", "P2", "D"):
        g.add_node(GraphNode(nid, nid, 12.97, 77.59, "metro"))
    g.add_edge(GraphEdge("m1", "O", "P1", EdgeType.TRANSIT, "metro", 800.0, 90, 0.0, route_id="purple"))
    g.add_edge(
        GraphEdge(
            "concourse", "P1", "P2", EdgeType.TRANSFER, "walk", 60.0, 50, 0.0,
            metadata={"internal_metro_transfer": True},
        )
    )
    g.add_edge(GraphEdge("m2", "P2", "D", EdgeType.TRANSIT, "metro", 800.0, 90, 0.0, route_id="green"))
    res = ParetoDijkstraRouter(g, transfer_penalty_sec=120).search("O", "D", 0, {"metro", "walk"})
    assert len(res) == 1
    # Single continuous 1.6 km paid metro trip -> ₹10 (NOT ₹20)
    assert res[0].fare_inr == 10.0


def test_pareto_dominance_distinguishes_active_metro_distance_within_same_slab():
    """
    Two states on the same route at node A both pay ₹10 right now, but:
    - s1 (1900 m, t=99) crosses 2.0 km on the next 200 m edge -> ₹20
    - s2 (500 m, t=100) stays under 2.0 km on the next 200 m edge -> ₹10
    s1 must NOT prune s2 at node A!
    """
    g = MultimodalGraph()
    for nid in ("O", "X", "A", "D"):
        g.add_node(GraphNode(nid, nid, 12.97, 77.59, "metro"))

    g.add_edge(GraphEdge("long_OA", "O", "A", EdgeType.TRANSIT, "metro", 1900.0, 99, 0.0, route_id="M1"))
    g.add_edge(GraphEdge("short_OX", "O", "X", EdgeType.TRANSIT, "metro", 250.0, 50, 0.0, route_id="M1"))
    g.add_edge(GraphEdge("short_XA", "X", "A", EdgeType.TRANSIT, "metro", 250.0, 50, 0.0, route_id="M1"))
    g.add_edge(GraphEdge("tail_AD", "A", "D", EdgeType.TRANSIT, "metro", 200.0, 30, 0.0, route_id="M1"))

    res = ParetoDijkstraRouter(g, transfer_penalty_sec=120).search("O", "D", 0, {"metro", "walk"})
    outcomes = sorted((s.time_sec, s.fare_inr) for s in res)
    assert outcomes == [(129, 20.0), (130, 10.0)]


def test_end_to_end_long_metro_and_multimodal_leg_fare_sums():
    net = TransitNetwork(settings.NETWORK_DATA_PATH)
    eng = MultimodalRoutingEngine(net)

    # Long Purple Line journey (26 hops) must be capped at ₹90 (NOT ₹117!)
    resp_long = eng.plan_journey(PlanRequest(
        origin=Location(lat=12.970939, lon=77.537429, name="Vijayanagar"),
        destination=Location(lat=12.995190, lon=77.757822, name="Whitefield"),
        allowed_modes=[TransportMode.WALK, TransportMode.METRO],
        objective=RoutingObjective.FASTEST,
    ))
    j_long = resp_long.journeys[0]
    assert j_long.estimated_fare_inr <= 90.0
    assert j_long.estimated_fare_inr == pytest.approx(sum(l.estimated_fare_inr for l in j_long.legs), abs=0.05)

    # Multimodal bus + metro journey: leg fares sum exactly to journey fare
    resp_mm = eng.plan_journey(PlanRequest(
        origin=Location(lat=12.9581, lon=77.6572, name="Murugeshpalya"),
        destination=Location(lat=12.995190, lon=77.757822, name="Whitefield"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO],
        objective=RoutingObjective.FASTEST,
    ))
    for j in resp_mm.journeys:
        assert j.estimated_fare_inr == pytest.approx(sum(l.estimated_fare_inr for l in j.legs), abs=0.1)

    # Purple -> Green interchange via Majestic must charge ONE slab fare <= ₹90
    resp_int = eng.plan_journey(PlanRequest(
        origin=Location(lat=12.9155, lon=77.5736, name="Banashankari"),
        destination=Location(lat=12.9755, lon=77.6066, name="MG Road"),
        allowed_modes=[TransportMode.WALK, TransportMode.METRO],
        objective=RoutingObjective.FASTEST,
    ))
    j_int = resp_int.journeys[0]
    assert j_int.total_transfers == 1
    assert j_int.estimated_fare_inr <= 60.0
    assert j_int.estimated_fare_inr == pytest.approx(sum(l.estimated_fare_inr for l in j_int.legs), abs=0.05)


def test_graph_builder_forwards_internal_metro_transfer_end_to_end(tmp_path):
    """
    End-to-end test: TransitNetwork JSON -> build_multimodal_graph_from_network ->
    MultimodalRoutingEngine across two separate metro station nodes linked by a
    TRANSFER edge.
    - internal_metro_transfer=True  -> single continuous BMRCL fare (₹10 for ~1.6 km).
    - internal_metro_transfer=False -> two separate metro entries billed (₹20).
    - internal_metro_transfer=True on metro<->bus -> rejected with ValueError.
    """
    import json
    from app.db.repository import SpatialDatabaseRepository
    from app.routing.graph_builder import build_multimodal_graph_from_network
    from scripts.sync_network_sql import render_sql

    def build_fixture(is_internal: bool, second_pair_mode: str = "metro"):
        # ~700m north-south hops (x1.15 road factor = ~805m each, total ~1.61 km < 2.0 km slab)
        return {
            "metadata": {"city": "Bengaluru"},
            "stops": [
                {"id": "metro_a", "name": "Metro A", "mode": "metro", "line": "Yellow Line", "lat": 12.9100, "lon": 77.6000, "transfer_hub": False},
                {"id": "metro_x1", "name": "Interchange Yellow", "mode": "metro", "line": "Yellow Line", "lat": 12.9163, "lon": 77.6000, "transfer_hub": True},
                {"id": "metro_x2", "name": "Interchange Pink", "mode": second_pair_mode, "line": "Pink Line", "lat": 12.9169, "lon": 77.6004, "transfer_hub": True},
                {"id": "metro_b", "name": "Metro B", "mode": "metro", "line": "Pink Line", "lat": 12.9232, "lon": 77.6004, "transfer_hub": False},
            ],
            "transit_routes": [
                {
                    "id": "metro_yellow_northbound",
                    "short_name": "Yellow",
                    "direction": "northbound",
                    "name": "Yellow Line NB",
                    "mode": "metro",
                    "agency": "BMRCL",
                    "headway_seconds": 300,
                    "fare_tier": "metro_standard",
                    "stops": ["metro_a", "metro_x1"],
                    "segment_travel_times": [90],
                },
                {
                    "id": "metro_pink_northbound",
                    "short_name": "Pink",
                    "direction": "northbound",
                    "name": "Pink Line NB",
                    "mode": "metro",
                    "agency": "BMRCL",
                    "headway_seconds": 300,
                    "fare_tier": "metro_standard",
                    "stops": ["metro_x2", "metro_b"],
                    "segment_travel_times": [90],
                },
            ] if second_pair_mode == "metro" else [
                {
                    "id": "metro_yellow_northbound",
                    "short_name": "Yellow",
                    "direction": "northbound",
                    "name": "Yellow Line NB",
                    "mode": "metro",
                    "agency": "BMRCL",
                    "headway_seconds": 300,
                    "fare_tier": "metro_standard",
                    "stops": ["metro_a", "metro_x1"],
                    "segment_travel_times": [90],
                },
            ],
            "transfer_edges": [
                {
                    "from_stop": "metro_x1",
                    "to_stop": "metro_x2",
                    "distance_meters": 95.0,
                    "walking_duration_sec": 79,
                    "is_same_station": True,
                    "internal_metro_transfer": is_internal,
                    "distance_source": "estimated_from_coordinates",
                },
                {
                    "from_stop": "metro_x2",
                    "to_stop": "metro_x1",
                    "distance_meters": 95.0,
                    "walking_duration_sec": 79,
                    "is_same_station": True,
                    "internal_metro_transfer": is_internal,
                    "distance_source": "estimated_from_coordinates",
                },
            ],
        }

    def fixed_stop_lookup(net):
        def _lookup(lat, lon, max_distance_meters=3000.0, allowed_modes=None, limit=6):
            if abs(lat - 12.9100) < 1e-4:
                return [(net.stops["metro_a"], 0.0)]
            return [(net.stops["metro_b"], 0.0)]
        return _lookup

    # Case 1: internal_metro_transfer = True -> single continuous ₹10 fare
    p_int = tmp_path / "net_internal.json"
    p_int.write_text(json.dumps(build_fixture(True)), encoding="utf-8")
    net_int = TransitNetwork(str(p_int))
    graph_int = build_multimodal_graph_from_network(net_int)
    t_edge = next(e for e in graph_int.get_edges("metro_x1") if e.to_node == "metro_x2")
    assert t_edge.metadata.get("internal_metro_transfer") is True
    eng_int = MultimodalRoutingEngine(net_int, stop_lookup=fixed_stop_lookup(net_int))
    resp_int = eng_int.plan_journey(PlanRequest(
        origin=Location(lat=12.9100, lon=77.6000, name="A"),
        destination=Location(lat=12.9232, lon=77.6004, name="B"),
        allowed_modes=[TransportMode.WALK, TransportMode.METRO],
        objective=RoutingObjective.LOWEST_COST,
    ))
    j_int = next(j for j in resp_int.journeys if TransportMode.METRO in j.modes_used)
    assert {l.route_id for l in j_int.legs if l.route_id} == {"metro_yellow_northbound", "metro_pink_northbound"}
    assert j_int.estimated_fare_inr == 10.0
    assert j_int.estimated_fare_inr == pytest.approx(sum(l.estimated_fare_inr for l in j_int.legs), abs=0.05)

    # Verify SQLite and SQL generator preserve internal_metro_transfer=True
    repo = SpatialDatabaseRepository(db_path=str(tmp_path / "internal.db"))
    repo.seed_from_json(str(p_int))
    with repo.get_connection() as conn:
        flags = [r[0] for r in conn.execute("SELECT internal_metro_transfer FROM transfer_edges;").fetchall()]
        assert flags == [1, 1]
    assert "TRUE, TRUE)" in render_sql(build_fixture(True))

    # Case 2: internal_metro_transfer = False -> two separate ₹10 metro entries = ₹20
    p_ext = tmp_path / "net_external.json"
    p_ext.write_text(json.dumps(build_fixture(False)), encoding="utf-8")
    net_ext = TransitNetwork(str(p_ext))
    eng_ext = MultimodalRoutingEngine(net_ext, stop_lookup=fixed_stop_lookup(net_ext))
    resp_ext = eng_ext.plan_journey(PlanRequest(
        origin=Location(lat=12.9100, lon=77.6000, name="A"),
        destination=Location(lat=12.9232, lon=77.6004, name="B"),
        allowed_modes=[TransportMode.WALK, TransportMode.METRO],
        objective=RoutingObjective.LOWEST_COST,
    ))
    j_ext = next(j for j in resp_ext.journeys if TransportMode.METRO in j.modes_used)
    assert {l.route_id for l in j_ext.legs if l.route_id} == {"metro_yellow_northbound", "metro_pink_northbound"}
    assert j_ext.estimated_fare_inr == 20.0
    assert j_ext.estimated_fare_inr == pytest.approx(sum(l.estimated_fare_inr for l in j_ext.legs), abs=0.05)

    # Case 3: internal_metro_transfer = True on metro<->bus must be rejected everywhere
    bad_data = build_fixture(True, second_pair_mode="bus")
    p_bad = tmp_path / "net_bad.json"
    p_bad.write_text(json.dumps(bad_data), encoding="utf-8")
    with pytest.raises(ValueError, match="metro stops"):
        build_multimodal_graph_from_network(TransitNetwork(str(p_bad)))
    with pytest.raises(ValueError, match="metro stops"):
        SpatialDatabaseRepository(db_path=str(tmp_path / "bad.db")).seed_from_json(str(p_bad))
    with pytest.raises(ValueError, match="metro stops"):
        render_sql(bad_data)


def test_four_line_metro_interchanges_and_three_transfer_journey():
    """
    Validates all four operational Namma Metro lines and paid-area interchanges:
    - Banashankari -> Electronic City (Green -> Yellow via RV Road, 1 transfer)
    - Hulimavu -> Electronic City (Pink -> Yellow via Jayadeva Hospital, 1 transfer)
    - Indiranagar -> Kalena Agrahara (Purple -> Green -> Yellow -> Pink, 3 transfers)
    Every journey must bill ONE continuous BMRCL slab fare <= ₹90 with exact leg-sum parity.
    """
    net = TransitNetwork(settings.NETWORK_DATA_PATH)
    eng = MultimodalRoutingEngine(net)

    def metro_plan(orig_id: str, dest_id: str):
        o, d = net.stops[orig_id], net.stops[dest_id]
        return eng.plan_journey(PlanRequest(
            origin=Location(lat=o["lat"], lon=o["lon"], name=o["name"]),
            destination=Location(lat=d["lat"], lon=d["lon"], name=d["name"]),
            allowed_modes=[TransportMode.WALK, TransportMode.METRO],
            objective=RoutingObjective.FASTEST,
        ))

    # 1. Green -> Yellow via RV Road
    r_gy = metro_plan("metro_banashankari", "metro_electronic_city")
    j_gy = next(
        j for j in r_gy.journeys
        if {"metro_green_northbound", "metro_yellow_southbound"}.issubset({l.route_id for l in j.legs if l.route_id})
    )
    assert j_gy.total_transfers == 1
    assert j_gy.estimated_fare_inr <= 90.0
    assert j_gy.estimated_fare_inr == pytest.approx(sum(l.estimated_fare_inr for l in j_gy.legs), abs=0.05)

    # 2. Pink -> Yellow via Jayadeva Hospital
    r_py = metro_plan("metro_hulimavu", "metro_electronic_city")
    j_py = next(
        j for j in r_py.journeys
        if {"metro_pink_northbound", "metro_yellow_southbound"}.issubset({l.route_id for l in j.legs if l.route_id})
    )
    assert j_py.total_transfers == 1
    assert j_py.estimated_fare_inr <= 90.0
    assert j_py.estimated_fare_inr == pytest.approx(sum(l.estimated_fare_inr for l in j_py.legs), abs=0.05)

    # 3. Purple -> Green -> Yellow -> Pink (3 paid-area transfers enabled by max_transfers=3)
    r_4 = metro_plan("metro_indiranagar", "metro_kalena_agrahara")
    expected_routes = {
        "metro_purple_westbound",
        "metro_green_southbound",
        "metro_yellow_southbound",
        "metro_pink_southbound",
    }
    j_4 = next(
        j for j in r_4.journeys
        if expected_routes.issubset({l.route_id for l in j.legs if l.route_id})
    )
    assert j_4.total_transfers == 3
    assert j_4.estimated_fare_inr <= 90.0
    assert j_4.estimated_fare_inr == pytest.approx(sum(l.estimated_fare_inr for l in j_4.legs), abs=0.05)
    # Single continuous BMRCL fare for ~17.3 km -> ₹70 or ₹80 slab (definitely NOT ₹120+)
    metro_dist = sum(l.distance_meters for l in j_4.legs if l.mode == TransportMode.METRO)
    assert j_4.estimated_fare_inr == calculate_bmrcl_fare(metro_dist)


# ---------------------------------------------------------------------------
# BMTC distance-based fare tests (GSO No. 832 effective 2026-11-05)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "distance_m,expected_inr",
    [
        (0.0, 10.0),
        (500.0, 10.0),
        (2000.0, 10.0),
        (2000.1, 18.0),
        (4000.0, 18.0),
        (4000.1, 25.0),
        (6000.0, 25.0),
        (6000.1, 30.0),
        (8000.0, 30.0),
        (8000.1, 35.0),
        (14000.0, 35.0),
        (14000.1, 38.0),
        (24000.0, 38.0),
        (24000.1, 40.0),
        (34000.0, 40.0),
        (34000.1, 42.0),
        (40000.0, 42.0),
        (40000.1, 45.0),
        (60000.0, 45.0),
    ],
)
def test_bmtc_ordinary_slabs_and_boundaries(distance_m, expected_inr):
    assert calculate_bmtc_fare(distance_m, "bmtc_ordinary") == expected_inr


@pytest.mark.parametrize(
    "distance_m,expected_inr",
    [
        (0.0, 20.0),
        (2000.0, 20.0),
        (2000.1, 25.0),
        (4000.0, 25.0),
        (4000.1, 30.0),
        (6000.0, 30.0),
        (6000.1, 40.0),  # ₹35 is intentionally absent in Namma BMTC 2.0
        (10000.0, 40.0),
        (10000.1, 45.0),
        (14000.0, 45.0),
        (14000.1, 50.0),
        (18000.0, 50.0),
        (18000.1, 55.0),
        (22000.0, 55.0),
        (22000.1, 60.0),
        (28000.0, 60.0),
        (28000.1, 65.0),
        (34000.0, 65.0),
        (34000.1, 70.0),
        (42000.0, 70.0),
        (42000.1, 75.0),
        (50000.0, 75.0),
        (50000.1, 80.0),
        (60000.0, 80.0),
        (60000.1, 90.0),
        (80000.0, 90.0),
    ],
)
def test_bmtc_vajra_slabs_and_boundaries(distance_m, expected_inr):
    assert calculate_bmtc_fare(distance_m, "bmtc_vajra") == expected_inr


def test_bmtc_slabs_monotonic_and_validate_inputs():
    for slabs, tier in (
        (BMTC_ORDINARY_SLABS_NOV_2026, "bmtc_ordinary"),
        (BMTC_VAJRA_SLABS_NOV_2026, "bmtc_vajra"),
    ):
        prev_u, prev_f = -1.0, 0.0
        for upper, fare in slabs:
            assert upper > prev_u
            assert fare >= prev_f
            prev_u, prev_f = upper, fare
        for bad in (None, True, False, "1000", -1.0, float("nan"), float("inf")):
            with pytest.raises(ValueError):
                calculate_bmtc_fare(bad, tier)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unsupported BMTC fare tier"):
        calculate_bmtc_fare(1000.0, "unknown_tier")


@pytest.mark.parametrize("tier,expected_fare", [("bmtc_ordinary", 35.0), ("bmtc_vajra", 45.0)])
def test_bmtc_same_physical_journey_invariant_to_graph_segmentation(tier, expected_fare):
    """
    A 12 km BMTC boarding represented as 1 edge vs 12 x 1 km edges must produce
    the exact same slab fare (₹35 ordinary, ₹45 vajra) — NOT ₹2.50/₹7.00 per hop.
    """
    def run_with_hops(hops: int):
        g = MultimodalGraph()
        for i in range(hops + 1):
            g.add_node(GraphNode(f"B{i}", f"B{i}", 12.97, 77.59 + i * 0.001, "bus"))
        seg_dist = 12000.0 / hops
        for i in range(hops):
            g.add_edge(
                GraphEdge(
                    f"b_{i}", f"B{i}", f"B{i+1}", EdgeType.TRANSIT, "bus",
                    distance_meters=seg_dist, base_duration_sec=int(1800 / hops),
                    base_fare_inr=0.0, route_id="bmtc_test", headway_sec=0,
                    metadata={"fare_tier": tier},
                )
            )
        res = ParetoDijkstraRouter(g, transfer_penalty_sec=120).search("B0", f"B{hops}", 0, {"bus", "walk"})
        assert len(res) == 1
        return res[0].fare_inr, res[0].bus_dist_m

    fare_1, dist_1 = run_with_hops(1)
    fare_12, dist_12 = run_with_hops(12)
    assert fare_1 == fare_12 == expected_fare
    assert dist_1 == pytest.approx(dist_12, abs=1e-4)


def test_bmtc_bus_to_bus_transfer_bills_separate_tickets():
    """
    Official BMTC rule: single tickets are point-to-point per boarding with NO free
    bus-to-bus transfer. Two 1.5 km ordinary boardings = ₹10 + ₹10 = ₹20 (NOT ₹18 for 3 km).
    """
    g = MultimodalGraph()
    for nid in ("O", "M", "D"):
        g.add_node(GraphNode(nid, nid, 12.97, 77.59, "bus"))
    g.add_edge(GraphEdge(
        "r1_OM", "O", "M", EdgeType.TRANSIT, "bus", 1500.0, 200, 0.0,
        route_id="bus_r1", metadata={"fare_tier": "bmtc_ordinary"},
    ))
    g.add_edge(GraphEdge(
        "r2_MD", "M", "D", EdgeType.TRANSIT, "bus", 1500.0, 200, 0.0,
        route_id="bus_r2", metadata={"fare_tier": "bmtc_ordinary"},
    ))
    res = ParetoDijkstraRouter(g, transfer_penalty_sec=120).search("O", "D", 0, {"bus", "walk"})
    assert len(res) == 1
    assert res[0].fare_inr == 20.0
    assert res[0].transfers == 1


def test_bmtc_pareto_dominance_distinguishes_active_bus_distance_within_same_slab():
    """
    Two states on the same BMTC ordinary route at node A both pay ₹10 right now, but:
    - s1 (1900 m, t=99) crosses 2.0 km on the next 200 m edge -> ₹18
    - s2 (500 m, t=100) stays under 2.0 km on the next 200 m edge -> ₹10
    s1 must NOT prune s2 at node A!
    """
    g = MultimodalGraph()
    for nid in ("O", "X", "A", "D"):
        g.add_node(GraphNode(nid, nid, 12.97, 77.59, "bus"))

    g.add_edge(GraphEdge("long_OA", "O", "A", EdgeType.TRANSIT, "bus", 1900.0, 99, 0.0, route_id="B1", metadata={"fare_tier": "bmtc_ordinary"}))
    g.add_edge(GraphEdge("short_OX", "O", "X", EdgeType.TRANSIT, "bus", 250.0, 50, 0.0, route_id="B1", metadata={"fare_tier": "bmtc_ordinary"}))
    g.add_edge(GraphEdge("short_XA", "X", "A", EdgeType.TRANSIT, "bus", 250.0, 50, 0.0, route_id="B1", metadata={"fare_tier": "bmtc_ordinary"}))
    g.add_edge(GraphEdge("tail_AD", "A", "D", EdgeType.TRANSIT, "bus", 200.0, 30, 0.0, route_id="B1", metadata={"fare_tier": "bmtc_ordinary"}))

    res = ParetoDijkstraRouter(g, transfer_penalty_sec=120).search("O", "D", 0, {"bus", "walk"})
    outcomes = sorted((s.time_sec, s.fare_inr) for s in res)
    assert outcomes == [(129, 18.0), (130, 10.0)]


def test_end_to_end_bmtc_and_mixed_leg_fare_sums():
    net = TransitNetwork(settings.NETWORK_DATA_PATH)
    eng = MultimodalRoutingEngine(net)

    # Full 500-D ordinary corridor: capped at ₹45, NOT 12 * ₹2.50 = ₹30 or rising linearly with GTFS stops
    r_500d = eng.plan_journey(PlanRequest(
        origin=Location(lat=net.stops["bus_hebbal_flyover"]["lat"], lon=net.stops["bus_hebbal_flyover"]["lon"], name="Hebbal"),
        destination=Location(lat=net.stops["bus_central_silk_board"]["lat"], lon=net.stops["bus_central_silk_board"]["lon"], name="Silk Board"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS],
        objective=RoutingObjective.FASTEST,
    ))
    j_500d = next(j for j in r_500d.journeys if any(l.route_id == "bmtc_500d_southbound" for l in j.legs))
    bus_leg = next(l for l in j_500d.legs if l.route_id == "bmtc_500d_southbound")
    assert 35.0 <= j_500d.estimated_fare_inr <= 45.0
    assert bus_leg.estimated_fare_inr == calculate_bmtc_fare(bus_leg.distance_meters, "bmtc_ordinary")
    assert j_500d.estimated_fare_inr == pytest.approx(sum(l.estimated_fare_inr for l in j_500d.legs), abs=0.05)

    # Full 335-E Vajra AC corridor: slab fare between ₹50 and ₹90, NOT 15 * ₹7.00 = ₹105
    r_335e = eng.plan_journey(PlanRequest(
        origin=Location(lat=net.stops["bus_majestic_kbs"]["lat"], lon=net.stops["bus_majestic_kbs"]["lon"], name="Majestic"),
        destination=Location(lat=net.stops["bus_whitefield_ttmc"]["lat"], lon=net.stops["bus_whitefield_ttmc"]["lon"], name="Kadugodi"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS],
        objective=RoutingObjective.FASTEST,
    ))
    j_335e = next(j for j in r_335e.journeys if any(l.route_id == "bmtc_335e_eastbound" for l in j.legs))
    vajra_leg = next(l for l in j_335e.legs if l.route_id == "bmtc_335e_eastbound")
    assert 50.0 <= j_335e.estimated_fare_inr <= 90.0
    assert vajra_leg.estimated_fare_inr == calculate_bmtc_fare(vajra_leg.distance_meters, "bmtc_vajra")
    assert j_335e.estimated_fare_inr == pytest.approx(sum(l.estimated_fare_inr for l in j_335e.legs), abs=0.05)

    # Mixed BMTC + Metro journey: leg fares sum exactly to journey fare
    r_mm = eng.plan_journey(PlanRequest(
        origin=Location(lat=12.9585, lon=77.6575, name="Murugeshpalya"),
        destination=Location(lat=12.995190, lon=77.757822, name="Whitefield"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO],
        objective=RoutingObjective.FASTEST,
    ))
    for j in r_mm.journeys:
        assert j.estimated_fare_inr == pytest.approx(sum(l.estimated_fare_inr for l in j.legs), abs=0.05)


def test_journey_leg_grouping_respects_fare_tier_and_transitions():
    """
    Regression tests for _convert_state_to_journey() leg grouping:
    1. Same route_id with DIFFERENT fare tiers (bmtc_ordinary -> bmtc_vajra) must NOT
       merge into one leg; individual leg fares must be ₹10 + ₹20 = ₹30 == total.
    2. Same route_id with SAME fare tier must merge into one continuous leg (3 km = ₹18).
    3. Different route_ids must remain separate legs (₹10 + ₹10 = ₹20).
    4. Bus-to-metro and metro-to-bus transitions retain exact per-leg and total fares.
    5. Metro same-line segments group into one leg and keep continuous paid-area fares.
    """
    def run_and_convert(edges, orig: str, dest: str, allowed):
        g = MultimodalGraph()
        nodes = {}
        for e in edges:
            nodes[e.from_node] = "metro" if e.from_node.startswith("M") else "bus"
            nodes[e.to_node] = "metro" if e.to_node.startswith("M") else "bus"
        for nid, mode in nodes.items():
            g.add_node(GraphNode(nid, nid, 12.97, 77.59, mode))
        for e in edges:
            g.add_edge(e)
        states = ParetoDijkstraRouter(g, transfer_penalty_sec=120).search(
            orig, dest, 0, allowed, max_transfers=5
        )
        assert len(states) == 1

        class _StubNet:
            def __init__(self):
                self.stops = {
                    nid: {"id": nid, "name": nid, "lat": 12.97, "lon": 77.59}
                    for nid in nodes
                }
                self.dynamic_delays = {}

            def get_stop(self, nid):
                return self.stops.get(nid)

        eng = object.__new__(MultimodalRoutingEngine)
        eng.network = _StubNet()
        eng.walk_speed = 1.2
        journey = eng._convert_state_to_journey(
            states[0],
            Location(lat=12.97, lon=77.59, name=orig),
            Location(lat=12.97, lon=77.59, name=dest),
            has_live_delays=False,
        )
        assert journey is not None
        assert journey.estimated_fare_inr == pytest.approx(
            sum(l.estimated_fare_inr for l in journey.legs), abs=0.05
        )
        return journey

    # 1. Adversarial: same route_id 'r1', different fare tiers (ordinary -> vajra)
    j_diff_tier = run_and_convert(
        [
            GraphEdge("e1", "B1", "B2", EdgeType.TRANSIT, "bus", 1500.0, 200, 0.0, route_id="r1", metadata={"fare_tier": "bmtc_ordinary"}),
            GraphEdge("e2", "B2", "B3", EdgeType.TRANSIT, "bus", 1500.0, 200, 0.0, route_id="r1", metadata={"fare_tier": "bmtc_vajra"}),
        ],
        "B1", "B3", {"bus", "walk"},
    )
    assert len(j_diff_tier.legs) == 2
    assert [l.estimated_fare_inr for l in j_diff_tier.legs] == [10.0, 20.0]
    assert j_diff_tier.estimated_fare_inr == 30.0

    # 2. Normal: same route_id 'r1', same fare tier -> grouped into 1 leg (3.0 km = ₹18)
    j_same_tier = run_and_convert(
        [
            GraphEdge("e1", "B1", "B2", EdgeType.TRANSIT, "bus", 1500.0, 200, 0.0, route_id="r1", metadata={"fare_tier": "bmtc_ordinary"}),
            GraphEdge("e2", "B2", "B3", EdgeType.TRANSIT, "bus", 1500.0, 200, 0.0, route_id="r1", metadata={"fare_tier": "bmtc_ordinary"}),
        ],
        "B1", "B3", {"bus", "walk"},
    )
    assert len(j_same_tier.legs) == 1
    assert j_same_tier.legs[0].estimated_fare_inr == 18.0
    assert j_same_tier.estimated_fare_inr == 18.0

    # 3. Different route_ids stay separate (₹10 + ₹10 = ₹20)
    j_diff_route = run_and_convert(
        [
            GraphEdge("e1", "B1", "B2", EdgeType.TRANSIT, "bus", 1500.0, 200, 0.0, route_id="r1", metadata={"fare_tier": "bmtc_ordinary"}),
            GraphEdge("e2", "B2", "B3", EdgeType.TRANSIT, "bus", 1500.0, 200, 0.0, route_id="r2", metadata={"fare_tier": "bmtc_ordinary"}),
        ],
        "B1", "B3", {"bus", "walk"},
    )
    assert len(j_diff_route.legs) == 2
    assert [l.estimated_fare_inr for l in j_diff_route.legs] == [10.0, 10.0]
    assert j_diff_route.estimated_fare_inr == 20.0

    # 4. Bus -> Metro -> Bus transitions with exact leg sums
    j_mm = run_and_convert(
        [
            GraphEdge("b1", "B1", "B2", EdgeType.TRANSIT, "bus", 1500.0, 200, 0.0, route_id="r1", metadata={"fare_tier": "bmtc_ordinary"}),
            GraphEdge("t1", "B2", "M1", EdgeType.TRANSFER, "walk", 50.0, 40, 0.0),
            GraphEdge("m1", "M1", "M2", EdgeType.TRANSIT, "metro", 1000.0, 100, 0.0, route_id="purple"),
            GraphEdge("m2", "M2", "M3", EdgeType.TRANSIT, "metro", 800.0, 90, 0.0, route_id="purple"),
            GraphEdge("t2", "M3", "B3", EdgeType.TRANSFER, "walk", 50.0, 40, 0.0),
            GraphEdge("b2", "B3", "B4", EdgeType.TRANSIT, "bus", 2500.0, 280, 0.0, route_id="v1", metadata={"fare_tier": "bmtc_vajra"}),
        ],
        "B1", "B4", {"bus", "metro", "walk"},
    )
    assert [(l.mode, l.estimated_fare_inr) for l in j_mm.legs] == [
        (TransportMode.BUS, 10.0),
        (TransportMode.WALK, 0.0),
        (TransportMode.METRO, 10.0),  # m1 + m2 grouped as one 1.8 km leg
        (TransportMode.WALK, 0.0),
        (TransportMode.BUS, 25.0),    # 2.5 km Vajra slab
    ]
    assert j_mm.estimated_fare_inr == 45.0

    # 5. Metro continuous paid-area interchange unchanged (0.9 km + 0.9 km = 1.8 km -> ₹10 total)
    j_metro_int = run_and_convert(
        [
            GraphEdge("m1", "M1", "M2", EdgeType.TRANSIT, "metro", 900.0, 100, 0.0, route_id="purple"),
            GraphEdge("ti", "M2", "M3", EdgeType.TRANSFER, "walk", 60.0, 50, 0.0, metadata={"internal_metro_transfer": True}),
            GraphEdge("m2", "M3", "M4", EdgeType.TRANSIT, "metro", 900.0, 100, 0.0, route_id="green"),
        ],
        "M1", "M4", {"metro", "walk"},
    )
    assert [(l.mode, l.estimated_fare_inr) for l in j_metro_int.legs] == [
        (TransportMode.METRO, 10.0),
        (TransportMode.WALK, 0.0),
        (TransportMode.METRO, 0.0),
    ]
    assert j_metro_int.estimated_fare_inr == 10.0
