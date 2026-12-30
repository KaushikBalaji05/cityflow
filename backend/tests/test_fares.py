import math
import pytest

from app.core.config import settings
from app.routing.engine import MultimodalRoutingEngine
from app.routing.fares import (
    BMRCL_PROPOSED_SLABS_FEB_2026_ON_HOLD,
    BMRCL_SLABS_FEB_2025,
    calculate_bmrcl_fare,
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
