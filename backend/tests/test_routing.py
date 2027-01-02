import pytest
from app.api.v1.routes import (
    health_check,
    get_stops,
    search_locations,
    plan_journey_post,
    plan_journey_get,
)
from app.routing.graph import TransitNetwork, haversine_distance_meters
from app.routing.engine import MultimodalRoutingEngine
from app.schemas.journey import (
    Location,
    PlanRequest,
    RoutingObjective,
    TransportMode,
)
from app.core.config import settings


def test_haversine_formula():
    # Distance between Majestic Metro (12.9756, 77.5728) and Indiranagar Metro (12.9784, 77.6408)
    # Approx 7.4 km in straight line
    dist = haversine_distance_meters(12.9756, 77.5728, 12.9784, 77.6408)
    assert 7300 <= dist <= 7600, f"Expected ~7.4 km, got {dist} m"


def test_api_health_endpoint():
    data = health_check()
    assert data["status"] == "healthy"
    assert data["transit_graph"]["total_stops"] >= 30
    assert data["transit_graph"]["total_routes"] >= 8


def test_stops_and_search_endpoints():
    # Test stops list
    metro_stops = get_stops(mode="metro", search=None)
    assert len(metro_stops) >= 15
    assert any("Majestic" in s.name for s in metro_stops)

    # Test search
    search_results = search_locations(q="Whitefield")
    assert len(search_results) >= 1
    assert any("Whitefield" in s.name for s in search_results)


def test_origin_equals_destination():
    req = PlanRequest(
        origin=Location(lat=12.9784, lon=77.6408, name="Indiranagar Metro"),
        destination=Location(lat=12.9784, lon=77.6408, name="Indiranagar Metro"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO],
        objective=RoutingObjective.FASTEST
    )
    res = plan_journey_post(req)
    assert len(res.journeys) == 1
    j = res.journeys[0]
    assert j.total_duration_sec == 0
    assert j.total_walking_distance_meters == 0.0
    assert "already at your destination" in j.summary.lower()


def test_direct_metro_journey_indiranagar_to_whitefield():
    # From Indiranagar Metro (12.978308, 77.638659) to Whitefield Kadugodi Metro (12.995190, 77.757822)
    req = PlanRequest(
        origin=Location(lat=12.978308, lon=77.638659, name="Indiranagar"),
        destination=Location(lat=12.995190, lon=77.757822, name="Whitefield"),
        allowed_modes=[TransportMode.WALK, TransportMode.METRO],
        objective=RoutingObjective.FASTEST
    )
    res = plan_journey_post(req)
    assert len(res.journeys) >= 1

    metro_journey = None
    for j in res.journeys:
        if any(leg.mode == TransportMode.METRO for leg in j.legs):
            metro_journey = j
            break

    assert metro_journey is not None, "A valid Metro journey must be returned"
    assert metro_journey.total_transfers == 0
    assert metro_journey.estimated_fare_inr > 0
    # Must contain Purple Line
    assert any("Purple Line" in leg.route_name for leg in metro_journey.legs)


def test_direct_bus_journey_hebbal_to_silkboard():
    # Route 500-D: Hebbal (13.0358, 77.5970) to Central Silk Board (12.9172, 77.6227)
    req = PlanRequest(
        origin=Location(lat=13.0358, lon=77.5970, name="Hebbal Flyover"),
        destination=Location(lat=12.9172, lon=77.6227, name="Silk Board"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS],
        objective=RoutingObjective.FASTEST
    )
    res = plan_journey_post(req)
    assert len(res.journeys) >= 1

    bus_journey = None
    for j in res.journeys:
        if any("500-D" in leg.route_name for leg in j.legs):
            bus_journey = j
            break

    assert bus_journey is not None, "Route 500-D should connect Hebbal to Silk Board"
    assert bus_journey.estimated_fare_inr >= 15.0


def test_multimodal_transfer_journey():
    # Banashankari to Indiranagar
    req = PlanRequest(
        origin=Location(lat=12.9155, lon=77.5736, name="Banashankari"),
        destination=Location(lat=12.9784, lon=77.6408, name="Indiranagar"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO],
        objective=RoutingObjective.FASTEST
    )
    res = plan_journey_post(req)
    assert len(res.journeys) >= 1

    has_valid_option = False
    for j in res.journeys:
        if j.total_transfers >= 1 or any(leg.mode in [TransportMode.BUS, TransportMode.METRO] for leg in j.legs):
            has_valid_option = True
            break
    assert has_valid_option, "Should provide viable transit option between Banashankari and Indiranagar"


def test_objective_ranking():
    # Compare fastest vs lowest cost vs least walking
    network = TransitNetwork(settings.NETWORK_DATA_PATH)
    engine = MultimodalRoutingEngine(network)

    req_fastest = PlanRequest(
        origin=Location(lat=12.9756, lon=77.5728, name="Majestic"),
        destination=Location(lat=12.995190, lon=77.757822, name="Whitefield"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO, TransportMode.DRIVE],
        objective=RoutingObjective.FASTEST
    )
    res_fastest = engine.plan_journey(req_fastest)

    req_cost = PlanRequest(
        origin=Location(lat=12.9756, lon=77.5728, name="Majestic"),
        destination=Location(lat=12.995190, lon=77.757822, name="Whitefield"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO, TransportMode.DRIVE],
        objective=RoutingObjective.LOWEST_COST
    )
    res_cost = engine.plan_journey(req_cost)

    assert len(res_fastest.journeys) > 0
    assert len(res_cost.journeys) > 0

    top_cost_fare = res_cost.journeys[0].estimated_fare_inr
    for j in res_cost.journeys:
        assert top_cost_fare <= j.estimated_fare_inr or j.total_duration_sec > res_cost.journeys[0].total_duration_sec


# =====================================================================
# Routing Accuracy & Locality Regression Tests
# =====================================================================

def test_murugeshpalya_routing_accuracy():
    """
    Regression test for reported issue:
    Origin at Murugeshpalya (12.9581, 77.6572) must board at the nearby
    Murugeshpalya Bus Stop (< 150m walk), NEVER Domlur TTMC (2.1 km away).
    """
    req = PlanRequest(
        origin=Location(lat=12.9581, lon=77.6572, name="Murugeshpalya, Bengaluru"),
        destination=Location(lat=12.995190, lon=77.757822, name="Whitefield"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS],
        objective=RoutingObjective.FASTEST
    )
    res = plan_journey_post(req)
    assert len(res.journeys) >= 1

    top_journey = res.journeys[0]
    bus_leg = next((l for l in top_journey.legs if l.mode == TransportMode.BUS), None)
    assert bus_leg is not None, "Should recommend a bus journey"
    assert "Murugeshpalya" in bus_leg.from_stop_name, (
        f"Expected boarding at Murugeshpalya Bus Stop, but got {bus_leg.from_stop_name}"
    )
    # Walking distance to boarding point must be under 150m
    access_walk_leg = top_journey.legs[0]
    assert access_walk_leg.mode == TransportMode.WALK
    assert access_walk_leg.distance_meters < 150.0, (
        f"Walk to boarding stop must be < 150m, got {access_walk_leg.distance_meters}m"
    )
    # Domlur TTMC must NOT be the boarding point
    assert "Domlur TTMC" not in bus_leg.from_stop_name


def test_multiple_bengaluru_localities_routing():
    """
    Verifies that the routing engine generalizes accurately across key Bengaluru localities:
    Domlur, Indiranagar, Marathahalli, Silk Board, Majestic, and Whitefield.
    """
    localities = [
        ("Domlur", 12.9610, 77.6387, "Majestic", 12.9772, 77.5713),
        ("Indiranagar", 12.978308, 77.638659, "Whitefield", 12.995190, 77.757822),
        ("Marathahalli", 12.9562, 77.7011, "Silk Board", 12.9172, 77.6227),
        ("Silk Board", 12.9172, 77.6227, "Hebbal", 13.0358, 77.5970),
        ("Majestic", 12.9772, 77.5713, "Whitefield", 12.995190, 77.757822),
        ("Whitefield", 12.995190, 77.757822, "Indiranagar", 12.978308, 77.638659),
    ]

    for orig_name, orig_lat, orig_lon, dest_name, dest_lat, dest_lon in localities:
        req = PlanRequest(
            origin=Location(lat=orig_lat, lon=orig_lon, name=orig_name),
            destination=Location(lat=dest_lat, lon=dest_lon, name=dest_name),
            allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO],
            objective=RoutingObjective.FASTEST
        )
        res = plan_journey_post(req)
        assert len(res.journeys) >= 1, f"Failed to compute journey for {orig_name} -> {dest_name}"
        best = res.journeys[0]
        assert best.total_duration_sec > 0
        assert len(best.legs) >= 1
        # Walking distance to transit boarding point should be reasonable (< 1500m for key hubs)
        first_leg = best.legs[0]
        if first_leg.mode == TransportMode.WALK and len(best.legs) > 1:
            assert first_leg.distance_meters <= 1500.0, (
                f"Excessive initial walk from {orig_name}: {first_leg.distance_meters}m"
            )


def test_unreachable_destination_handling():
    """
    Isolated / unreachable destination far outside the transit network should return
    either a direct walk (if within walkable bounds) or a graceful response without 500 error.
    """
    req = PlanRequest(
        origin=Location(lat=12.9784, lon=77.6408, name="Indiranagar"),
        destination=Location(lat=13.5000, lon=78.5000, name="Remote Outpost"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO],
        objective=RoutingObjective.FASTEST
    )
    res = plan_journey_post(req)
    # The API must not crash; either direct walk or empty/fallback candidate
    assert isinstance(res.journeys, list)


def test_engine_reuses_frozen_base_graph_without_mutation(monkeypatch):
    """
    MultimodalRoutingEngine must build and freeze the base graph once in __init__,
    never call build_multimodal_graph_from_network during plan_journey, and never
    mutate base graph nodes/edges/delays across requests.
    """
    import app.routing.engine as engine_module

    build_calls = {"count": 0}
    real_builder = engine_module.build_multimodal_graph_from_network

    def counting_builder(net):
        build_calls["count"] += 1
        return real_builder(net)

    monkeypatch.setattr(engine_module, "build_multimodal_graph_from_network", counting_builder)

    network = TransitNetwork(settings.NETWORK_DATA_PATH)
    engine = MultimodalRoutingEngine(network)
    assert build_calls["count"] == 1
    assert engine.base_graph.is_frozen

    base_node_keys = set(engine.base_graph.nodes.keys())
    base_edge_counts = {k: len(engine.base_graph.get_edges(k)) for k in base_node_keys}

    req = PlanRequest(
        origin=Location(lat=12.9581, lon=77.6572, name="Murugeshpalya"),
        destination=Location(lat=12.995190, lon=77.757822, name="Whitefield"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO],
        objective=RoutingObjective.FASTEST,
    )
    engine.plan_journey(req)
    network.set_dynamic_delay("bus_murugeshpalya", "bus_rajeshwari_theater", "bmtc_335e_eastbound", 900)
    resp_delayed = engine.plan_journey(req)
    network.clear_dynamic_delays()
    resp_clear = engine.plan_journey(req)

    # Base graph was built only once and remained completely untouched.
    assert build_calls["count"] == 1
    assert set(engine.base_graph.nodes.keys()) == base_node_keys
    assert {k: len(engine.base_graph.get_edges(k)) for k in base_node_keys} == base_edge_counts
    assert len(engine.base_graph.dynamic_delays) == 0
    assert any(j.is_live_adjusted for j in resp_delayed.journeys if TransportMode.BUS in j.modes_used)
    assert all(not j.is_live_adjusted for j in resp_clear.journeys)


def test_deterministic_modes_used_and_dedup_preserves_distinct_routes():
    """
    modes_used ordering must follow canonical order regardless of hash seed or leg order,
    and _rank_journeys must collapse true duplicates while preserving distinct routes
    with identical rounded duration, fare, and transfer counts.
    """
    from app.schemas.journey import Journey, RouteLeg

    network = TransitNetwork(settings.NETWORK_DATA_PATH)
    engine = MultimodalRoutingEngine(network)

    def make_journey(jid, route_id, from_id, to_id, modes):
        legs = [
            RouteLeg(
                leg_index=i,
                mode=m,
                route_name=route_id,
                route_id=route_id if m != TransportMode.WALK else None,
                from_stop_id=from_id,
                from_stop_name=from_id,
                from_lat=12.97,
                from_lon=77.59,
                to_stop_id=to_id,
                to_stop_name=to_id,
                to_lat=12.98,
                to_lon=77.60,
                departure_time_offset_sec=0,
                arrival_time_offset_sec=600,
                duration_sec=600,
                distance_meters=3000.0,
                estimated_fare_inr=20.0,
            )
            for i, m in enumerate(modes)
        ]
        return Journey(
            journey_id=jid,
            objective=RoutingObjective.FASTEST,
            summary="Test",
            total_duration_sec=1200,
            total_walking_duration_sec=0,
            total_walking_distance_meters=0.0,
            total_waiting_time_sec=0,
            total_transfers=1,
            estimated_fare_inr=20.0,
            modes_used=modes,
            legs=legs,
        )

    j_route_a = make_journey("j1", "route_A", "s1", "s2", [TransportMode.BUS, TransportMode.METRO])
    j_route_a_dup = make_journey("j2", "route_A", "s1", "s2", [TransportMode.BUS, TransportMode.METRO])
    j_route_b = make_journey("j3", "route_B", "s1", "s3", [TransportMode.BUS, TransportMode.METRO])

    ranked = engine._rank_journeys([j_route_b, j_route_a_dup, j_route_a], RoutingObjective.FASTEST)
    assert len(ranked) == 2
    route_ids = [j.legs[0].route_id for j in ranked]
    assert route_ids == ["route_A", "route_B"]

    # Repeated end-to-end plans must emit identical canonical modes_used ordering
    req = PlanRequest(
        origin=Location(lat=12.9155, lon=77.5736, name="Banashankari"),
        destination=Location(lat=12.9784, lon=77.6408, name="Indiranagar"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO],
        objective=RoutingObjective.FASTEST,
    )
    r1 = engine.plan_journey(req)
    r2 = engine.plan_journey(req)
    canon = {TransportMode.WALK: 0, TransportMode.METRO: 1, TransportMode.BUS: 2, TransportMode.DRIVE: 3}
    for j in r1.journeys:
        assert j.modes_used == sorted(j.modes_used, key=lambda m: canon[m])
    assert [[m.value for m in j.modes_used] for j in r1.journeys] == [
        [m.value for m in j.modes_used] for j in r2.journeys
    ]


def test_concurrent_independent_routing_requests():
    """
    Concurrent plan_journey calls sharing one MultimodalRoutingEngine must succeed
    independently without cross-request node/edge/delay interference.
    """
    from concurrent.futures import ThreadPoolExecutor

    network = TransitNetwork(settings.NETWORK_DATA_PATH)
    engine = MultimodalRoutingEngine(network)

    requests = [
        PlanRequest(
            origin=Location(lat=12.9581, lon=77.6572, name="Murugeshpalya"),
            destination=Location(lat=12.995190, lon=77.757822, name="Whitefield"),
            allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO],
            objective=RoutingObjective.FASTEST,
        ),
        PlanRequest(
            origin=Location(lat=12.9155, lon=77.5736, name="Banashankari"),
            destination=Location(lat=12.9755, lon=77.6066, name="MG Road"),
            allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO],
            objective=RoutingObjective.FASTEST,
        ),
        PlanRequest(
            origin=Location(lat=13.0358, lon=77.5970, name="Hebbal"),
            destination=Location(lat=12.9260, lon=77.6845, name="Bellandur"),
            allowed_modes=[TransportMode.WALK, TransportMode.BUS],
            objective=RoutingObjective.FASTEST,
        ),
        PlanRequest(
            origin=Location(lat=12.978308, lon=77.638659, name="Indiranagar"),
            destination=Location(lat=12.995190, lon=77.757822, name="Whitefield"),
            allowed_modes=[TransportMode.WALK, TransportMode.METRO],
            objective=RoutingObjective.FASTEST,
        ),
    ]

    expected = [
        (r.journeys[0].total_duration_sec, r.journeys[0].estimated_fare_inr, r.journeys[0].total_transfers)
        for r in (engine.plan_journey(req) for req in requests)
    ]

    def run(idx):
        req = requests[idx % len(requests)]
        resp = engine.plan_journey(req)
        j0 = resp.journeys[0]
        return idx % len(requests), (j0.total_duration_sec, j0.estimated_fare_inr, j0.total_transfers)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(run, range(64)))

    for req_idx, summary in results:
        assert summary == expected[req_idx]
    assert len(engine.base_graph.nodes) == len(network.stops)
    assert len(engine.base_graph.dynamic_delays) == 0


def test_concurrent_routing_reads_with_atomic_live_delay_updates_and_resets():
    """
    Concurrent plan_journey reads interleaved with atomic replace_dynamic_delays
    updates and clear_dynamic_delays resets must never observe torn snapshots
    (half-applied delays) or corrupt the shared base graph.
    """
    import threading
    from concurrent.futures import ThreadPoolExecutor

    network = TransitNetwork(settings.NETWORK_DATA_PATH)
    engine = MultimodalRoutingEngine(network)

    req = PlanRequest(
        origin=Location(lat=13.0358, lon=77.5970, name="Hebbal"),
        destination=Location(lat=12.9172, lon=77.6227, name="Silk Board"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS],
        objective=RoutingObjective.FASTEST,
    )

    # Known consistent baseline duration (0 delay)
    baseline_dur = engine.plan_journey(req).journeys[0].total_duration_sec
    route = network.routes["bmtc_500d_southbound"]
    stops = route["stops"]
    # Pick mid-corridor segments beyond origin/destination walk radius so the
    # atomic snapshot test measures an unbypassable +400s delay on 500-D
    # (below the 6621s 500-D -> 290-E -> 13 -> V-500CA detour added in Batch 4).
    mid = len(stops) // 2
    seg1 = (stops[mid], stops[mid + 1], "bmtc_500d_southbound")
    seg2 = (stops[mid + 1], stops[mid + 2], "bmtc_500d_southbound")
    batch_delay = {seg1: 200, seg2: 200}

    # Known consistent all-or-nothing delayed duration (+400s total)
    network.replace_dynamic_delays(batch_delay)
    delayed_dur = engine.plan_journey(req).journeys[0].total_duration_sec
    assert delayed_dur == baseline_dur + 400
    network.clear_dynamic_delays()

    allowed_durations = {baseline_dur, delayed_dur}
    stop_event = threading.Event()
    readers_started = threading.Barrier(7)
    errors = []
    observed = []

    def writer():
        try:
            readers_started.wait(timeout=5)
            i = 0
            while not stop_event.is_set():
                if i % 2 == 0:
                    network.replace_dynamic_delays(batch_delay)
                else:
                    network.clear_dynamic_delays()
                i += 1
        except Exception as exc:
            errors.append(exc)

    def reader():
        local_obs = []
        try:
            readers_started.wait(timeout=5)
            for _ in range(25):
                resp = engine.plan_journey(req)
                j0 = resp.journeys[0]
                local_obs.append((j0.total_duration_sec, j0.is_live_adjusted))
            return local_obs
        except Exception as exc:
            errors.append(exc)
            return local_obs

    with ThreadPoolExecutor(max_workers=7) as pool:
        wf = pool.submit(writer)
        rfs = [pool.submit(reader) for _ in range(6)]
        for rf in rfs:
            observed.extend(rf.result())
        stop_event.set()
        wf.result()

    assert not errors
    assert len(observed) == 150
    for dur, is_live in observed:
        assert dur in allowed_durations, f"Observed torn snapshot duration {dur}, expected {allowed_durations}"
        assert is_live == (dur == delayed_dur)
    assert len(engine.base_graph.dynamic_delays) == 0


def test_determinism_across_python_hash_seeds():
    """
    Separate Python subprocesses with distinct PYTHONHASHSEED values must return
    identical modes_used, summaries, durations, fares, and leg sequences.
    """
    import json
    import os
    import subprocess
    import sys

    script = (
        "import json; "
        "from app.core.config import settings; "
        "from app.routing.graph import TransitNetwork; "
        "from app.routing.engine import MultimodalRoutingEngine; "
        "from app.schemas.journey import Location, PlanRequest, RoutingObjective, TransportMode; "
        "eng = MultimodalRoutingEngine(TransitNetwork(settings.NETWORK_DATA_PATH)); "
        "req = PlanRequest("
        "origin=Location(lat=12.9581, lon=77.6572, name='Murugeshpalya'), "
        "destination=Location(lat=12.995190, lon=77.757822, name='Whitefield'), "
        "allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO], "
        "objective=RoutingObjective.FASTEST); "
        "resp = eng.plan_journey(req); "
        "out = [(j.summary, [m.value for m in j.modes_used], j.total_duration_sec, j.estimated_fare_inr, "
        "[(l.mode.value, l.route_id, l.from_stop_id, l.to_stop_id) for l in j.legs]) for j in resp.journeys]; "
        "print(json.dumps(out))"
    )

    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    outputs = []
    for seed in ("1", "42", "9999"):
        env = os.environ.copy()
        env["PYTHONHASHSEED"] = seed
        env["PYTHONPATH"] = backend_dir
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=backend_dir,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.append(json.loads(proc.stdout.strip()))

    assert outputs[0] == outputs[1] == outputs[2]
    assert len(outputs[0]) > 0

