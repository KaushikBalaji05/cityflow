import os

import httpx
import pytest

from app.api.v1.routes import engine, geometry, network
from app.routing.geometry import JourneyGeometry, road_shape, transit_shape
from app.schemas.journey import Location, PlanRequest


def plan(a, b, modes):
    def location(item):
        return Location(**network.stops[item]) if isinstance(item, str) else Location(lat=item[0], lon=item[1])
    return engine.plan_journey(PlanRequest(origin=location(a), destination=location(b), allowed_modes=modes))


def test_absent_providers_leave_endpoints_and_no_line():
    result = plan("metro_majestic", "metro_mg_road", ["walk", "drive", "metro"])
    JourneyGeometry({}, "").enrich(result)
    assert all(not l.polyline and not l.geometry_parts for j in result.journeys for l in j.legs)
    assert all(l.geometry_status in ("unavailable", "not_needed") for j in result.journeys for l in j.legs)


def test_missing_middle_segment_never_bridged():
    result = plan("metro_majestic", "metro_mg_road", ["metro"])
    leg = next(l for j in result.journeys for l in j.legs if len(l.stop_sequence) == 4)
    a, b, c, d = leg.stop_sequence
    left = [[77.55, 12.96], [77.56, 12.96]]
    right = [[77.59, 12.97], [77.60, 12.97]]
    transit_shape(leg, {leg.route_id: {"source": "fixture", "segments": {f"{a}/{b}": left, f"{c}/{d}": right}}})
    assert leg.geometry_status == "partial" and not leg.polyline
    assert leg.geometry_parts == [left, right]


@pytest.mark.parametrize("fault", ["distant_snap", "reversed_coordinates", "over_radius"])
def test_unusable_road_path_never_drawn(fault):
    result = plan((12.9581, 77.6572), (12.995190, 77.757822), ["bus"])
    leg = result.journeys[0].legs[0]
    points = [[leg.from_lon, leg.from_lat], [leg.to_lon, leg.to_lat]]
    length = leg.distance_meters
    if fault == "distant_snap":
        points[0][0] += 0.02
    elif fault == "reversed_coordinates":
        points = [point[::-1] for point in points]
    else:
        length = 4000
    path = {"distance": length, "points": {"type": "LineString", "coordinates": points}}
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"paths": [path]}))
    with httpx.Client(transport=transport) as client:
        line, reason = road_shape(client, "http://local", "foot", leg)
    assert line == [] and reason


@pytest.mark.skipif(not os.getenv("TEST_LOCAL_GEOMETRY"), reason="requires regional GraphHopper and compiled OSM relations")
@pytest.mark.parametrize("a,b,modes,case", [
    ((13.045, 77.551), (13.012, 77.678), ["walk"], "walk"),
    ((13.045, 77.551), (13.012, 77.678), ["drive"], "drive"),
    ("bus_itpl_main_gate", "bus_hopefarm", ["bus"], "bus"),
    ("metro_majestic", "metro_mg_road", ["metro"], "metro"),
    ("metro_jayanagar", "bus_murugeshpalya", ["metro", "bus"], "mixed"),
    ("metro_jayanagar", "bus_murugeshpalya", ["metro", "bus"], "transfers"),
    ((12.9581, 77.6572), (12.995190, 77.757822), ["bus"], "partial"),
])
def test_regional_network(a, b, modes, case):
    result = plan(a, b, modes)
    before = result.model_dump()
    geometry.enrich(result)
    after = result.model_dump()
    for j, original in zip(after["journeys"], before["journeys"]):
        for leg, old in zip(j["legs"], original["legs"]):
            for key in ("polyline", "geometry_parts", "geometry_source", "geometry_note", "geometry_status"):
                leg.pop(key)
                old.pop(key)
    assert before == after
    legs = [l for journey in result.journeys for l in journey.legs]
    for leg in legs:
        for part in [leg.polyline, *leg.geometry_parts]:
            assert all(77 < lon < 78 and 12 < lat < 14 for lon, lat in part)
    if case in ("walk", "drive", "metro", "bus"):
        assert any(l.mode == case and len(l.polyline) > 2 and l.geometry_source for l in legs)
    elif case in ("mixed", "transfers"):
        assert any({"metro", "bus"}.issubset(j.modes_used) and
                   j.total_transfers >= (2 if case == "transfers" else 1)
                   and any(l.mode == "metro" and l.polyline for l in j.legs) for j in result.journeys)
    else:
        direct = next(j for j in result.journeys if j.legs[0].to_stop_id == "bus_murugeshpalya"
                      and j.legs[-1].from_stop_id == "bus_whitefield_ttmc" and j.total_transfers == 0)
        assert (direct.legs[0].distance_meters, direct.legs[-1].distance_meters) == pytest.approx((66.1, 93.6), abs=.2)
        assert any(l.geometry_status == "partial" and l.geometry_parts and not l.polyline for l in direct.legs)


def test_transit_geometry_catalog_matches_canonical_network():
    import json
    import math
    from pathlib import Path
    from app.routing.graph import haversine_distance_meters

    catalog_path = Path(__file__).resolve().parents[2] / "data/raw/geometry/transit.json"
    if not catalog_path.exists():
        pytest.skip("local transit.json geometry catalog not present")

    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    valid_routes = {r["id"]: r["stops"] for r in network.routes.values()}
    seen_pairs = set()

    for route_id, record in catalog.items():
        assert route_id in valid_routes, f"Unknown route in geometry catalog: {route_id}"
        assert isinstance(record.get("source"), str) and record["source"].startswith("https://www.openstreetmap.org/relation/")
        stops_seq = valid_routes[route_id]
        adjacent = {f"{a}/{b}": (a, b) for a, b in zip(stops_seq, stops_seq[1:])}

        for pair_key, coords in record.get("segments", {}).items():
            assert (route_id, pair_key) not in seen_pairs, f"Duplicate pair {route_id}:{pair_key}"
            seen_pairs.add((route_id, pair_key))
            assert pair_key in adjacent, f"Stale non-adjacent segment in catalog: {route_id}:{pair_key}"
            assert isinstance(coords, list) and len(coords) >= 2 and coords[0] != coords[-1]
            for lon, lat in coords:
                assert math.isfinite(lon) and math.isfinite(lat)
                assert 77.0 < lon < 78.0 and 12.0 < lat < 14.0

            a_id, b_id = adjacent[pair_key]
            sa, sb = network.stops[a_id], network.stops[b_id]
            start_err = haversine_distance_meters(sa["lat"], sa["lon"], coords[0][1], coords[0][0])
            end_err = haversine_distance_meters(sb["lat"], sb["lon"], coords[-1][1], coords[-1][0])
            assert start_err <= 260.0, f"Geometry start far from {a_id} on {route_id}: {start_err:.1f}m"
            assert end_err <= 260.0, f"Geometry end far from {b_id} on {route_id}: {end_err:.1f}m"

    # Assert expected Milestone 2 coverage and honest gaps
    assert len(catalog["metro_purple_eastbound"]["segments"]) == 36
    assert len(catalog["metro_purple_westbound"]["segments"]) == 36
    assert len(catalog["metro_green_southbound"]["segments"]) == 30
    assert "metro_rv_road/metro_banashankari" not in catalog["metro_green_southbound"]["segments"]
    assert len(catalog["metro_green_northbound"]["segments"]) == 31
    assert len(catalog["metro_yellow_southbound"]["segments"]) == 15
    assert len(catalog["metro_yellow_northbound"]["segments"]) == 14
    assert "metro_ragigudda/metro_rv_road" not in catalog["metro_yellow_northbound"]["segments"]
    assert len(catalog["metro_pink_northbound"]["segments"]) == 5
    assert len(catalog["metro_pink_southbound"]["segments"]) == 5
