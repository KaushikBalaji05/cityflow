import pytest
from app.routing.multimodal_graph import (
    MultimodalGraph,
    GraphNode,
    GraphEdge,
    EdgeType,
    SearchState,
)
from app.routing.pareto_router import ParetoDijkstraRouter
from app.schemas.journey import RoutingObjective


@pytest.fixture
def hand_calculated_network():
    """
    Creates a controlled miniature transit network for exact mathematical verification.
    
    Topology:
      Node A (Origin)
      Node B (Bus Stop 1)
      Node C (Metro Station 1)
      Node D (Transfer Hub: Bus Stop 2)
      Node E (Transfer Hub: Metro Station 2)
      Node F (Destination)

    Routes / Edges:
      - Path 1: Direct Walk A -> F
          Distance: 2400m, Duration: 2000s (at 1.2 m/s), Fare: ₹0, Transfers: 0

      - Path 2: Direct Slow Bus A -> B -> F
          A -> B (walk 120m, 100s, ₹0)
          B -> F (bus, headway: 600s, base_time: 1200s, fare: ₹15, transfers: 0)
          Arrival at B at t=100s:
            Wait = (600 - (100 % 600)) % 600 = 500s.
            Total Bus Travel = 1200s.
            Total Time = 100 + 500 + 1200 = 1800s. Fare: ₹15. Transfers: 0.

      - Path 3: Fast Multimodal with Transfer: A -> C -> E -> D -> F
          A -> C (walk 120m, 100s, ₹0)
          C -> E (express metro, headway: 300s, base_time: 400s, fare: ₹20)
            Arrival at C at t=100s:
              Wait = (300 - (100 % 300)) % 300 = 200s.
              Travel = 400s.
              Arrive at E at t=700s.
          E -> D (transfer walk, 60m, 50s, ₹0, transfer_penalty: 120s)
            Arrive at D at t = 700 + 120 + 50 = 870s.
          D -> F (connecting feeder bus, headway: 240s, base_time: 300s, fare: ₹10)
            Arrival at D at t=870s:
              Wait = (240 - (870 % 240)) % 240 = (240 - 150) = 90s.
              Travel = 300s.
              Arrive at F at t = 870 + 90 + 300 = 1260s.
          Total Time = 1260s. Fare = ₹30. Transfers = 1. Walk = 300m.
    """
    g = MultimodalGraph()

    # Nodes
    g.add_node(GraphNode(node_id="A", name="Origin A", lat=12.900, lon=77.500, mode="location"))
    g.add_node(GraphNode(node_id="B", name="Bus Stop B", lat=12.901, lon=77.501, mode="bus"))
    g.add_node(GraphNode(node_id="C", name="Metro Station C", lat=12.901, lon=77.501, mode="metro"))
    g.add_node(GraphNode(node_id="D", name="Bus Hub D", lat=12.950, lon=77.550, mode="bus", is_transfer_hub=True))
    g.add_node(GraphNode(node_id="E", name="Metro Hub E", lat=12.950, lon=77.550, mode="metro", is_transfer_hub=True))
    g.add_node(GraphNode(node_id="F", name="Destination F", lat=12.960, lon=77.560, mode="location"))

    # Path 1: Direct Walk A -> F
    g.add_edge(GraphEdge(
        edge_id="walk_A_F", from_node="A", to_node="F", edge_type=EdgeType.WALK,
        mode="walk", distance_meters=2400.0, base_duration_sec=2000, base_fare_inr=0.0
    ))

    # Path 2: Direct Slow Bus A -> B -> F
    g.add_edge(GraphEdge(
        edge_id="walk_A_B", from_node="A", to_node="B", edge_type=EdgeType.WALK,
        mode="walk", distance_meters=120.0, base_duration_sec=100, base_fare_inr=0.0
    ))
    g.add_edge(GraphEdge(
        edge_id="bus_B_F", from_node="B", to_node="F", edge_type=EdgeType.TRANSIT,
        mode="bus", distance_meters=4000.0, base_duration_sec=1200, base_fare_inr=15.0,
        route_id="bus_route_slow", route_name="Slow Direct Bus", headway_sec=600
    ))

    # Path 3: Fast Metro + Feeder Bus via Transfer Hub (E -> D)
    g.add_edge(GraphEdge(
        edge_id="walk_A_C", from_node="A", to_node="C", edge_type=EdgeType.WALK,
        mode="walk", distance_meters=120.0, base_duration_sec=100, base_fare_inr=0.0
    ))
    g.add_edge(GraphEdge(
        edge_id="metro_C_E", from_node="C", to_node="E", edge_type=EdgeType.TRANSIT,
        mode="metro", distance_meters=3500.0, base_duration_sec=400, base_fare_inr=20.0,
        route_id="metro_line_fast", route_name="Express Metro", headway_sec=300
    ))
    g.add_edge(GraphEdge(
        edge_id="trans_E_D", from_node="E", to_node="D", edge_type=EdgeType.TRANSFER,
        mode="walk", distance_meters=60.0, base_duration_sec=50, base_fare_inr=0.0,
        route_name="Transfer Walk"
    ))
    g.add_edge(GraphEdge(
        edge_id="bus_D_F", from_node="D", to_node="F", edge_type=EdgeType.TRANSIT,
        mode="bus", distance_meters=1200.0, base_duration_sec=300, base_fare_inr=10.0,
        route_id="bus_route_feeder", route_name="Feeder Bus", headway_sec=240
    ))

    return g


def test_hand_calculated_pareto_frontier(hand_calculated_network):
    router = ParetoDijkstraRouter(hand_calculated_network, transfer_penalty_sec=120, walking_speed_mps=1.2)
    frontier = router.search(origin_id="A", destination_id="F", departure_time_sec=0)

    assert len(frontier) >= 2, "Frontier should contain non-dominated trade-offs"

    # Verify Path 3 (Fastest transfer path): Total time = 1260s, Fare = ₹30, Transfers = 1
    fastest = router.rank_frontier(frontier, RoutingObjective.FASTEST)[0]
    assert fastest.time_sec == 1260
    assert fastest.fare_inr == 30.0
    assert fastest.transfers == 1
    assert fastest.walk_dist_m == 180.0  # walk A->C (120m) + transfer walk E->D (60m) = 180m

    # Verify Path 1 or Path 2 for Lowest Cost
    lowest_cost = router.rank_frontier(frontier, RoutingObjective.LOWEST_COST)[0]
    assert lowest_cost.fare_inr == 0.0 or lowest_cost.fare_inr <= 15.0


def test_hand_calculated_dynamic_congestion_rerouting(hand_calculated_network):
    """
    Test that when severe dynamic traffic delay (+1500s) is injected onto Path 3's feeder bus D->F,
    the fastest recommendation shifts away from Path 3 to the direct bus Path 2 (1800s).
    """
    router = ParetoDijkstraRouter(hand_calculated_network, transfer_penalty_sec=120, walking_speed_mps=1.2)

    # Inject +1500s traffic jam delay on feeder bus segment D->F
    hand_calculated_network.set_dynamic_delay("D", "F", "bus_route_feeder", 1500)

    frontier = router.search(origin_id="A", destination_id="F", departure_time_sec=0)
    fastest = router.rank_frontier(frontier, RoutingObjective.FASTEST)[0]

    # Path 3 now takes 1260 + 1500 = 2760s.
    # Path 2 (Direct bus) takes 1800s, so it must now be strictly faster!
    assert fastest.time_sec == 1800
    assert fastest.transfers == 0
    assert fastest.fare_inr == 15.0

    # Clear delay and verify recovery
    hand_calculated_network.clear_dynamic_delays()
    frontier_recovered = router.search(origin_id="A", destination_id="F", departure_time_sec=0)
    fastest_recovered = router.rank_frontier(frontier_recovered, RoutingObjective.FASTEST)[0]
    assert fastest_recovered.time_sec == 1260


def test_edge_case_origin_equals_destination(hand_calculated_network):
    router = ParetoDijkstraRouter(hand_calculated_network)
    frontier = router.search(origin_id="A", destination_id="A", departure_time_sec=500)
    assert len(frontier) == 1
    assert frontier[0].time_sec == 500
    assert frontier[0].fare_inr == 0.0
    assert frontier[0].transfers == 0


def test_unreachable_destination(hand_calculated_network):
    # Add an isolated node with no incoming edges
    hand_calculated_network.add_node(GraphNode(node_id="ISOLATED", name="Island", lat=13.0, lon=78.0, mode="location"))
    router = ParetoDijkstraRouter(hand_calculated_network)
    frontier = router.search(origin_id="A", destination_id="ISOLATED")
    assert len(frontier) == 0, "Unreachable destination must yield empty frontier without error"


def test_network_cycle_resilience():
    """
    Verify that graph cycles (e.g. Route X -> Y -> X loop) do not cause infinite loops.
    """
    g = MultimodalGraph()
    g.add_node(GraphNode(node_id="N1", name="Node 1", lat=12.0, lon=77.0, mode="bus"))
    g.add_node(GraphNode(node_id="N2", name="Node 2", lat=12.0, lon=77.1, mode="bus"))
    g.add_node(GraphNode(node_id="N3", name="Node 3", lat=12.0, lon=77.2, mode="bus"))

    # Cycle: N1 <-> N2
    g.add_edge(GraphEdge("e12", "N1", "N2", EdgeType.TRANSIT, "bus", 1000, 300, 5.0, route_id="loop_r"))
    g.add_edge(GraphEdge("e21", "N2", "N1", EdgeType.TRANSIT, "bus", 1000, 300, 5.0, route_id="loop_r"))
    # Exit: N2 -> N3
    g.add_edge(GraphEdge("e23", "N2", "N3", EdgeType.TRANSIT, "bus", 1000, 300, 5.0, route_id="exit_r"))

    router = ParetoDijkstraRouter(g, transfer_penalty_sec=120)
    frontier = router.search("N1", "N3", departure_time_sec=0)
    assert len(frontier) == 1
    assert frontier[0].node_id == "N3"
    # N1 -> N2 (300s, loop_r) -> transfer to exit_r (120s penalty) -> N3 (300s) = 720s
    assert frontier[0].time_sec == 720
    assert frontier[0].transfers == 1


def test_route_continuation_dominance_r1_r2_regression():
    """
    Regression test for route-oblivious dominance bug:
    - R2 arrives at A at t=99 (1 hop).
    - R1 arrives at A at t=100 (2 hops: O->X->A).
    - A->D continues R1 with headway=600s.
      * Continuing R1 from A: t=200s, transfers=0, fare=20.
      * Switching R2->R1 at A: t=100+120+wait -> t=700s, transfers=1, fare=20.
    The router must preserve the R1 label at A and return the optimal R1 continuation.
    """
    g = MultimodalGraph()
    for nid in ("O", "X", "A", "D"):
        g.add_node(GraphNode(node_id=nid, name=nid, lat=12.97, lon=77.59, mode="bus"))

    g.add_edge(GraphEdge("r2_OA", "O", "A", EdgeType.TRANSIT, "bus", 1000, 99, 10.0, route_id="R2", headway_sec=0))
    g.add_edge(GraphEdge("r1_OX", "O", "X", EdgeType.TRANSIT, "bus", 500, 50, 5.0, route_id="R1", headway_sec=0))
    g.add_edge(GraphEdge("r1_XA", "X", "A", EdgeType.TRANSIT, "bus", 500, 50, 5.0, route_id="R1", headway_sec=0))
    g.add_edge(GraphEdge("r1_AD", "A", "D", EdgeType.TRANSIT, "bus", 1000, 100, 10.0, route_id="R1", headway_sec=600))

    router = ParetoDijkstraRouter(g, transfer_penalty_sec=120)
    frontier = router.search("O", "D", departure_time_sec=0, allowed_modes={"bus", "walk"})

    assert len(frontier) == 1
    best = frontier[0]
    assert [edge.route_id for edge, _ in best.path] == ["R1", "R1", "R1"]
    assert best.time_sec == 200
    assert best.transfers == 0
    assert best.fare_inr == 20.0


def test_equivalent_states_same_route_are_pruned():
    """
    Two paths arriving at the same node on the exact same route with identical
    (time, fare, transfers, walk_dist) must be pruned so only one is expanded.
    """
    g = MultimodalGraph()
    for nid in ("O", "M1", "M2", "A", "D"):
        g.add_node(GraphNode(node_id=nid, name=nid, lat=12.97, lon=77.59, mode="bus"))

    # Two identical-cost R1 paths O -> M1 -> A and O -> M2 -> A
    g.add_edge(GraphEdge("e1", "O", "M1", EdgeType.TRANSIT, "bus", 500, 50, 5.0, route_id="R1", headway_sec=0))
    g.add_edge(GraphEdge("e2", "M1", "A", EdgeType.TRANSIT, "bus", 500, 50, 5.0, route_id="R1", headway_sec=0))
    g.add_edge(GraphEdge("e3", "O", "M2", EdgeType.TRANSIT, "bus", 500, 50, 5.0, route_id="R1", headway_sec=0))
    g.add_edge(GraphEdge("e4", "M2", "A", EdgeType.TRANSIT, "bus", 500, 50, 5.0, route_id="R1", headway_sec=0))
    g.add_edge(GraphEdge("e5", "A", "D", EdgeType.TRANSIT, "bus", 500, 50, 5.0, route_id="R1", headway_sec=0))

    router = ParetoDijkstraRouter(g, transfer_penalty_sec=120)
    frontier = router.search("O", "D", departure_time_sec=0, allowed_modes={"bus", "walk"})
    assert len(frontier) == 1
    assert frontier[0].time_sec == 150
    # O (1) + M1 (1) + M2 (1) + A (1, NOT 2) = 4 expansions
    assert router.last_search_stats["expanded"] == 4


def test_stale_priority_queue_entries_are_skipped():
    """
    When a slower label at node A (pushed earlier via a 1-hop path) is evicted by a
    strictly dominating faster label on the same route (arriving via 2 hops), the
    evicted label must be skipped from the PQ and never expanded.
    """
    g = MultimodalGraph()
    for nid in ("O", "X", "A", "D"):
        g.add_node(GraphNode(node_id=nid, name=nid, lat=12.97, lon=77.59, mode="bus"))

    # Use non-admissible order? Wait: A is reached first by the slower 1-hop label at t=100?
    # Use a slightly cheaper/better-timed label pushed after a worse label with same priority tie-break,
    # specifically: slower walk+bus (t=200, fare=20) arrives before faster label (t=100, fare=10)
    # cannot happen with positive time ordering unless fare/transfer/walk dominates later:
    # * Label 1 (at A): t=100, fare=20, transfers=0, walk=0 (pushed first, popped first? No,
    #   add a second path with equal time=100, fare=10 -> dominates Label 1 while Label 1 is STILL in PQ!).
    g.add_edge(GraphEdge("slow_fare", "O", "A", EdgeType.TRANSIT, "bus", 1000, 100, 20.0, route_id="R1", headway_sec=0))
    g.add_edge(GraphEdge("fast_x", "O", "X", EdgeType.TRANSIT, "bus", 500, 40, 5.0, route_id="R1", headway_sec=0))
    g.add_edge(GraphEdge("fast_xa", "X", "A", EdgeType.TRANSIT, "bus", 500, 60, 5.0, route_id="R1", headway_sec=0))
    g.add_edge(GraphEdge("tail", "A", "D", EdgeType.TRANSIT, "bus", 1000, 50, 5.0, route_id="R1", headway_sec=0))

    # Track how many times A's outgoing edge list is requested during search.
    expand_calls = {"A": 0}
    orig_get_edges = g.get_edges

    def counting_get_edges(node_id):
        if node_id == "A":
            expand_calls["A"] += 1
        return orig_get_edges(node_id)

    g.get_edges = counting_get_edges  # type: ignore[method-assign]

    router = ParetoDijkstraRouter(g, transfer_penalty_sec=120)
    frontier = router.search("O", "D", departure_time_sec=0, allowed_modes={"bus", "walk"})

    assert len(frontier) == 1
    assert frontier[0].time_sec == 150
    assert frontier[0].fare_inr == 15.0
    assert expand_calls["A"] == 1
    assert router.last_search_stats["stale_skipped"] >= 1


def test_frontier_truncation_preserves_diversity_and_is_deterministic():
    """
    When non-dominated candidates exceed max_labels, _add_to_frontier must retain
    the extreme optimum for every objective (time, fare, transfers, walk distance)
    and produce identical results regardless of insertion order.
    """
    def make_state(name, t, fare, tr, walk):
        edge = GraphEdge(name, "O", "D", EdgeType.TRANSIT, "bus", 100.0, t, fare, route_id=name)
        return SearchState("D", t, fare, tr, walk, "bus", [(edge, 0)])

    candidates = [
        # Cluster of fast routes that would crowd out other objectives under time-only sorting
        make_state("fast_0", 100, 90.0, 3, 2000.0),
        make_state("fast_1", 101, 88.0, 3, 1950.0),
        make_state("fast_2", 102, 86.0, 3, 1900.0),
        make_state("fast_3", 103, 84.0, 3, 1850.0),
        make_state("fast_4", 104, 82.0, 3, 1800.0),
        # Distinct objective extremes
        make_state("cheap", 600, 5.0, 2, 1200.0),
        make_state("direct", 550, 50.0, 0, 1100.0),
        make_state("low_walk", 580, 60.0, 2, 10.0),
        # Mid-frontier trade-off
        make_state("balanced", 300, 35.0, 1, 600.0),
    ]

    frontier_fwd = list(candidates[:-1])
    ParetoDijkstraRouter._add_to_frontier(candidates[-1], frontier_fwd, max_labels=5)
    assert len(frontier_fwd) == 5

    ids_fwd = {s.path[0][0].edge_id for s in frontier_fwd}
    assert "fast_0" in ids_fwd
    assert "cheap" in ids_fwd
    assert "direct" in ids_fwd
    assert "low_walk" in ids_fwd

    # Reverse input order must select the exact same frontier in identical order
    rev = list(reversed(candidates))
    frontier_rev = list(rev[:-1])
    ParetoDijkstraRouter._add_to_frontier(rev[-1], frontier_rev, max_labels=5)
    assert [s.path[0][0].edge_id for s in frontier_fwd] == [s.path[0][0].edge_id for s in frontier_rev]


def test_frozen_multimodal_graph_prevents_mutation():
    g = MultimodalGraph()
    g.add_node(GraphNode("A", "A", 12.97, 77.59, "bus"))
    g.add_node(GraphNode("B", "B", 12.98, 77.60, "bus"))
    g.add_edge(GraphEdge("e1", "A", "B", EdgeType.TRANSIT, "bus", 1000, 120, 10.0, route_id="R1"))
    g.freeze()

    assert g.is_frozen
    with pytest.raises(RuntimeError):
        g.add_node(GraphNode("C", "C", 12.99, 77.61, "bus"))
    with pytest.raises(RuntimeError):
        g.add_edge(GraphEdge("e2", "A", "B", EdgeType.TRANSIT, "bus", 500, 60, 5.0, route_id="R2"))
    with pytest.raises(RuntimeError):
        g.set_dynamic_delay("A", "B", "R1", 300)
    with pytest.raises(RuntimeError):
        g.clear_dynamic_delays()
    with pytest.raises(TypeError):
        g.nodes["C"] = GraphNode("C", "C", 12.99, 77.61, "bus")  # type: ignore[index]
    assert isinstance(g.get_edges("A"), tuple)


def test_deep_graph_immutability():
    """
    Frozen graphs must prevent mutation not only of containers, but also of node/edge
    attributes, nested metadata dicts/lists, polylines, and intermediate_stops.
    """
    from dataclasses import FrozenInstanceError

    g = MultimodalGraph()
    node = GraphNode("A", "Stop A", 12.97, 77.59, "bus")
    node_b = GraphNode("B", "Stop B", 12.98, 77.60, "bus")
    edge = GraphEdge(
        "e1",
        "A",
        "B",
        EdgeType.TRANSIT,
        "bus",
        1000.0,
        120,
        10.0,
        route_id="R1",
        intermediate_stops=["Mid1", "Mid2"],  # type: ignore[arg-type]
        polyline=[[77.59, 12.97], [77.60, 12.98]],  # type: ignore[arg-type]
        metadata={"nested": {"flag": True}, "tags": ["express"]},
    )
    g.add_node(node)
    g.add_node(node_b)
    g.add_edge(edge)
    g.freeze()

    frozen_node = g.nodes["A"]
    frozen_edge = g.get_edges("A")[0]

    with pytest.raises(FrozenInstanceError):
        frozen_node.lat = 0.0  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        frozen_edge.base_duration_sec = 0  # type: ignore[misc]
    with pytest.raises(TypeError):
        frozen_edge.metadata["x"] = 1  # type: ignore[index]
    with pytest.raises(TypeError):
        frozen_edge.metadata["nested"]["flag"] = False  # type: ignore[index]
    assert isinstance(frozen_edge.metadata["tags"], tuple)
    assert isinstance(frozen_edge.polyline, tuple)
    assert all(isinstance(pt, tuple) for pt in frozen_edge.polyline)
    assert isinstance(frozen_edge.intermediate_stops, tuple)


def test_different_route_contexts_coexist_at_same_node():
    """
    A walk/transfer state (context=None) and a transit state (context=('bus','R1'))
    must coexist at node A without pruning each other, and identical route_id strings
    on different modes ('bus' vs 'metro') must remain distinct contexts.
    """
    g = MultimodalGraph()
    for nid in ("O", "A", "D"):
        g.add_node(GraphNode(nid, nid, 12.97, 77.59, "bus"))

    # Walk arrives at A at t=99 (context=None -> pays 0 transfer penalty to switch to R2)
    g.add_edge(GraphEdge("walk_OA", "O", "A", EdgeType.WALK, "walk", 100.0, 99, 0.0))
    # Bus 'shared' arrives at A at t=100 (context=('bus','shared'))
    g.add_edge(GraphEdge("bus_OA", "O", "A", EdgeType.TRANSIT, "bus", 100.0, 100, 10.0, route_id="shared", headway_sec=0))
    # Outgoing metro 'shared' (same route_id string, DIFFERENT mode -> MUST incur transfer penalty!)
    g.add_edge(GraphEdge("metro_AD", "A", "D", EdgeType.TRANSIT, "metro", 100.0, 50, 15.0, route_id="shared", headway_sec=0))

    router = ParetoDijkstraRouter(g, transfer_penalty_sec=120)
    frontier = router.search("O", "D", departure_time_sec=0, allowed_modes={"bus", "metro", "walk"})
    # Both states coexist at A and remain non-dominated at D (walk_OA has less time/fare/transfers;
    # bus_OA has 0m walking). Critically, bus->metro with same route_id='shared' MUST incur the
    # 120s transfer penalty and 1 transfer.
    outcomes = {tuple(e.edge_id for e, _ in s.path): (s.time_sec, s.fare_inr, s.transfers, s.walk_dist_m) for s in frontier}
    assert outcomes == {
        ("walk_OA", "metro_AD"): (149, 10.0, 0, 100.0),
        ("bus_OA", "metro_AD"): (270, 20.0, 1, 0.0),
    }


def test_missing_route_ids_not_treated_as_same_vehicle():
    """
    Two consecutive TRANSIT edges with route_id=None on the same mode must NOT be
    treated as the same vehicle: transfer penalty, transfer count, and headway wait apply.
    """
    g = MultimodalGraph()
    for nid in ("O", "A", "D"):
        g.add_node(GraphNode(nid, nid, 12.97, 77.59, "bus"))

    g.add_edge(GraphEdge("t1", "O", "A", EdgeType.TRANSIT, "bus", 500.0, 100, 10.0, route_id=None, headway_sec=0))
    g.add_edge(GraphEdge("t2", "A", "D", EdgeType.TRANSIT, "bus", 500.0, 100, 10.0, route_id=None, headway_sec=600))

    router = ParetoDijkstraRouter(g, transfer_penalty_sec=120)
    frontier = router.search("O", "D", departure_time_sec=0, allowed_modes={"bus", "walk"})
    assert len(frontier) == 1
    # t1 (100s) + transfer_penalty (120s) + wait at t=220 mod 600 (380s) + t2 (100s) = 700s, 1 transfer
    assert frontier[0].time_sec == 700
    assert frontier[0].transfers == 1
    assert router._route_context(frontier[0]) is None


def test_destination_frontier_correctness_without_eager_pruning():
    """
    Removing eager destination-frontier checks during edge push must preserve the
    exact non-dominated Pareto frontier at the destination.
    """
    g = MultimodalGraph()
    for nid in ("O", "M", "D"):
        g.add_node(GraphNode(nid, nid, 12.97, 77.59, "bus"))

    # Four competing paths with distinct Pareto trade-offs plus one strictly dominated path
    g.add_edge(GraphEdge("fast_expensive", "O", "D", EdgeType.TRANSIT, "bus", 1000, 100, 50.0, route_id="R1"))
    g.add_edge(GraphEdge("mid", "O", "D", EdgeType.TRANSIT, "bus", 1000, 200, 25.0, route_id="R2"))
    g.add_edge(GraphEdge("cheap_slow", "O", "D", EdgeType.TRANSIT, "bus", 1000, 400, 5.0, route_id="R3"))
    g.add_edge(GraphEdge("walk_free", "O", "D", EdgeType.WALK, "walk", 1000.0, 800, 0.0))
    # Dominated by 'mid' (slower, pricier, extra transfer)
    g.add_edge(GraphEdge("dom_1", "O", "M", EdgeType.TRANSIT, "bus", 500, 120, 15.0, route_id="R4"))
    g.add_edge(GraphEdge("dom_2", "M", "D", EdgeType.TRANSIT, "bus", 500, 120, 15.0, route_id="R5"))

    router = ParetoDijkstraRouter(g, transfer_penalty_sec=120)
    frontier = router.search("O", "D", departure_time_sec=0, allowed_modes={"bus", "walk"})

    outcomes = sorted((s.time_sec, s.fare_inr, s.transfers, s.walk_dist_m) for s in frontier)
    assert outcomes == [
        (100, 50.0, 0, 0.0),
        (200, 25.0, 0, 0.0),
        (400, 5.0, 0, 0.0),
        (800, 0.0, 0, 1000.0),
    ]


def test_heuristic_cache_memoizes_per_node_per_search(monkeypatch):
    """
    _heuristic_time must be computed at most once per unique (node_id, destination_id)
    within a single search invocation and remain strictly local to that search.
    """
    import app.routing.pareto_router as pr_mod

    g = MultimodalGraph()
    for i, nid in enumerate(("O", "A", "B", "D")):
        g.add_node(GraphNode(nid, nid, 12.97 + i * 0.01, 77.59, "bus"))

    # Multiple distinct edges/routes arriving at B (would trigger repeated heuristic calls without caching)
    g.add_edge(GraphEdge("r1_OA", "O", "A", EdgeType.TRANSIT, "bus", 500, 50, 5.0, route_id="R1"))
    g.add_edge(GraphEdge("r1_AB", "A", "B", EdgeType.TRANSIT, "bus", 500, 50, 5.0, route_id="R1"))
    g.add_edge(GraphEdge("r2_OB", "O", "B", EdgeType.TRANSIT, "bus", 1000, 120, 2.0, route_id="R2"))
    g.add_edge(GraphEdge("r3_OB", "O", "B", EdgeType.TRANSIT, "bus", 1000, 110, 3.0, route_id="R3"))
    g.add_edge(GraphEdge("r1_BD", "B", "D", EdgeType.TRANSIT, "bus", 500, 50, 5.0, route_id="R1"))

    calls = {"count": 0}
    real_hav = pr_mod.haversine_distance_meters

    def counting_hav(*args, **kwargs):
        calls["count"] += 1
        return real_hav(*args, **kwargs)

    monkeypatch.setattr(pr_mod, "haversine_distance_meters", counting_hav)

    router = ParetoDijkstraRouter(g, transfer_penalty_sec=120)
    f1 = router.search("O", "D", departure_time_sec=0, allowed_modes={"bus", "walk"})
    first_calls = calls["count"]
    assert first_calls == router.last_search_stats["heuristic_calls"]
    assert first_calls <= len(g.nodes)  # At most 1 calculation per unique node

    # A second search must use a fresh local cache (no shared mutable cache on router)
    f2 = router.search("O", "D", departure_time_sec=0, allowed_modes={"bus", "walk"})
    assert calls["count"] == 2 * first_calls
    assert [(s.time_sec, s.fare_inr, s.transfers) for s in f1] == [
        (s.time_sec, s.fare_inr, s.transfers) for s in f2
    ]


def _reference_add_to_frontier(new_state: SearchState, frontier: list, max_labels: int = 16) -> bool:
    """Textbook pre-optimisation _add_to_frontier reference oracle."""
    if max_labels <= 0:
        frontier.clear()
        return False

    frontier[:] = [s for s in frontier if not new_state.dominates(s)]
    frontier.append(new_state)
    if len(frontier) <= max_labels:
        return True

    ckey = ParetoDijkstraRouter._canonical_key
    candidates = sorted(frontier, key=ckey)
    selected = []
    selected_ids = set()

    def try_select(state):
        sid = id(state)
        if sid not in selected_ids and len(selected) < max_labels:
            selected.append(state)
            selected_ids.add(sid)

    for key_fn in (
        lambda s: (s.time_sec, s.transfers, s.walk_dist_m, s.fare_inr, ckey(s)),
        lambda s: (s.fare_inr, s.time_sec, s.transfers, s.walk_dist_m, ckey(s)),
        lambda s: (s.transfers, s.time_sec, s.walk_dist_m, s.fare_inr, ckey(s)),
        lambda s: (s.walk_dist_m, s.time_sec, s.transfers, s.fare_inr, ckey(s)),
    ):
        try_select(min(candidates, key=key_fn))

    if len(selected) < max_labels:
        mins = (
            min(s.time_sec for s in candidates),
            min(s.fare_inr for s in candidates),
            min(s.transfers for s in candidates),
            min(s.walk_dist_m for s in candidates),
        )
        maxs = (
            max(s.time_sec for s in candidates),
            max(s.fare_inr for s in candidates),
            max(s.transfers for s in candidates),
            max(s.walk_dist_m for s in candidates),
        )
        ranges = tuple(maxs[i] - mins[i] for i in range(4))

        def norm(s):
            vals = (s.time_sec, s.fare_inr, s.transfers, s.walk_dist_m)
            return tuple((vals[i] - mins[i]) / ranges[i] if ranges[i] > 1e-9 else 0.0 for i in range(4))

        norm_vecs = {id(s): norm(s) for s in candidates}
        remaining = [s for s in candidates if id(s) not in selected_ids]

        while remaining and len(selected) < max_labels:
            best_idx = 0
            best_dist = -1.0
            best_key = None
            for idx, cand in enumerate(remaining):
                cv = norm_vecs[id(cand)]
                min_sq_dist = min(
                    sum((cv[d] - norm_vecs[id(sel)][d]) ** 2 for d in range(4))
                    for sel in selected
                )
                ck = ckey(cand)
                if min_sq_dist > best_dist + 1e-12 or (
                    abs(min_sq_dist - best_dist) <= 1e-12 and (best_key is None or ck < best_key)
                ):
                    best_dist = min_sq_dist
                    best_idx = idx
                    best_key = ck
            chosen = remaining.pop(best_idx)
            selected.append(chosen)
            selected_ids.add(id(chosen))

    selected.sort(key=ckey)
    frontier[:] = selected
    return id(new_state) in selected_ids


def test_optimized_add_to_frontier_matches_reference_implementation():
    """
    Verifies exact equivalence (return value, selected states, and deterministic order)
    between the optimised incremental _add_to_frontier and the reference oracle across
    randomized, zero-range, identical-objective, and near-tie frontiers.
    """
    import random

    def mk(label, t, f, tr, w, metro_d=0.0, bus_d=0.0, bus_tier=None):
        edge = GraphEdge(label, "O", "D", EdgeType.TRANSIT, "bus", 100.0, t, f, route_id=label)
        return SearchState("D", t, f, tr, w, "bus", [(edge, 0)], metro_dist_m=metro_d, bus_dist_m=bus_d, bus_fare_tier=bus_tier)

    # 1. Edge cases: zero-range identical objectives (distinct paths) + max_labels variants
    tied_group = [mk(f"tie_{i}", 300, 25.0, 1, 150.0, bus_d=float(i * 10), bus_tier="bmtc_ordinary") for i in range(10)]
    for cap in (0, 1, 3, 5, 10, 16):
        f_opt, f_ref = list(tied_group[:-1]), list(tied_group[:-1])
        r_opt = ParetoDijkstraRouter._add_to_frontier(tied_group[-1], f_opt, max_labels=cap)
        r_ref = _reference_add_to_frontier(tied_group[-1], f_ref, max_labels=cap)
        assert r_opt == r_ref
        assert [s.path[0][0].edge_id for s in f_opt] == [s.path[0][0].edge_id for s in f_ref]

    # 2. 200 randomized frontiers covering partial/full zero ranges and trade-offs
    rng = random.Random(20270101)
    for trial in range(200):
        n = rng.randint(1, 35)
        cap = rng.choice((0, 1, 3, 5, 8, 16, 32))
        same_t = rng.random() < 0.2
        same_f = rng.random() < 0.2
        same_tr = rng.random() < 0.3
        same_w = rng.random() < 0.2
        items = [
            mk(
                f"t{trial}_s{i}",
                200 if same_t else rng.randint(100, 1500),
                20.0 if same_f else float(rng.randint(5, 150)),
                1 if same_tr else rng.randint(0, 3),
                100.0 if same_w else round(rng.uniform(0.0, 2000.0), 3),
                bus_d=float(i * 50),
                bus_tier="bmtc_ordinary",
            )
            for i in range(n)
        ]
        f_opt, f_ref = list(items[:-1]), list(items[:-1])
        r_opt = ParetoDijkstraRouter._add_to_frontier(items[-1], f_opt, max_labels=cap)
        r_ref = _reference_add_to_frontier(items[-1], f_ref, max_labels=cap)
        assert r_opt == r_ref, f"Return mismatch on trial {trial} (n={n}, cap={cap})"
        assert [s.path[0][0].edge_id for s in f_opt] == [s.path[0][0].edge_id for s in f_ref], (
            f"Frontier mismatch on trial {trial} (n={n}, cap={cap})"
        )

        # Reverse insertion order must also match the reference oracle identically
        rev = list(reversed(items))
        f_rev = list(rev[:-1])
        f_ref_rev = list(rev[:-1])
        r_rev = ParetoDijkstraRouter._add_to_frontier(rev[-1], f_rev, max_labels=cap)
        r_ref_rev = _reference_add_to_frontier(rev[-1], f_ref_rev, max_labels=cap)
        assert r_rev == r_ref_rev
        assert [s.path[0][0].edge_id for s in f_rev] == [s.path[0][0].edge_id for s in f_ref_rev]

        # When both insertion orders retain the same non-dominated pool, output is order-invariant
        pool_fwd = {s.path[0][0].edge_id for s in items[:-1] if not items[-1].dominates(s)} | {items[-1].path[0][0].edge_id}
        pool_rev = {s.path[0][0].edge_id for s in rev[:-1] if not rev[-1].dominates(s)} | {rev[-1].path[0][0].edge_id}
        if pool_fwd == pool_rev and len(pool_fwd) > cap:
            assert [s.path[0][0].edge_id for s in f_rev] == [s.path[0][0].edge_id for s in f_ref]


def test_lazy_canonical_key_exact_ordering_and_path_tiebreak():
    from app.routing.pareto_router import _LazyCanonicalKey

    def mk(edge_id, t, f, tr, w, wait=0):
        edge = GraphEdge(edge_id, "O", "D", EdgeType.TRANSIT, "bus", 100.0, t, f, route_id=edge_id)
        return SearchState("D", t, f, tr, w, "bus", [(edge, wait)])

    s_a = mk("e_alpha", 100, 10.0, 0, 50.0)
    s_b = mk("e_beta", 120, 10.0, 0, 50.0)
    ka, kb = _LazyCanonicalKey(s_a), _LazyCanonicalKey(s_b)
    assert ka < kb
    assert ka._path_key is None and kb._path_key is None  # path never materialized when objectives differ

    s_tie_1 = mk("e_a", 100, 10.0, 0, 50.0, wait=15)
    s_tie_2 = mk("e_a", 100, 10.0, 0, 50.0, wait=30)
    kt1, kt2 = _LazyCanonicalKey(s_tie_1), _LazyCanonicalKey(s_tie_2)
    assert kt1 < kt2
    assert kt1._path_key is not None and kt2._path_key is not None
    assert (kt1 < kt2) == (ParetoDijkstraRouter._canonical_key(s_tie_1) < ParetoDijkstraRouter._canonical_key(s_tie_2))


def test_search_stats_track_truncations_and_max_frontier_size():
    g = MultimodalGraph()
    for nid in ("O", "M", "D"):
        g.add_node(GraphNode(nid, nid, 12.97, 77.59, "bus"))

    # Five non-dominated parallel trade-offs from O -> M with distinct walk distances / times / fares
    for i in range(5):
        g.add_edge(GraphEdge(f"p_{i}", "O", "D", EdgeType.TRANSIT, "bus", 1000.0, 100 + i * 50, 50.0 - i * 8.0, route_id=f"R{i}"))

    router = ParetoDijkstraRouter(g, transfer_penalty_sec=120)
    res_untrunc = router.search("O", "D", departure_time_sec=0, allowed_modes={"bus", "walk"}, max_labels_per_node=16)
    assert len(res_untrunc) == 5
    assert router.last_search_stats["truncations"] == 0
    assert router.last_search_stats["max_frontier_size"] == 5

    # Tight cap forces truncation on intermediate node M
    g2 = MultimodalGraph()
    for nid in ("O", "M", "D"):
        g2.add_node(GraphNode(nid, nid, 12.97, 77.59, "bus"))
    for i in range(5):
        g2.add_edge(GraphEdge(f"m_{i}", "O", "M", EdgeType.TRANSIT, "bus", 500.0, 100 + i * 50, 50.0 - i * 8.0, route_id="SAME"))
    g2.add_edge(GraphEdge("tail", "M", "D", EdgeType.TRANSIT, "bus", 500.0, 100, 5.0, route_id="SAME"))

    router2 = ParetoDijkstraRouter(g2, transfer_penalty_sec=120)
    router2.search("O", "D", departure_time_sec=0, allowed_modes={"bus", "walk"}, max_labels_per_node=2)
    assert router2.last_search_stats["truncations"] >= 1
    assert router2.last_search_stats["max_frontier_size"] == 3


def test_dominates_or_equal_matches_oracle_including_ulp_boundaries():
    import random

    tol = 1e-4
    # Exact IEEE-754 1-ULP boundary that broke naive `<= +tol` shortcut:
    a = SearchState("N", 101, 20.0001, 0, 49.9999, "bus", [], non_metro_fare_inr=20.0001)
    b = SearchState("N", 101, 20.0001, 0, 50.0, "bus", [], non_metro_fare_inr=20.0001)
    assert a.dominates_or_equal(b, tol) == (a.dominates(b, tol) or a.equivalent_to(b, tol))

    rng = random.Random(20270102)
    for _ in range(10000):
        def mk():
            mode = rng.choice(("closed", "metro", "bus_ord", "bus_vaj"))
            t = rng.choice((100, 101, 200))
            tr = rng.choice((0, 1, 2))
            w = rng.choice((0.0, 50.0, 50.0 + tol, 50.0 - tol, 100.0))
            nm = rng.choice((0.0, 20.0, 20.0 + tol, 20.0 - tol, 35.0))
            md = rng.choice((1000.0, 1000.0 + tol, 1000.0 - tol, 2500.0)) if mode == "metro" else 0.0
            bd = rng.choice((500.0, 500.0 + tol, 500.0 - tol, 1500.0)) if mode.startswith("bus") else 0.0
            bt = "bmtc_ordinary" if mode == "bus_ord" else ("bmtc_vajra" if mode == "bus_vaj" else None)
            fare = nm + (10.0 if md > 0 else (15.0 if bd > 0 else 0.0))
            return SearchState("N", t, fare, tr, w, "bus", [], non_metro_fare_inr=nm, metro_dist_m=md, bus_dist_m=bd, bus_fare_tier=bt)

        s1, s2 = mk(), mk()
        assert s1.dominates_or_equal(s2, tol) == (s1.dominates(s2, tol) or s1.equivalent_to(s2, tol))


def test_persistent_parent_pointer_path_reconstruction_and_branch_isolation():
    e1 = GraphEdge("e1", "O", "A", EdgeType.TRANSIT, "bus", 500.0, 100, 10.0, route_id="R1")
    e2a = GraphEdge("e2a", "A", "D1", EdgeType.TRANSIT, "bus", 600.0, 120, 5.0, route_id="R1")
    e2b = GraphEdge("e2b", "A", "D2", EdgeType.TRANSIT, "metro", 700.0, 80, 15.0, route_id="M1")

    root = SearchState("O", 0, 0.0, 0, 0.0, "origin", [])
    s1 = SearchState("A", 100, 10.0, 0, 0.0, "bus", [], _prev_state=root, _last_step=(e1, 30))
    b1 = SearchState("D1", 220, 15.0, 0, 0.0, "bus", [], _prev_state=s1, _last_step=(e2a, 0))
    b2 = SearchState("D2", 300, 25.0, 1, 0.0, "metro", [], _prev_state=s1, _last_step=(e2b, 120))

    assert s1.last_edge() is e1
    assert b1.last_edge() is e2a
    assert b2.last_edge() is e2b
    assert b1.reconstruct_path() == [(e1, 30), (e2a, 0)]
    assert b2.reconstruct_path() == [(e1, 30), (e2b, 120)]

    # Finalized states materialize plain lists without mutating sibling branches
    f1 = b1.finalized()
    assert f1.path == [(e1, 30), (e2a, 0)]
    assert f1._prev_state is None and f1._last_step is None
    assert b2.reconstruct_path() == [(e1, 30), (e2b, 120)]
