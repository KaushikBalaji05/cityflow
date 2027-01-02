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


def _default_gtfs_overlay_paths() -> list[Path]:
    root = Path(__file__).resolve().parents[3] / "data/bengaluru/gtfs_compiled"
    return [
        root / "batch1_geometries.json",
        root / "batch2_geometries.json",
        root / "batch3_geometries.json",
        root / "batch4_geometries.json",
    ]


def load_gtfs_overlay_paths() -> list[Path]:
    """
    Returns configured optional GTFS geometry overlay file paths.
    Controlled by:
      - ENABLE_GTFS_GEOMETRY: falsy values ('0', 'false', 'no', 'off') disable overlays.
      - GTFS_GEOMETRY_PATHS: optional comma-separated override list of JSON paths.
    """
    enabled = os.getenv("ENABLE_GTFS_GEOMETRY", "true").strip().lower()
    if enabled in ("0", "false", "no", "off"):
        return []
    raw_paths = os.getenv("GTFS_GEOMETRY_PATHS")
    if raw_paths is not None:
        return [Path(p.strip()) for p in raw_paths.split(",") if p.strip()]
    return _default_gtfs_overlay_paths()


def _format_gtfs_source(record: dict) -> str | None:
    source = record.get("source")
    feed_version = record.get("feed_version")
    license_id = record.get("license")
    if not (
        isinstance(source, str) and source.strip()
        and isinstance(feed_version, str) and feed_version.strip()
        and isinstance(license_id, str) and license_id.strip()
    ):
        return None
    src_label = source.strip()
    if src_label.startswith("https://github.com/"):
        src_label = src_label[len("https://github.com/"):]
    elif src_label.startswith("http://github.com/"):
        src_label = src_label[len("http://github.com/"):]
    return f"{src_label} (feed {feed_version.strip()}, {license_id.strip()})"


def load_catalog():
    logger = logging.getLogger(__name__)
    default = Path(__file__).resolve().parents[3] / "data/raw/geometry/transit.json"
    path = Path(os.getenv("TRANSIT_GEOMETRY_PATH", default))
    catalog: dict = {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            catalog = dict(loaded)
        else:
            logger.warning("Transit geometry catalog is not a JSON object: %s", path)
    except FileNotFoundError:
        pass
    except (ValueError, OSError):
        logger.warning("Transit geometry catalog could not be loaded: %s", path)

    # Load optional GTFS overlays strictly as fallback for routes absent from OSM catalog.
    for overlay_path in load_gtfs_overlay_paths():
        try:
            overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            logger.warning("Optional GTFS geometry overlay not found: %s", overlay_path)
            continue
        except (ValueError, OSError):
            logger.warning("Optional GTFS geometry overlay could not be loaded: %s", overlay_path)
            continue

        if not isinstance(overlay, dict):
            logger.warning("Optional GTFS geometry overlay is not a JSON object: %s", overlay_path)
            continue

        for route_id, record in overlay.items():
            if not isinstance(route_id, str) or not route_id:
                continue
            if route_id in catalog:
                # OSM (or earlier loaded catalog entry) always takes precedence.
                continue
            if not isinstance(record, dict) or not isinstance(record.get("segments"), dict):
                logger.warning("Skipping malformed GTFS geometry record for %s in %s", route_id, overlay_path)
                continue
            formatted_source = _format_gtfs_source(record)
            if not formatted_source:
                logger.warning("Skipping GTFS geometry record missing provenance for %s in %s", route_id, overlay_path)
                continue
            valid_segments = {
                seg_key: pts
                for seg_key, pts in record["segments"].items()
                if isinstance(seg_key, str) and valid_line(pts)
            }
            if valid_segments:
                catalog[route_id] = {
                    "source": formatted_source,
                    "segments": valid_segments,
                }
    return catalog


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
