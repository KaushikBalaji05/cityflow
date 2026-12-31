"""Deterministic BMTC GTFS compiler and existing-corridor repair auditor (M3C).

Reads an audited Vonter/bmtc-gtfs ZIP snapshot (ODbL-1.0), validates all GTFS
tables and foreign keys, normalizes routes/directions/fare tiers, groups trips
into route-direction stop-sequence patterns (preserving variants), extracts real
shape geometries without fabrication, and produces compact, reproducible
candidate outputs under a separate output directory (never overwrites canonical
data/bengaluru/network.json).

Usage:
    python backend/scripts/bmtc_gtfs_compiler.py \
        --gtfs-zip C:\\Users\\kaush\\AppData\\Local\\Temp\\cityflow_bmtc_research\\bmtc.zip \
        --expected-sha256 61676fea58a92ace8e60309bfa306b7e0a1d9f3e997d6ec185a1add674b349f8 \
        --network-json data/bengaluru/network.json \
        --output-dir data/bengaluru/gtfs_compiled
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import statistics
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from bmtc_clustering import (  # noqa: E402
    BENGALURU_BOUNDS,
    GtfsStop,
    cluster_gtfs_stops_with_report,
    haversine_m,
    summarize_clusters,
)

SOURCE_REPO = "https://github.com/Vonter/bmtc-gtfs"
SOURCE_LICENSE = "ODbL-1.0"
ODBL_URL = "https://opendatacommons.org/licenses/odbl/1-0/"

MIN_VALID_SPEED_KMH = 2.0
MAX_VALID_SPEED_KMH = 65.0
SHORT_TRIP_THRESHOLD = 5
MAX_SHAPE_PTS_EXPORT = 600


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def parse_gtfs_time_sec(raw: str) -> Optional[int]:
    """Parses HH:MM:SS (allowing GTFS >= 24:00:00) into integer seconds."""
    if not raw:
        return None
    parts = raw.strip().split(":")
    if len(parts) != 3:
        return None
    try:
        hh, mm, ss = int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError:
        return None
    if hh < 0 or not (0 <= mm < 60) or not (0 <= ss < 60):
        return None
    return hh * 3600 + mm * 60 + ss


def parse_float(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    s = str(raw).strip()
    if not s:
        return None
    try:
        val = float(s)
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def normalize_direction_from_endpoints(
    start_lat: float, start_lon: float, end_lat: float, end_lon: float
) -> str:
    """Computes cardinal direction from first->last stop vector."""
    dlat = end_lat - start_lat
    mean_lat_rad = math.radians((start_lat + end_lat) * 0.5)
    dlon_scaled = (end_lon - start_lon) * math.cos(mean_lat_rad)
    if abs(dlat) >= abs(dlon_scaled):
        return "northbound" if dlat >= 0.0 else "southbound"
    return "eastbound" if dlon_scaled >= 0.0 else "westbound"


def normalize_public_route_number(short_name: str) -> str:
    """Normalizes spacing/casing while preserving distinct suffixes/prefixes (e.g., V-335E, 201-G)."""
    return " ".join((short_name or "").strip().upper().split())


def classify_fare_tier(route_desc: str) -> Tuple[str, str, str]:
    """
    Explicitly classifies BMTC fare tier from GTFS route_desc tokens ONLY.
    Never infers fare tier from route_short_name alone.

    Returns (fare_tier, confidence, reason).
    """
    tokens = {t.strip().lower() for t in (route_desc or "").split(";") if t.strip()}
    if not tokens:
        return ("uncertain", "low", "route_desc is empty; manual fare-tier review required.")

    has_ordinary = any(t in ("ordinary", "ordinary express") for t in tokens)
    has_vajra = "vajra" in tokens
    has_vayu = "vayu vajra" in tokens
    has_vistara = any("vistara" in t for t in tokens)

    if has_vayu:
        return (
            "uncertain",
            "low",
            f"Airport/mixed Vayu Vajra service ({route_desc!r}); excluded from city Ordinary/Vajra slabs.",
        )
    if has_vistara:
        return (
            "uncertain",
            "low",
            f"Vistara service ({route_desc!r}) not mapped to standard M3B Ordinary/Vajra slabs.",
        )
    if has_ordinary and has_vajra:
        return (
            "uncertain",
            "low",
            f"Conflicting Ordinary and Vajra tags ({route_desc!r}); requires manual review.",
        )
    if has_vajra:
        return ("bmtc_vajra", "high", f"Explicit Vajra token in route_desc ({route_desc!r}).")
    if has_ordinary:
        return ("bmtc_ordinary", "high", f"Explicit Ordinary token in route_desc ({route_desc!r}).")
    return (
        "uncertain",
        "low",
        f"Unrecognized route_desc ({route_desc!r}); manual fare-tier review required.",
    )


def _downsample_coords(coords: List[List[float]], max_pts: int = MAX_SHAPE_PTS_EXPORT) -> List[List[float]]:
    if len(coords) <= max_pts:
        return coords
    step = (len(coords) - 1) / (max_pts - 1)
    idxs = sorted({round(i * step) for i in range(max_pts)})
    return [coords[i] for i in idxs]


def _read_csv_from_zip(zf: zipfile.ZipFile, name: str):
    with zf.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))


def _canonical_endpoint_match(lat: float, lon: float, candidates: Sequence[Dict[str, Any]], max_m: float = 1200.0):
    best = None
    for s in candidates:
        d = haversine_m(lat, lon, s["lat"], s["lon"])
        if best is None or d < best[0]:
            best = (d, s)
    if best and best[0] <= max_m:
        return best
    return None


def _compile_existing_corridor_proposals(
    network_data: Dict[str, Any],
    routes: Dict[str, Dict[str, Any]],
    stops: Dict[str, Dict[str, Any]],
    patterns_by_route: Dict[str, List[Dict[str, Any]]],
    zf: zipfile.ZipFile,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Audits CityFlow's 4 existing BMTC corridors (500-D, 335-E, 201, 365) against
    compiled GTFS patterns and exports real GTFS shape geometries only for the
    matched candidate patterns (never fabricates missing shapes).
    """
    bus_stops_by_id = {s["id"]: s for s in network_data["stops"] if s["mode"] == "bus"}
    existing_groups = [
        ("500-D", ["500-D", "V-500D"], ["bmtc_500d_southbound", "bmtc_500d_northbound"]),
        ("335-E", ["335-E", "V-335E"], ["bmtc_335e_eastbound", "bmtc_335e_westbound"]),
        ("201", ["201", "201-G", "V-201G"], ["bmtc_201_eastbound", "bmtc_201_westbound"]),
        ("365", ["365", "365-J", "V-365"], ["bmtc_365_southbound", "bmtc_365_northbound"]),
    ]

    needed_shape_ids = set()
    corridors_out: List[Dict[str, Any]] = []

    for label, target_shorts, cf_route_ids in existing_groups:
        cf_routes = [r for r in network_data["transit_routes"] if r["id"] in cf_route_ids]
        target_set = {normalize_public_route_number(s) for s in target_shorts}

        matched_gtfs_rids = sorted(
            rid
            for rid, r in routes.items()
            if normalize_public_route_number(r["route_short_name"]) in target_set
        )

        # Build existing corridor reference endpoints from first CF route
        ref_r = cf_routes[0]
        ref_orig = bus_stops_by_id[ref_r["stops"][0]]
        ref_dest = bus_stops_by_id[ref_r["stops"][-1]]

        candidates_info: List[Dict[str, Any]] = []
        for rid in matched_gtfs_rids:
            r = routes[rid]
            tier, tier_conf, tier_reason = classify_fare_tier(r.get("route_desc", ""))
            pats = patterns_by_route.get(rid, [])
            primary_by_dir: Dict[str, Dict[str, Any]] = {}
            for p in pats:
                did = p["gtfs_direction_id"]
                if did not in primary_by_dir or p["trip_count"] > primary_by_dir[did]["trip_count"]:
                    primary_by_dir[did] = p

            dir_summaries = []
            for did in sorted(primary_by_dir):
                p = primary_by_dir[did]
                s_first = stops[p["stop_ids"][0]]
                s_last = stops[p["stop_ids"][-1]]
                # Score endpoint distance to existing CityFlow corridor (either orientation)
                d_fwd = haversine_m(ref_orig["lat"], ref_orig["lon"], s_first["lat"], s_first["lon"]) + haversine_m(
                    ref_dest["lat"], ref_dest["lon"], s_last["lat"], s_last["lon"]
                )
                d_rev = haversine_m(ref_orig["lat"], ref_orig["lon"], s_last["lat"], s_last["lon"]) + haversine_m(
                    ref_dest["lat"], ref_dest["lon"], s_first["lat"], s_first["lon"]
                )
                best_pair_d = min(d_fwd, d_rev)
                if p.get("shape_id"):
                    needed_shape_ids.add(p["shape_id"])

                # Map GTFS stops to nearest existing canonical stop within 1200 m (for audit visibility)
                aligned_existing = []
                for gsid in p["stop_ids"]:
                    gs = stops[gsid]
                    m = _canonical_endpoint_match(gs["lat"], gs["lon"], [bus_stops_by_id[k] for k in ref_r["stops"]], max_m=450.0)
                    if m:
                        aligned_existing.append({
                            "gtfs_stop_id": gsid,
                            "gtfs_stop_name": gs["name"],
                            "canonical_stop_id": m[1]["id"],
                            "distance_m": round(m[0], 1),
                        })

                dir_summaries.append({
                    "gtfs_direction_id": did,
                    "normalized_direction": p["direction"],
                    "proposed_cityflow_route_id": (
                        f"bmtc_gtfs_{normalize_public_route_number(r['route_short_name']).lower().replace('-', '').replace(' ', '_')}_{p['direction']}"
                        if label == "201"
                        else None
                    ),
                    "headsign": p["headsign"],
                    "trip_count": p["trip_count"],
                    "total_variants_in_direction": sum(1 for x in pats if x["gtfs_direction_id"] == did),
                    "stop_count": len(p["stop_ids"]),
                    "representative_trip_id": p["representative_trip_id"],
                    "shape_id": p["shape_id"],
                    "geometry_status": p["geometry_status"],
                    "endpoint_pair_error_m": round(best_pair_d, 1),
                    "length_haversine_m": p["length_haversine_m"],
                    "speed_warning_count": p["speed_warning_count"],
                    "aligned_existing_stops_count": len(aligned_existing),
                    "aligned_existing_stops": aligned_existing,
                    "stop_sequence": [
                        {
                            "gtfs_stop_id": gsid,
                            "name": stops[gsid]["name"],
                            "lat": stops[gsid]["lat"],
                            "lon": stops[gsid]["lon"],
                        }
                        for gsid in p["stop_ids"]
                    ],
                    "median_segment_duration_sec": p["median_segment_duration_sec"],
                })

            candidates_info.append({
                "gtfs_route_id": rid,
                "route_short_name": r["route_short_name"],
                "route_long_name": r["route_long_name"],
                "route_desc": r.get("route_desc", ""),
                "fare_tier": tier,
                "fare_tier_confidence": tier_conf,
                "fare_tier_reason": tier_reason,
                "total_patterns": len(pats),
                "primary_directions": dir_summaries,
            })

        # Explicit identity assessment & recommendation (do not auto-mutate network.json)
        extra_metadata: Dict[str, Any] = {}
        if label == "500-D":
            status = "identity_match_expand_stops"
            conflict_note = (
                "Pure Ordinary GTFS 500-D (Central Silk Board <-> Hebbala) directly matches existing "
                "bmtc_500d_southbound / bmtc_500d_northbound. V-500D exists separately in GTFS (one Vajra, "
                "one mislabelled Ordinary) and should NOT overwrite bmtc_500d_*."
            )
            action = "Preserve bmtc_500d_southbound/northbound IDs; expand 13 -> ~36 stops after M3D review."
        elif label == "335-E":
            status = "tier_uncertain_investigate"
            conflict_note = (
                "Existing bmtc_335e_* uses short_name='335-E' with fare_tier='bmtc_vajra', matching the "
                "physical corridor of GTFS V-335E (Kadugodi Bus Stand <-> Majestic KBS, 46 EB / 43 WB stops). "
                "Per M3C Decision 3, fare tier remains 'uncertain' (low confidence) because route_desc "
                "carries conflicting tags ('Mobile ticketing; Vajra; Vayu Vajra' on BMTC:2f6283bb6e81, "
                "'Mobile ticketing; Vayu Vajra' on separate 7-trip BMTC:9e549c347c7d)."
            )
            action = (
                "Keep fare tier 'uncertain' and keep the 7-trip BMTC:9e549c347c7d record separate until "
                "manual sign-off on fleet/service tag conflation and short_name='V-335E' in M3D."
            )
            extra_metadata["investigation_notes"] = {
                "decision": "INVESTIGATE (M3C Decision 3)",
                "airport_stop_hits_across_254_trips": 0,
                "primary_record": "BMTC:2f6283bb6e81 (247 trips, fare_rules INR 20-70 matching Nov 2026 city Vajra, skips INR 35)",
                "secondary_record": "BMTC:9e549c347c7d (7 WB trips, identical 43-stop WB sequence, fare_rules INR 15-55 matching pre-Nov 2026 city Vajra incl. INR 35)",
                "conclusion": (
                    "Neither V-335E record serves Kempegowda International Airport (BLR) or charges KIA fares "
                    "(INR 200-425). The 'Vayu Vajra' tag likely reflects upstream Namma BMTC 2.0 AC fleet/tag "
                    "conflation (also seen on non-airport V-500A, V-500E, V-500K, V-600K, V-G-3). Retained as "
                    "'uncertain' pending official BMTC service/timetable confirmation."
                ),
            }
        elif label == "201":
            status = "identity_conflict_new_ids_proposed"
            conflict_note = (
                "M3C Decision 2 (NEW-ID approach): Existing bmtc_201_eastbound / bmtc_201_westbound "
                "('Banashankari to Indiranagar', 9 stops) MUST NOT be reassigned to unrelated GTFS routes. "
                "GTFS '201' (BMTC:7f03f3f2febc) is 'Dr BR Ambedkar Bus Terminal (Domlur) <-> Srinagara Bus Station' "
                "(different physical corridor, ~5.2 km endpoint error), while GTFS '201-G' (BMTC:8adac5a0c091) is "
                "'Banashankari Bus Station <-> Jeevanbheema Nagara' (partial overlap, ~2.2 km endpoint error). "
                "Neither GTFS route is equivalent to existing Banashankari <-> Indiranagar."
            )
            action = (
                "Preserve existing bmtc_201_* IDs marked 'unresolved_deprecated_pending_m3d'; use distinct "
                "proposed new IDs bmtc_gtfs_201_* (Domlur <-> Srinagara) and bmtc_gtfs_201g_* "
                "(Banashankari <-> Jeevanbheema Nagara) if approved for M3D import."
            )
            extra_metadata["legacy_identity_status"] = "unresolved_deprecated_pending_m3d"
            extra_metadata["proposed_new_route_ids"] = {
                c["gtfs_route_id"]: {
                    "route_short_name": c["route_short_name"],
                    "corridor": c["route_long_name"],
                    "proposed_ids": [d["proposed_cityflow_route_id"] for d in c["primary_directions"]],
                }
                for c in candidates_info
            }
            extra_metadata["additional_evidence_needed"] = (
                "Historical BMTC route-201 timetable/official stage chart or Namma BMTC 2.0 confirmation "
                "verifying whether any Banashankari <-> Indiranagar 100ft Road service still operates or "
                "whether the legacy seed merged/abbreviated 201-G."
            )
        else:  # 365
            status = "identity_match_partial_corridor_expand_stops"
            conflict_note = (
                "Existing bmtc_365_* contains only 3 stops (Majestic KBS -> Corporation -> Jayadeva Hospital, "
                "5.6 km gap). GTFS 365 is 'Bannerughatta National Park <-> Majestic KBS' (~43/40 stops, "
                "route_desc='Ordinary'). Note 365-J (Jigani APC Circle) is a distinct variant and must remain separate."
            )
            action = "Preserve bmtc_365_southbound/northbound IDs; expand full Bannerughatta corridor after M3D review."

        corridor_entry: Dict[str, Any] = {
            "corridor_label": label,
            "existing_routes": [
                {
                    "id": r["id"],
                    "short_name": r.get("short_name"),
                    "direction": r.get("direction"),
                    "name": r["name"],
                    "fare_tier": r["fare_tier"],
                    "stop_count": len(r["stops"]),
                    "stops": r["stops"],
                    "origin": bus_stops_by_id[r["stops"][0]]["name"],
                    "destination": bus_stops_by_id[r["stops"][-1]]["name"],
                    **(
                        {"legacy_status": "unresolved_deprecated_pending_m3d"}
                        if label == "201"
                        else {}
                    ),
                }
                for r in cf_routes
            ],
            "status": status,
            "conflict_note": conflict_note,
            "recommended_action": action,
            "gtfs_candidates": candidates_info,
        }
        corridor_entry.update(extra_metadata)
        corridors_out.append(corridor_entry)

    # Extract actual shapes ONLY for needed_shape_ids (no fabricated geometry)
    raw_shapes: Dict[str, List[Tuple[int, float, float]]] = defaultdict(list)
    if needed_shape_ids and "shapes.txt" in zf.namelist():
        for row in _read_csv_from_zip(zf, "shapes.txt"):
            sid = (row.get("shape_id") or "").strip()
            if sid not in needed_shape_ids:
                continue
            lat = parse_float(row.get("shape_pt_lat"))
            lon = parse_float(row.get("shape_pt_lon"))
            try:
                seq = int(row.get("shape_pt_sequence", ""))
            except ValueError:
                continue
            if lat is not None and lon is not None:
                raw_shapes[sid].append((seq, lat, lon))

    geometries_out: Dict[str, Any] = {}
    for sid in sorted(needed_shape_ids):
        pts = sorted(raw_shapes.get(sid, ()))
        if len(pts) < 2:
            geometries_out[sid] = {"geometry_status": "unavailable", "point_count": len(pts), "coordinates": []}
            continue
        coords = [[round(lon, 6), round(lat, 6)] for _, lat, lon in pts]
        geometries_out[sid] = {
            "geometry_status": "available",
            "original_point_count": len(coords),
            "exported_point_count": min(len(coords), MAX_SHAPE_PTS_EXPORT),
            "coordinates": _downsample_coords(coords),
        }

    return (
        {"corridors": corridors_out},
        {"source": SOURCE_REPO, "shapes": geometries_out},
    )


def compile_gtfs_snapshot(
    gtfs_zip_path: Path,
    network_json_path: Path,
    output_dir: Path,
    expected_sha256: Optional[str] = None,
    bounds: Tuple[float, float, float, float] = BENGALURU_BOUNDS,
    radius_m: float = 100.0,
    max_diameter_m: float = 120.0,
) -> Dict[str, Any]:
    """
    Compiles a BMTC GTFS ZIP archive into deterministic CityFlow candidate JSON files.
    Never modifies network_json_path.
    """
    if not gtfs_zip_path.exists():
        raise FileNotFoundError(f"GTFS archive not found: {gtfs_zip_path}")

    actual_sha256 = compute_sha256(gtfs_zip_path)
    if expected_sha256 and actual_sha256 != expected_sha256.lower():
        raise ValueError(
            f"GTFS archive SHA-256 mismatch: expected {expected_sha256.lower()}, got {actual_sha256}"
        )

    network_data = json.loads(network_json_path.read_text(encoding="utf-8"))
    rejections: Counter[str] = Counter()
    warnings: Counter[str] = Counter()

    with zipfile.ZipFile(gtfs_zip_path, "r") as zf:
        names = set(zf.namelist())
        for req in ("routes.txt", "stops.txt", "trips.txt", "stop_times.txt"):
            if req not in names:
                raise ValueError(f"GTFS archive missing required file: {req}")

        # 0. feed_info.txt (optional)
        feed_info: Dict[str, str] = {}
        if "feed_info.txt" in names:
            for row in _read_csv_from_zip(zf, "feed_info.txt"):
                feed_info = dict(row)
                break

        # 1. Parse & validate stops.txt
        raw_gtfs_stops: List[GtfsStop] = []
        raw_stop_count = 0
        for row in _read_csv_from_zip(zf, "stops.txt"):
            raw_stop_count += 1
            lat = parse_float(row.get("stop_lat"))
            lon = parse_float(row.get("stop_lon"))
            raw_gtfs_stops.append(
                GtfsStop(
                    stop_id=(row.get("stop_id") or "").strip(),
                    name=(row.get("stop_name") or "").strip(),
                    lat=lat if lat is not None else float("nan"),
                    lon=lon if lon is not None else float("nan"),
                )
            )

        clusters, rejected_stops = cluster_gtfs_stops_with_report(
            raw_gtfs_stops,
            radius_m=radius_m,
            max_diameter_m=max_diameter_m,
            bounds=bounds,
        )
        for rs in rejected_stops:
            rejections[f"stop:{rs.reason}"] += 1

        accepted_stops: Dict[str, Dict[str, Any]] = {}
        rejected_stop_ids = {rs.stop_id for rs in rejected_stops if rs.stop_id and rs.reason != "duplicate_stop_id"}
        for s in raw_gtfs_stops:
            if not s.stop_id or s.stop_id in rejected_stop_ids or s.stop_id in accepted_stops:
                continue
            accepted_stops[s.stop_id] = {
                "stop_id": s.stop_id,
                "name": s.name,
                "lat": s.lat,
                "lon": s.lon,
            }

        # 2. Parse & validate routes.txt
        routes: Dict[str, Dict[str, Any]] = {}
        raw_route_count = 0
        tier_counts: Counter[str] = Counter()
        for row in _read_csv_from_zip(zf, "routes.txt"):
            raw_route_count += 1
            rid = (row.get("route_id") or "").strip()
            if not rid:
                rejections["route:missing_route_id"] += 1
                continue
            if rid in routes:
                rejections["route:duplicate_route_id"] += 1
                continue
            tier, conf, reason = classify_fare_tier(row.get("route_desc", ""))
            tier_counts[tier] += 1
            routes[rid] = {
                "route_id": rid,
                "agency_id": (row.get("agency_id") or "").strip(),
                "route_short_name": (row.get("route_short_name") or "").strip(),
                "normalized_short_name": normalize_public_route_number(row.get("route_short_name", "")),
                "route_long_name": (row.get("route_long_name") or "").strip(),
                "route_desc": (row.get("route_desc") or "").strip(),
                "fare_tier": tier,
                "fare_tier_confidence": conf,
                "fare_tier_reason": reason,
            }

        # 3. Collect valid shape_ids (without loading all points into memory)
        valid_shape_ids: set[str] = set()
        raw_shape_point_count = 0
        shape_point_counts: Counter[str] = Counter()
        if "shapes.txt" in names:
            for row in _read_csv_from_zip(zf, "shapes.txt"):
                raw_shape_point_count += 1
                sid = (row.get("shape_id") or "").strip()
                lat = parse_float(row.get("shape_pt_lat"))
                lon = parse_float(row.get("shape_pt_lon"))
                if sid and lat is not None and lon is not None:
                    shape_point_counts[sid] += 1
            valid_shape_ids = {sid for sid, cnt in shape_point_counts.items() if cnt >= 2}

        # 4. Parse & validate trips.txt
        trips: Dict[str, Dict[str, Any]] = {}
        raw_trip_count = 0
        for row in _read_csv_from_zip(zf, "trips.txt"):
            raw_trip_count += 1
            tid = (row.get("trip_id") or "").strip()
            rid = (row.get("route_id") or "").strip()
            if not tid:
                rejections["trip:missing_trip_id"] += 1
                continue
            if tid in trips:
                rejections["trip:duplicate_trip_id"] += 1
                continue
            if rid not in routes:
                rejections["trip:fk_missing_route"] += 1
                continue
            shid = (row.get("shape_id") or "").strip()
            if shid and shid not in valid_shape_ids:
                warnings["trip:missing_or_invalid_shape"] += 1
                shid_clean: Optional[str] = None
            else:
                shid_clean = shid or None
            raw_dir = (row.get("direction_id") or "").strip()
            trips[tid] = {
                "trip_id": tid,
                "route_id": rid,
                "direction_id": raw_dir if raw_dir in ("0", "1") else "",
                "headsign": (row.get("trip_headsign") or "").strip(),
                "shape_id": shid_clean,
            }

        # 5. Stream stop_times.txt and group rows by trip_id
        # Store compact tuples (stop_seq, stop_id, arr_sec, dep_sec)
        trip_stoptimes: Dict[str, List[Tuple[int, str, Optional[int], Optional[int]]]] = defaultdict(list)
        raw_stoptime_count = 0
        for row in _read_csv_from_zip(zf, "stop_times.txt"):
            raw_stoptime_count += 1
            tid = (row.get("trip_id") or "").strip()
            if tid not in trips:
                rejections["stop_time:fk_missing_trip"] += 1
                continue
            sid = (row.get("stop_id") or "").strip()
            if sid not in accepted_stops:
                rejections["stop_time:fk_missing_stop"] += 1
                continue
            try:
                seq = int((row.get("stop_sequence") or "").strip())
            except ValueError:
                rejections["stop_time:invalid_sequence"] += 1
                continue
            arr = parse_gtfs_time_sec(row.get("arrival_time", ""))
            dep = parse_gtfs_time_sec(row.get("departure_time", ""))
            trip_stoptimes[tid].append((seq, sid, arr, dep))

        # 6. Validate trip sequences & group into deterministic route-direction patterns
        # key: (route_id, direction_id, tuple(stop_ids))
        pattern_acc: Dict[Tuple[str, str, Tuple[str, ...]], Dict[str, Any]] = {}
        accepted_trip_count = 0

        for tid in sorted(trips):
            t = trips[tid]
            rows = trip_stoptimes.get(tid, ())
            if len(rows) < 2:
                rejections["trip:fewer_than_2_stops"] += 1
                continue

            rows_sorted = sorted(rows, key=lambda r: r[0])
            seqs = [r[0] for r in rows_sorted]
            if len(set(seqs)) != len(seqs):
                rejections["trip:duplicate_stop_sequence"] += 1
                continue

            stop_ids = tuple(r[1] for r in rows_sorted)

            seg_durs: List[Optional[int]] = []
            seg_speed_warns = 0
            bad_time = False
            for i in range(len(rows_sorted) - 1):
                _, s1_id, arr1, dep1 = rows_sorted[i]
                _, s2_id, arr2, dep2 = rows_sorted[i + 1]
                t_start = dep1 if dep1 is not None else arr1
                t_end = arr2 if arr2 is not None else dep2
                if t_start is None or t_end is None:
                    seg_durs.append(None)
                    continue
                dur = t_end - t_start
                if dur < 0:
                    bad_time = True
                    break
                seg_durs.append(dur)
                if dur > 0:
                    p1, p2 = accepted_stops[s1_id], accepted_stops[s2_id]
                    dist_m = haversine_m(p1["lat"], p1["lon"], p2["lat"], p2["lon"])
                    kmh = (dist_m / 1000.0) / (dur / 3600.0)
                    if kmh < MIN_VALID_SPEED_KMH or kmh > MAX_VALID_SPEED_KMH:
                        seg_speed_warns += 1
                elif haversine_m(
                    accepted_stops[s1_id]["lat"], accepted_stops[s1_id]["lon"],
                    accepted_stops[s2_id]["lat"], accepted_stops[s2_id]["lon"],
                ) > 100.0:
                    seg_speed_warns += 1

            if bad_time:
                rejections["trip:negative_segment_duration"] += 1
                continue

            if len(rows_sorted) < SHORT_TRIP_THRESHOLD:
                warnings["trip:fewer_than_5_stops"] += 1
            if len(set(stop_ids)) != len(stop_ids):
                warnings["trip:loop_or_repeated_stop"] += 1
            if seg_speed_warns > 0:
                warnings["trip:implausible_segment_speed"] += 1

            accepted_trip_count += 1
            key = (t["route_id"], t["direction_id"], stop_ids)
            acc = pattern_acc.get(key)
            if acc is None:
                pattern_acc[key] = {
                    "route_id": t["route_id"],
                    "gtfs_direction_id": t["direction_id"],
                    "headsign": t["headsign"],
                    "stop_ids": stop_ids,
                    "shape_ids": Counter(),
                    "trip_count": 0,
                    "representative_trip_id": tid,
                    "seg_durs": [[] for _ in range(len(stop_ids) - 1)],
                    "speed_warning_count": 0,
                    "short_trip": len(stop_ids) < SHORT_TRIP_THRESHOLD,
                    "has_repeated_stop": len(set(stop_ids)) != len(stop_ids),
                }
                acc = pattern_acc[key]
            acc["trip_count"] += 1
            if t["shape_id"]:
                acc["shape_ids"][t["shape_id"]] += 1
            acc["speed_warning_count"] += seg_speed_warns
            for i, dval in enumerate(seg_durs):
                if dval is not None:
                    acc["seg_durs"][i].append(dval)

        # Build sorted route-direction pattern records
        patterns_by_route: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        all_patterns_summary: List[Dict[str, Any]] = []
        for key in sorted(pattern_acc, key=lambda k: (k[0], k[1], -pattern_acc[k]["trip_count"], k[2])):
            acc = pattern_acc[key]
            stop_ids = acc["stop_ids"]
            p_start = accepted_stops[stop_ids[0]]
            p_end = accepted_stops[stop_ids[-1]]
            cardinal = normalize_direction_from_endpoints(
                p_start["lat"], p_start["lon"], p_end["lat"], p_end["lon"]
            )
            len_hav = 0.0
            for i in range(len(stop_ids) - 1):
                u, v = accepted_stops[stop_ids[i]], accepted_stops[stop_ids[i + 1]]
                len_hav += haversine_m(u["lat"], u["lon"], v["lat"], v["lon"])

            shape_id: Optional[str] = None
            if acc["shape_ids"]:
                # Deterministic tie-break: highest count, then lexicographically smallest shape_id
                shape_id = sorted(acc["shape_ids"].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]

            med_durs = [
                int(round(statistics.median(vals))) if vals else None
                for vals in acc["seg_durs"]
            ]
            r = routes[acc["route_id"]]
            pat_rec = {
                "gtfs_route_id": acc["route_id"],
                "route_short_name": r["route_short_name"],
                "normalized_short_name": r["normalized_short_name"],
                "gtfs_direction_id": acc["gtfs_direction_id"],
                "direction": cardinal,
                "headsign": acc["headsign"],
                "fare_tier": r["fare_tier"],
                "fare_tier_confidence": r["fare_tier_confidence"],
                "trip_count": acc["trip_count"],
                "representative_trip_id": acc["representative_trip_id"],
                "stop_ids": list(stop_ids),
                "stop_count": len(stop_ids),
                "length_haversine_m": round(len_hav, 1),
                "shape_id": shape_id,
                "geometry_status": "available" if shape_id else "unavailable",
                "median_segment_duration_sec": med_durs,
                "speed_warning_count": acc["speed_warning_count"],
                "short_trip": acc["short_trip"],
                "has_repeated_stop": acc["has_repeated_stop"],
            }
            patterns_by_route[acc["route_id"]].append(pat_rec)

        for rid in sorted(patterns_by_route):
            pats = patterns_by_route[rid]
            max_trips_dir: Dict[str, int] = defaultdict(int)
            for p in pats:
                did = p["gtfs_direction_id"]
                max_trips_dir[did] = max(max_trips_dir[did], p["trip_count"])
            for idx, p in enumerate(pats):
                is_primary = p["trip_count"] == max_trips_dir[p["gtfs_direction_id"]]
                all_patterns_summary.append({
                    "pattern_id": f"{rid}_d{p['gtfs_direction_id'] or 'u'}_v{idx}",
                    "gtfs_route_id": p["gtfs_route_id"],
                    "route_short_name": p["route_short_name"],
                    "normalized_short_name": p["normalized_short_name"],
                    "gtfs_direction_id": p["gtfs_direction_id"],
                    "direction": p["direction"],
                    "headsign": p["headsign"],
                    "fare_tier": p["fare_tier"],
                    "fare_tier_confidence": p["fare_tier_confidence"],
                    "trip_count": p["trip_count"],
                    "is_primary_in_direction": is_primary,
                    "stop_count": p["stop_count"],
                    "first_stop_id": p["stop_ids"][0],
                    "last_stop_id": p["stop_ids"][-1],
                    "length_haversine_m": p["length_haversine_m"],
                    "shape_id": p["shape_id"],
                    "geometry_status": p["geometry_status"],
                    "speed_warning_count": p["speed_warning_count"],
                    "short_trip": p["short_trip"],
                    "has_repeated_stop": p["has_repeated_stop"],
                })

        # 7. Existing corridor audit & proposed updates + real shape geometry export
        corridor_proposals, candidate_geometries = _compile_existing_corridor_proposals(
            network_data, routes, accepted_stops, patterns_by_route, zf
        )

    # 8. Write deterministic JSON outputs (sort_keys=True not used where human order helps,
    #    every list/dict is already deterministically ordered).
    output_dir.mkdir(parents=True, exist_ok=True)
    cluster_summary = summarize_clusters(clusters)

    manifest = {
        "schema_version": "m3c-1.0",
        "source": {
            "repository": SOURCE_REPO,
            "feed_version": feed_info.get("feed_version", "unknown"),
            "feed_start_date": feed_info.get("feed_start_date", "unknown"),
            "feed_end_date": feed_info.get("feed_end_date", "unknown"),
            "archive_sha256": actual_sha256,
            "license": SOURCE_LICENSE,
            "license_url": ODBL_URL,
            "attribution": (
                "Derived from Vonter/bmtc-gtfs (ODbL-1.0), referencing Namma BMTC / "
                "OpenStreetMap data. NOT official BMTC verified data unless separately confirmed."
            ),
            "share_alike_note": (
                "Any publicly distributed Derivative Database produced from Vonter/bmtc-gtfs "
                "must be released under ODbL-1.0 (or compatible license) with documented changes."
            ),
        },
        "clustering_params": {
            "radius_m": radius_m,
            "max_diameter_m": max_diameter_m,
            "min_name_similarity": 0.65,
            "bay_merge_m": 40.0,
        },
        "counts": {
            "raw_stops": raw_stop_count,
            "accepted_stops": len(accepted_stops),
            "rejected_stops": len(rejected_stops),
            "raw_routes": raw_route_count,
            "accepted_routes": len(routes),
            "raw_trips": raw_trip_count,
            "accepted_trips": accepted_trip_count,
            "rejected_trips": raw_trip_count - accepted_trip_count,
            "raw_stop_times": raw_stoptime_count,
            "raw_shape_points": raw_shape_point_count,
            "valid_shapes": len(valid_shape_ids),
            "compiled_route_direction_patterns": len(all_patterns_summary),
            "routes_with_patterns": len(patterns_by_route),
            "patterns_with_geometry": sum(1 for p in all_patterns_summary if p["geometry_status"] == "available"),
            "patterns_without_geometry": sum(1 for p in all_patterns_summary if p["geometry_status"] == "unavailable"),
        },
        "fare_tier_counts": dict(sorted(tier_counts.items())),
        "cluster_summary": dict(sorted(cluster_summary.items())),
        "rejections": dict(sorted(rejections.items())),
        "warnings": dict(sorted(warnings.items())),
        "artifacts": {
            "tracked": [
                "manifest.json",
                "stops_report.json",
                "existing_corridor_proposals.json",
                "candidate_geometries.json",
            ],
            "excluded_from_git": ["route_patterns_summary.json"],
            "regeneration_note": (
                "route_patterns_summary.json (~6.4 MB) is gitignored but deterministically "
                "regenerated by running backend/scripts/bmtc_gtfs_compiler.py on the verified archive."
            ),
        },
        "canonical_network_modified": False,
    }

    stops_report = {
        "cluster_summary": dict(sorted(cluster_summary.items())),
        "max_cluster_diameter_m": max((c.max_spread_m for c in clusters), default=0.0),
        "rejected_stops_count": len(rejected_stops),
        "rejected_stops": [
            {
                "stop_id": r.stop_id,
                "name": r.name,
                "reason": r.reason,
                "raw_lat": None if isinstance(r.raw_lat, float) and not math.isfinite(r.raw_lat) else r.raw_lat,
                "raw_lon": None if isinstance(r.raw_lon, float) and not math.isfinite(r.raw_lon) else r.raw_lon,
            }
            for r in rejected_stops
        ],
        "manual_review_clusters_top50": [
            {
                "canonical_name": c.canonical_name,
                "normalized_name": c.normalized_name,
                "lat": c.lat,
                "lon": c.lon,
                "stop_count": len(c.gtfs_stop_ids),
                "max_spread_m": c.max_spread_m,
                "bay_tags": list(c.bay_tags),
                "gtfs_stop_ids": list(c.gtfs_stop_ids),
                "rationale": c.rationale,
            }
            for c in sorted(
                (c for c in clusters if c.needs_manual_review),
                key=lambda c: (-len(c.gtfs_stop_ids), -c.max_spread_m, c.normalized_name, c.gtfs_stop_ids),
            )[:50]
        ],
    }

    route_patterns_doc = {
        "source_feed_version": feed_info.get("feed_version", "unknown"),
        "total_patterns": len(all_patterns_summary),
        "patterns": all_patterns_summary,
    }

    def _dump(filename: str, payload: Dict[str, Any]) -> None:
        out_path = output_dir / filename
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    _dump("manifest.json", manifest)
    _dump("stops_report.json", stops_report)
    _dump("route_patterns_summary.json", route_patterns_doc)
    _dump("existing_corridor_proposals.json", corridor_proposals)
    _dump("candidate_geometries.json", candidate_geometries)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Compile BMTC GTFS snapshot into deterministic M3C candidates.")
    parser.add_argument("--gtfs-zip", type=Path, required=True)
    parser.add_argument("--expected-sha256", type=str, default=None)
    parser.add_argument("--network-json", type=Path, default=Path("data/bengaluru/network.json"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/bengaluru/gtfs_compiled"))
    args = parser.parse_args()

    manifest = compile_gtfs_snapshot(
        gtfs_zip_path=args.gtfs_zip,
        network_json_path=args.network_json,
        output_dir=args.output_dir,
        expected_sha256=args.expected_sha256,
    )
    print(json.dumps(manifest["counts"], indent=2))
    print("Fare tiers:", json.dumps(manifest["fare_tier_counts"]))
    print("Rejections:", json.dumps(manifest["rejections"]))
    print("Warnings:", json.dumps(manifest["warnings"]))
    print("Cluster summary:", json.dumps(manifest["cluster_summary"]))


if __name__ == "__main__":
    main()
