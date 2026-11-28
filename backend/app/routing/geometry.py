"""Display geometry for already selected legs. Never changes graph costs or routing."""
import json
import logging
import math
import os
import time
from pathlib import Path

import httpx

from app.core.config import settings
from app.routing.graph import haversine_distance_meters
from app.schemas.journey import PlanResponse, RouteLeg


def valid_line(points):
    return (isinstance(points, list) and len(points) >= 2 and points[0] != points[-1]
            and all(isinstance(p, list) and len(p) == 2
                    and all(isinstance(n, (int, float)) and math.isfinite(n) for n in p)
                    and abs(p[0]) <= 180 and abs(p[1]) <= 90 for p in points))


def load_catalog():
    default = Path(__file__).resolve().parents[3] / "data/raw/geometry/transit.json"
    path = Path(os.getenv("TRANSIT_GEOMETRY_PATH", default))
    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(catalog, dict):
            return catalog
    except FileNotFoundError:
        pass
    except (ValueError, OSError):
        logging.getLogger(__name__).warning("Transit geometry catalog could not be loaded")
    return {}


def transit_shape(leg: RouteLeg, catalog):
    record = catalog.get(leg.route_id)
    leg.geometry_note = "No verified alignment for these stops on this service."
    if (not isinstance(record, dict) or not isinstance(record.get("segments"), dict)
            or not isinstance(record.get("source"), str) or not record["source"]):
        return
    runs = []
    missing = False
    previous_available = False
    for a, b in zip(leg.stop_sequence, leg.stop_sequence[1:]):
        points = record["segments"].get(f"{a}/{b}")
        if not valid_line(points):
            missing = True
            previous_available = False
            continue
        if previous_available and runs[-1][-1] == points[0]:
            runs[-1].extend(points[1:])
        else:
            runs.append(points.copy())
        previous_available = True
    if runs:
        leg.geometry_source = record["source"]
        if missing or len(runs) != 1:
            leg.geometry_status = "partial"
            leg.geometry_parts = runs
            leg.geometry_note = "Only mapped portions of this service are shown."
        else:
            leg.geometry_status = "available"
            leg.polyline = runs[0]
            leg.geometry_note = None


def road_shape(client, url, profile, leg):
    endpoints = [[leg.from_lon, leg.from_lat], [leg.to_lon, leg.to_lat]]
    response = client.post(url + "/route", json={
        "profile": profile, "points": endpoints, "points_encoded": False, "instructions": False,
        "way_point_max_distance": 0,
    })
    response.raise_for_status()
    path = response.json()["paths"][0]
    points = path["points"]["coordinates"]
    if path["points"].get("type") != "LineString" or not valid_line(points):
        return [], "No distinct mapped path between these points."
    for endpoint, snapped in zip(endpoints, (points[0], points[-1])):
        if haversine_distance_meters(endpoint[1], endpoint[0], snapped[1], snapped[0]) > 75:
            return [], "The mapped path ends too far from a selected location."
    if profile == "foot" and (leg.from_stop_id or leg.to_stop_id) and path["distance"] > settings.WALKING_RADIUS_METERS:
        return [], "Mapped walk exceeds the walking radius."
    return points, None


class JourneyGeometry:
    def __init__(self, catalog, road_url):
        self.catalog = catalog
        self.road_url = road_url.rstrip("/")

    def enrich(self, plan: PlanResponse):
        deadline = time.monotonic() + 3
        offline = not self.road_url
        memo = {}
        with httpx.Client(timeout=0.85, trust_env=False) as client:
            for journey in plan.journeys:
                for leg in journey.legs:
                    if leg.mode in ("bus", "metro"):
                        transit_shape(leg, self.catalog)
                        continue
                    if leg.distance_meters == 0:
                        leg.geometry_status = "not_needed"
                        continue
                    profile = "foot" if leg.mode == "walk" else "car"
                    key = (profile, leg.from_lat, leg.from_lon, leg.to_lat, leg.to_lon,
                           bool(leg.from_stop_id or leg.to_stop_id))
                    if key not in memo:
                        points, note = [], "Local road geometry unavailable."
                        if not offline and time.monotonic() < deadline:
                            try:
                                points, note = road_shape(client, self.road_url, profile, leg)
                            except (httpx.ConnectError, httpx.TimeoutException):
                                offline = True
                            except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
                                note = "No usable path returned for this leg."
                        memo[key] = points, note
                    leg.polyline, leg.geometry_note = memo[key]
                    if leg.polyline:
                        leg.geometry_status = "available"
                        leg.geometry_source = f"GraphHopper / OpenStreetMap ({profile})"
        return plan
