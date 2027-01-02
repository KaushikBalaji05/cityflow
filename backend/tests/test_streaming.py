import pytest
from datetime import datetime, timezone
from fastapi.testclient import TestClient

from app.main import app
from app.core.config import settings
from app.routing.graph import TransitNetwork
from app.routing.engine import MultimodalRoutingEngine
from app.schemas.journey import Location, PlanRequest, TransportMode, RoutingObjective
from app.streaming.schemas import (
    CongestionLevel,
    DelayCause,
    TrafficEvent,
    TransitDelayEvent,
    SimulationTickRequest,
)
from app.streaming.kafka_producer import CityFlowKafkaProducer
from app.streaming.live_state import LiveMobilityState, live_state
from app.streaming.simulator import BengaluruMobilitySimulator


@pytest.fixture
def test_client():
    return TestClient(app)


def test_traffic_event_schema_validation():
    event = TrafficEvent(
        segment_id="orr_silk_board_bellandur",
        corridor_name="Outer Ring Road",
        speed_kmh=15.0,
        free_flow_speed_kmh=45.0,
        congestion_level=CongestionLevel.HIGH,
        congestion_multiplier=3.0,
        length_meters=5200.0,
    )
    assert event.speed_kmh == 15.0
    assert event.congestion_multiplier == 3.0
    assert event.confidence == 0.95
    assert isinstance(event.event_id, str)
    assert len(event.event_id) > 10

    # Test serialization to JSON dict
    data = event.model_dump(mode="json")
    assert data["segment_id"] == "orr_silk_board_bellandur"
    assert data["congestion_level"] == "HIGH"


def test_transit_delay_event_schema_validation():
    event = TransitDelayEvent(
        route_id="bmtc_500d_northbound",
        route_name="BMTC Route 500-D",
        mode="bus",
        stop_id="bus_central_silk_board",
        stop_name="Central Silk Board",
        delay_seconds=600,
        cause=DelayCause.TRAFFIC_HOLD,
    )
    assert event.delay_seconds == 600
    assert event.cause == DelayCause.TRAFFIC_HOLD
    assert event.mode == "bus"

    data = event.model_dump(mode="json")
    assert data["delay_seconds"] == 600
    assert data["cause"] == "TRAFFIC_HOLD"


def test_kafka_producer_resilient_fallback():
    # Producer without broker must gracefully fall back to local buffer
    producer = CityFlowKafkaProducer(bootstrap_servers="localhost:9999", auto_connect=False)
    assert not producer.is_connected()

    t_event = TrafficEvent(
        segment_id="test_seg",
        corridor_name="Test Corridor",
        speed_kmh=30.0,
        free_flow_speed_kmh=40.0,
        congestion_level=CongestionLevel.MODERATE,
        congestion_multiplier=1.33,
    )
    success = producer.publish_traffic_event(t_event)
    assert success is True

    d_event = TransitDelayEvent(
        route_id="test_route",
        route_name="Test Route",
        stop_id="test_stop",
        stop_name="Test Stop",
        delay_seconds=180,
    )
    success = producer.publish_transit_delay(d_event)
    assert success is True

    stats = producer.get_stats()
    assert stats["total_traffic_events_published"] >= 1
    assert stats["total_transit_delays_published"] >= 1


def test_bengaluru_simulator_scenarios():
    sim = BengaluruMobilitySimulator()

    # 1. Normal scenario
    traffic_normal, delays_normal = sim.generate_events(scenario="normal")
    assert len(traffic_normal) >= 8
    assert len(delays_normal) >= 8
    for te in traffic_normal:
        assert te.speed_kmh > 0
        assert te.congestion_multiplier >= 1.0

    # 2. Silk Board Gridlock scenario
    traffic_gridlock, delays_gridlock = sim.generate_events(scenario="silk_board_gridlock")
    silk_board_events = [te for te in traffic_gridlock if "silk_board" in te.segment_id]
    assert len(silk_board_events) > 0
    assert silk_board_events[0].congestion_level == CongestionLevel.SEVERE
    assert silk_board_events[0].speed_kmh <= 10.0

    # 3. Monsoon rain scenario
    traffic_rain, delays_rain = sim.generate_events(scenario="monsoon_rain")
    rain_delays = [de for de in delays_rain if de.cause == DelayCause.WEATHER_RAIN]
    assert len(rain_delays) > 0

    # Check rail resilience: Metro delays should remain significantly lower than bus delays
    metro_delays = [de.delay_seconds for de in delays_rain if de.mode == "metro"]
    bus_delays = [de.delay_seconds for de in delays_rain if de.mode == "bus"]
    if metro_delays and bus_delays:
        assert max(metro_delays) <= 60
        assert max(bus_delays) >= 600


def test_live_state_aggregation_and_health_index():
    custom_state = LiveMobilityState(max_buffer_size=100)

    # Initially empty: corridors report 100% health
    metrics = custom_state.get_corridor_metrics()
    assert len(metrics) >= 6
    orr = next(m for m in metrics if "Outer Ring Road" in m.corridor_name)
    assert orr.health_index == 100.0

    # Record severe traffic on ORR
    ev1 = TrafficEvent(
        segment_id="orr_silk_board_bellandur",
        corridor_name="Outer Ring Road (Silk Board to Marathahalli)",
        speed_kmh=15.0,
        free_flow_speed_kmh=45.0,
        congestion_level=CongestionLevel.SEVERE,
        congestion_multiplier=3.0,
    )
    ev2 = TrafficEvent(
        segment_id="orr_bellandur_marathahalli",
        corridor_name="Outer Ring Road (Silk Board to Marathahalli)",
        speed_kmh=15.0,
        free_flow_speed_kmh=45.0,
        congestion_level=CongestionLevel.SEVERE,
        congestion_multiplier=3.0,
    )
    custom_state.record_traffic_event(ev1)
    custom_state.record_traffic_event(ev2)

    # Record transit delay on Route 500-D
    delay_ev = TransitDelayEvent(
        route_id="bmtc_500d_northbound",
        route_name="BMTC Route 500-D (Hebbal to Silk Board)",
        mode="bus",
        stop_id="bus_central_silk_board",
        stop_name="Central Silk Board",
        delay_seconds=900,
        cause=DelayCause.TRAFFIC_HOLD,
    )
    custom_state.record_transit_delay(delay_ev)

    updated_metrics = custom_state.get_corridor_metrics()
    orr_updated = next(m for m in updated_metrics if "Outer Ring Road" in m.corridor_name)
    # 15 / 45 * 100 = 33.3%
    assert 30.0 <= orr_updated.health_index <= 35.0
    assert orr_updated.congestion_level == CongestionLevel.SEVERE
    assert orr_updated.active_transit_delays_sec == 900
    assert any("500-D" in r for r in orr_updated.impacted_routes)


def test_live_dynamic_routing_synchronization():
    network = TransitNetwork(settings.NETWORK_DATA_PATH)
    engine = MultimodalRoutingEngine(network)
    custom_state = LiveMobilityState(max_buffer_size=100)

    # Plan baseline journey from Hebbal to Silk Board (uses bmtc_500d_southbound)
    req = PlanRequest(
        origin=Location(lat=13.0358, lon=77.5970, name="Hebbal Flyover"),
        destination=Location(lat=12.9172, lon=77.6227, name="Silk Board"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS],
        objective=RoutingObjective.FASTEST,
    )
    baseline = engine.plan_journey(req).journeys[0]
    assert baseline.is_live_adjusted is False
    assert sum(l.duration_sec + l.waiting_time_sec for l in baseline.legs) == baseline.total_duration_sec

    # Inject a delay on a mid-corridor stop of bmtc_500d_southbound (Hebbal -> Silk Board)
    sb_stops = network.routes["bmtc_500d_southbound"]["stops"]
    mid_stop = sb_stops[len(sb_stops) // 2]
    delay_ev = TransitDelayEvent(
        route_id="bmtc_500d_southbound",
        route_name="BMTC Route 500-D (Hebbal to Silk Board)",
        mode="bus",
        stop_id=mid_stop,
        stop_name=network.stops[mid_stop]["name"],
        delay_seconds=300,
        cause=DelayCause.TRAFFIC_HOLD,
    )
    custom_state.record_transit_delay(delay_ev)

    # Apply to network
    applied = custom_state.apply_to_routing_graph(network)
    assert applied == 1
    assert len(network.dynamic_delays) == 1

    resp = engine.plan_journey(req)
    assert len(resp.journeys) >= 1

    # Verify delay propagates to both total_duration_sec and leg duration_sec
    j = resp.journeys[0]
    assert j.is_live_adjusted is True
    assert j.total_duration_sec == baseline.total_duration_sec + 300
    assert sum(l.duration_sec + l.waiting_time_sec for l in j.legs) == j.total_duration_sec
    assert any("Adjusted for live streaming delays" in a for a in j.assumptions)

    # Reset state restores exact baseline
    custom_state.reset_state(network=network)
    assert len(network.dynamic_delays) == 0
    restored = engine.plan_journey(req).journeys[0]
    assert restored.total_duration_sec == baseline.total_duration_sec
    assert restored.is_live_adjusted is False


def test_simulator_and_corridors_match_canonical_network():
    network = TransitNetwork(settings.NETWORK_DATA_PATH)
    sim = BengaluruMobilitySimulator()
    ls = LiveMobilityState()

    sim_routes = set()
    seen_entries = set()
    for seg in sim.segments:
        for rid, _, sid, mode in seg["routes"]:
            key = (seg["segment_id"], rid, sid)
            assert key not in seen_entries, f"Duplicate simulator entry: {key}"
            seen_entries.add(key)
            assert rid in network.routes, f"Simulator references missing route {rid}"
            route = network.routes[rid]
            assert route["mode"] == mode, f"Mode mismatch for {rid}: {mode} != {route['mode']}"
            assert sid in route["stops"], f"Stop {sid} not on route {rid}"
            sim_routes.add(rid)

    # All 8 metro directed routes and all 40 BMTC directed routes (48/48) must be covered.
    assert sim_routes == set(network.routes)
    assert len(sim_routes) == 48

    sim_seg_ids = {s["segment_id"] for s in sim.segments}
    ls_routes = set()
    for cname, meta in ls._corridor_definitions.items():
        for seg_id in meta["segments"]:
            assert seg_id in sim_seg_ids, f"Corridor {cname} references unknown segment {seg_id}"
        for rid in meta["routes"]:
            assert rid in network.routes, f"Corridor {cname} references missing route {rid}"
            ls_routes.add(rid)
    assert ls_routes == set(network.routes)


def test_apply_to_routing_graph_covers_all_48_routes_and_avoids_self_loops():
    network = TransitNetwork(settings.NETWORK_DATA_PATH)
    ls = LiveMobilityState()

    expected_keys = set()
    for rid, route in network.routes.items():
        stops = route["stops"]
        for i in range(1, len(stops)):
            expected_keys.add((stops[i - 1], stops[i], rid))
            ls.record_transit_delay(
                TransitDelayEvent(
                    route_id=rid,
                    route_name=route["name"],
                    mode=route["mode"],
                    stop_id=stops[i],
                    stop_name=network.stops[stops[i]]["name"],
                    delay_seconds=60,
                    cause=DelayCause.TRAFFIC_HOLD,
                )
            )
    applied = ls.apply_to_routing_graph(network)
    assert applied == 1378
    assert set(network.get_dynamic_delays_snapshot().keys()) == expected_keys
    ls.reset_state(network=network)

    # Terminus stop (idx == 0) must map to the first outgoing edge, never a self-loop,
    # and max() must keep the larger delay if idx == 0 and idx == 1 both report delays.
    r_stops = network.routes["bmtc_500d_northbound"]["stops"]
    ls.record_transit_delay(
        TransitDelayEvent(
            route_id="bmtc_500d_northbound",
            route_name="BMTC Route 500-D (Silk Board to Hebbal)",
            mode="bus",
            stop_id=r_stops[0],
            stop_name=network.stops[r_stops[0]]["name"],
            delay_seconds=420,
            cause=DelayCause.TRAFFIC_HOLD,
        )
    )
    ls.record_transit_delay(
        TransitDelayEvent(
            route_id="bmtc_500d_northbound",
            route_name="BMTC Route 500-D (Silk Board to Hebbal)",
            mode="bus",
            stop_id=r_stops[1],
            stop_name=network.stops[r_stops[1]]["name"],
            delay_seconds=120,
            cause=DelayCause.TRAFFIC_HOLD,
        )
    )
    assert ls.apply_to_routing_graph(network) == 1
    snap = network.get_dynamic_delays_snapshot()
    assert (r_stops[0], r_stops[0], "bmtc_500d_northbound") not in snap
    assert snap[(r_stops[0], r_stops[1], "bmtc_500d_northbound")] == 420
    ls.reset_state(network=network)


def test_delay_isolation_for_bus_metro_and_unrelated_routes():
    network = TransitNetwork(settings.NETWORK_DATA_PATH)
    engine = MultimodalRoutingEngine(network)
    ls = LiveMobilityState()

    # 1. BMTC journey (BSK -> Shivajinagar via Route 13)
    req_bus = PlanRequest(
        origin=Location(lat=12.9158, lon=77.5739, name="Banashankari"),
        destination=Location(lat=12.9836, lon=77.6031, name="Shivajinagar"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS, TransportMode.METRO],
        objective=RoutingObjective.FASTEST,
    )
    base_bus = engine.plan_journey(req_bus).journeys[0]
    assert base_bus.is_live_adjusted is False

    # Delay on an unrelated metro route must not affect BSK -> Shivajinagar or mark it live-adjusted
    ls.record_transit_delay(
        TransitDelayEvent(
            route_id="metro_purple_eastbound",
            route_name="Namma Metro Purple Line (Eastbound)",
            mode="metro",
            stop_id="metro_itpl",
            stop_name="ITPL Metro Station",
            delay_seconds=600,
            cause=DelayCause.SIGNAL_FAILURE,
        )
    )
    ls.apply_to_routing_graph(network)
    unaffected = engine.plan_journey(req_bus).journeys[0]
    assert unaffected.total_duration_sec == base_bus.total_duration_sec
    assert unaffected.estimated_fare_inr == base_bus.estimated_fare_inr
    assert unaffected.total_transfers == base_bus.total_transfers
    assert unaffected.is_live_adjusted is False
    ls.reset_state(network=network)

    # Delay on a used BMTC segment (Route 13) propagates accurately to total and leg durations
    r13 = network.routes["bmtc_13_northbound"]["stops"]
    ls.record_transit_delay(
        TransitDelayEvent(
            route_id="bmtc_13_northbound",
            route_name="BMTC Route 13 (Banashankari to Shivajinagar)",
            mode="bus",
            stop_id=r13[len(r13) // 2],
            stop_name=network.stops[r13[len(r13) // 2]]["name"],
            delay_seconds=180,
            cause=DelayCause.TRAFFIC_HOLD,
        )
    )
    ls.apply_to_routing_graph(network)
    delayed_bus = engine.plan_journey(req_bus).journeys[0]
    assert delayed_bus.is_live_adjusted is True
    assert delayed_bus.total_duration_sec == base_bus.total_duration_sec + 180
    assert delayed_bus.estimated_fare_inr == base_bus.estimated_fare_inr
    assert sum(l.duration_sec + l.waiting_time_sec for l in delayed_bus.legs) == delayed_bus.total_duration_sec
    ls.reset_state(network=network)

    # 2. Metro journey (Indiranagar -> MG Road via Purple Line westbound)
    req_metro = PlanRequest(
        origin=Location(lat=12.9783, lon=77.6386, name="Indiranagar"),
        destination=Location(lat=12.9756, lon=77.6066, name="MG Road"),
        allowed_modes=[TransportMode.WALK, TransportMode.METRO],
        objective=RoutingObjective.FASTEST,
    )
    base_metro = engine.plan_journey(req_metro).journeys[0]
    ls.record_transit_delay(
        TransitDelayEvent(
            route_id="metro_purple_westbound",
            route_name="Namma Metro Purple Line (Westbound)",
            mode="metro",
            stop_id="metro_trinity",
            stop_name="Trinity Metro Station",
            delay_seconds=180,
            cause=DelayCause.SIGNAL_FAILURE,
        )
    )
    ls.apply_to_routing_graph(network)
    delayed_metro = engine.plan_journey(req_metro).journeys[0]
    assert delayed_metro.is_live_adjusted is True
    assert delayed_metro.total_duration_sec == base_metro.total_duration_sec + 180
    assert delayed_metro.estimated_fare_inr == base_metro.estimated_fare_inr
    assert sum(l.duration_sec + l.waiting_time_sec for l in delayed_metro.legs) == delayed_metro.total_duration_sec
    ls.reset_state(network=network)
    assert engine.plan_journey(req_metro).journeys[0].total_duration_sec == base_metro.total_duration_sec


def test_headways_preserved_and_waiting_time_consistent():
    from app.routing.graph_builder import build_multimodal_graph_from_network

    network = TransitNetwork(settings.NETWORK_DATA_PATH)
    graph = build_multimodal_graph_from_network(network)

    expected_metro_hw = {
        "metro_purple_eastbound": 300,
        "metro_purple_westbound": 300,
        "metro_green_southbound": 360,
        "metro_green_northbound": 360,
        "metro_yellow_southbound": 480,
        "metro_yellow_northbound": 480,
        "metro_pink_northbound": 600,
        "metro_pink_southbound": 600,
    }
    for rid, hw in expected_metro_hw.items():
        assert network.routes[rid]["headway_seconds"] == hw

    for rid, route in network.routes.items():
        if route["mode"] == "bus":
            assert 240 <= route["headway_seconds"] <= 1800

    # Every transit edge in the graph must inherit its route's exact headway_seconds
    for edges in graph.adjacency.values():
        for e in edges:
            if e.edge_type.value == "transit":
                assert e.headway_sec == network.routes[e.route_id]["headway_seconds"]

    # Waiting time on initial boarding matches (headway - (arrival % headway)) % headway
    engine = MultimodalRoutingEngine(network)
    req = PlanRequest(
        origin=Location(lat=12.9158, lon=77.5739, name="Banashankari"),
        destination=Location(lat=12.9836, lon=77.6031, name="Shivajinagar"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS],
        objective=RoutingObjective.FASTEST,
    )
    j = engine.plan_journey(req).journeys[0]
    walk_in = j.legs[0]
    first_bus = j.legs[1]
    hw = network.routes[first_bus.route_id]["headway_seconds"]
    expected_wait = (hw - (walk_in.arrival_time_offset_sec % hw)) % hw
    assert first_bus.waiting_time_sec == expected_wait


def test_concurrent_live_state_apply_and_reset_is_atomic():
    import threading
    from concurrent.futures import ThreadPoolExecutor

    network = TransitNetwork(settings.NETWORK_DATA_PATH)
    engine = MultimodalRoutingEngine(network)
    ls = LiveMobilityState()

    req = PlanRequest(
        origin=Location(lat=13.0358, lon=77.5970, name="Hebbal"),
        destination=Location(lat=12.9172, lon=77.6227, name="Silk Board"),
        allowed_modes=[TransportMode.WALK, TransportMode.BUS],
        objective=RoutingObjective.FASTEST,
    )
    baseline_dur = engine.plan_journey(req).journeys[0].total_duration_sec

    sb_stops = network.routes["bmtc_500d_southbound"]["stops"]
    mid = len(sb_stops) // 2
    ev1 = TransitDelayEvent(
        route_id="bmtc_500d_southbound", route_name="500-D SB", mode="bus",
        stop_id=sb_stops[mid], stop_name=sb_stops[mid], delay_seconds=200, cause=DelayCause.TRAFFIC_HOLD,
    )
    ev2 = TransitDelayEvent(
        route_id="bmtc_500d_southbound", route_name="500-D SB", mode="bus",
        stop_id=sb_stops[mid + 1], stop_name=sb_stops[mid + 1], delay_seconds=200, cause=DelayCause.TRAFFIC_HOLD,
    )

    ls.record_transit_delay(ev1)
    ls.record_transit_delay(ev2)
    ls.apply_to_routing_graph(network)
    delayed_dur = engine.plan_journey(req).journeys[0].total_duration_sec
    assert delayed_dur == baseline_dur + 400
    ls.reset_state(network=network)

    allowed = {baseline_dur, delayed_dur}
    stop_event = threading.Event()
    barrier = threading.Barrier(6)
    errors = []
    observed = []

    def writer():
        try:
            barrier.wait(timeout=5)
            i = 0
            while not stop_event.is_set():
                if i % 2 == 0:
                    ls.record_transit_delay(ev1)
                    ls.record_transit_delay(ev2)
                    ls.apply_to_routing_graph(network)
                else:
                    ls.reset_state(network=network)
                i += 1
        except Exception as exc:
            errors.append(exc)

    def reader():
        out = []
        try:
            barrier.wait(timeout=5)
            for _ in range(20):
                out.append(engine.plan_journey(req).journeys[0].total_duration_sec)
            return out
        except Exception as exc:
            errors.append(exc)
            return out

    with ThreadPoolExecutor(max_workers=6) as pool:
        wf = pool.submit(writer)
        rfs = [pool.submit(reader) for _ in range(5)]
        for rf in rfs:
            observed.extend(rf.result())
        stop_event.set()
        wf.result()

    assert not errors
    assert len(observed) == 100
    for dur in observed:
        assert dur in allowed, f"Observed torn snapshot duration {dur}, expected {allowed}"


def test_api_live_endpoints(test_client):
    # 1. Reset delays first
    res_reset = test_client.post("/api/v1/live/reset")
    assert res_reset.status_code == 200

    # 2. Get corridor metrics
    res_corridors = test_client.get("/api/v1/live/corridors")
    assert res_corridors.status_code == 200
    corridors = res_corridors.json()
    assert len(corridors) >= 6

    # 3. Trigger simulation tick with peak_evening scenario
    res_tick = test_client.post(
        "/api/v1/live/simulate/tick",
        json={"ticks": 2, "scenario": "peak_evening"}
    )
    assert res_tick.status_code == 200
    tick_data = res_tick.json()
    assert tick_data["traffic_events_generated"] >= 16
    assert tick_data["transit_delays_generated"] >= 16
    assert tick_data["scenario_applied"] == "peak_evening"

    # 4. Check events endpoints
    res_traffic = test_client.get("/api/v1/live/events/traffic?limit=10")
    assert res_traffic.status_code == 200
    assert len(res_traffic.json()) <= 10

    res_delays = test_client.get("/api/v1/live/events/delays?limit=10")
    assert res_delays.status_code == 200
    assert len(res_delays.json()) <= 10

    # 5. Check health check endpoint contains streaming stats
    res_health = test_client.get("/api/v1/health")
    assert res_health.status_code == 200
    health_data = res_health.json()
    assert "streaming" in health_data
    assert health_data["streaming"]["traffic_events_published"] > 0
