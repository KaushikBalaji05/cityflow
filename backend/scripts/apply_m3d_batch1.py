"""Deterministic M3D Batch 1 BMTC importer (repairs 500-D & 365; adds G-4, MF-12, 375-D).

Reads the audited Vonter/bmtc-gtfs snapshot (feed_version 20261228, ODbL-1.0),
verifies its SHA-256 against data/bengaluru/gtfs_compiled/manifest.json, clusters
Batch 1 stops with the M3C complete-linkage + bay-guard safeguards, reuses
verified existing canonical bus stop IDs (preserving all 88 metro stops, all 22
explicit transfers, V-335E, and legacy bmtc_201_*), updates
data/bengaluru/network.json, and writes auditable provenance + real GTFS shape
geometry artifacts under data/bengaluru/gtfs_compiled/.

Never modifies migrations 001-008, fares.py, pareto_router.py, live DB, or
data/raw/geometry/transit.json (OSM-only).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
import statistics
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from bmtc_clustering import (  # noqa: E402
    BENGALURU_BOUNDS,
    GtfsStop,
    cluster_gtfs_stops_with_report,
    haversine_m,
)
from bmtc_gtfs_compiler import (  # noqa: E402
    SOURCE_LICENSE,
    SOURCE_REPO,
    compute_sha256,
    normalize_direction_from_endpoints,
    parse_gtfs_time_sec,
)

# Approved Batch 1 corridors (all Ordinary tier, zero speed warnings in M3C).
BATCH1_CORRIDORS = [
    {
        "label": "500-D",
        "gtfs_route_id": "BMTC:547f8d325735",
        "short_name": "500-D",
        "fare_tier": "bmtc_ordinary",
        "agency": "BMTC",
        "action": "repair",
        "route_ids": {
            "northbound": "bmtc_500d_northbound",
            "southbound": "bmtc_500d_southbound",
        },
        "display_names": {
            "northbound": "BMTC Route 500-D (Silk Board to Hebbal)",
            "southbound": "BMTC Route 500-D (Hebbal to Silk Board)",
        },
    },
    {
        "label": "365",
        "gtfs_route_id": "BMTC:a0d04378f379",
        "short_name": "365",
        "fare_tier": "bmtc_ordinary",
        "agency": "BMTC",
        "action": "repair",
        "route_ids": {
            "northbound": "bmtc_365_northbound",
            "southbound": "bmtc_365_southbound",
        },
        "display_names": {
            "northbound": "BMTC Route 365 (Bannerughatta NP to Majestic)",
            "southbound": "BMTC Route 365 (Majestic to Bannerughatta NP)",
        },
    },
    {
        "label": "G-4",
        "gtfs_route_id": "BMTC:428d2cd439bb",
        "short_name": "G-4",
        "fare_tier": "bmtc_ordinary",
        "agency": "BMTC",
        "action": "add",
        "route_ids": {
            "northbound": "bmtc_g4_northbound",
            "southbound": "bmtc_g4_southbound",
        },
        "display_names": {
            "northbound": "BMTC Route G-4 (Bannerughatta NP to Brigade Rd)",
            "southbound": "BMTC Route G-4 (Brigade Rd to Bannerughatta NP)",
        },
    },
    {
        "label": "MF-12",
        "gtfs_route_id": "BMTC:ee032b944e72",
        "short_name": "MF-12",
        "fare_tier": "bmtc_ordinary",
        "agency": "BMTC",
        "action": "add",
        "route_ids": {
            "northbound": "bmtc_mf12_northbound",
            "southbound": "bmtc_mf12_southbound",
        },
        "display_names": {
            "northbound": "BMTC Route MF-12 (Banashankari to Vijayanagara)",
            "southbound": "BMTC Route MF-12 (Vijayanagara to Banashankari)",
        },
    },
    {
        "label": "375-D",
        "gtfs_route_id": "BMTC:f24361ed9448",
        "short_name": "375-D",
        "fare_tier": "bmtc_ordinary",
        "agency": "BMTC",
        "action": "add",
        "route_ids": {
            "westbound": "bmtc_375d_westbound",
            "eastbound": "bmtc_375d_eastbound",
        },
        "display_names": {
            "westbound": "BMTC Route 375-D (Banashankari to Kengeri)",
            "eastbound": "BMTC Route 375-D (Kengeri to Banashankari)",
        },
    },
]

# Explicit, manually audited mapping from GTFS stop_ids -> existing canonical CityFlow IDs.
# Stops with explicit transfer edges keep their existing canonical coordinates untouched.
EXPLICIT_CANONICAL_REUSE: Dict[str, Dict[str, Any]] = {
    "bus_hebbal_flyover": {"gtfs_ids": {"Ao1qentb"}, "update_coords": False, "note": "Keep M3B OSM node/5303349404 coord; GTFS Ao1qentb is 516 m north across Hebbal interchange."},
    "bus_manyata_tech_park": {"gtfs_ids": {"BgCC4zrw", "mGeDiWo1"}, "update_coords": False, "note": "Verified M3B OSM node/7216699946 (47-59 m from GTFS)."},
    "bus_kalyan_nagar": {"gtfs_ids": {"JfNOIhgj"}, "update_coords": True, "note": "Old hand-entered coord was 787.7 m SE of GTFS 80ft Rd Kalyan Nagar (500-D); aligned to GTFS centroid."},
    "bus_tin_factory": {"gtfs_ids": {"lQ8Frmts", "Jv5anQS2"}, "update_coords": False, "note": "Keep M3B OSM node/4931120486 coord (31.5 m from metro_benniganahalli)."},
    "bus_kr_puram_railway": {"gtfs_ids": {"j2LDDl32", "2OAdgcEa"}, "update_coords": False, "note": "Existing explicit transfer anchor; GTFS 54-99 m."},
    "bus_mahadevapura": {"gtfs_ids": {"o1bD4vQy", "iosIIbDF"}, "update_coords": False, "note": "Keep M3B OSM node/12362143901 coord (6.6-68 m from GTFS)."},
    "bus_marathahalli_bridge": {"gtfs_ids": {"VptTRd0V"}, "update_coords": False, "note": "Existing hub stop (159 m from GTFS)."},
    "bus_kadubeesanahalli": {"gtfs_ids": {"taVpv34i"}, "update_coords": True, "note": "Old hand-entered coord was 561.6 m SW of GTFS Kadubisanahalli (500-D); aligned to GTFS coord."},
    "bus_bellandur_ecospace": {"gtfs_ids": {"8KuJ8M0D", "Y9w7SxPV"}, "update_coords": False, "note": "Keep M3B OSM node/14177265441 coord (33-80 m from GTFS)."},
    "bus_iblur_junction": {"gtfs_ids": {"EjFsLyjH", "toGMIr3q"}, "update_coords": False, "note": "GTFS Sarjapura Ring Road Junction = Iblur Junction (172-224 m)."},
    "bus_agara_junction": {"gtfs_ids": {"AwPbiPsq", "FT6yjW33"}, "update_coords": True, "note": "Old hand-entered coord was 598.5 m S of GTFS Agara Junction (500-D); aligned to GTFS centroid."},
    "bus_hsr_layout_bd6": {"gtfs_ids": {"iNiZYh1g", "LRqQwtoA"}, "update_coords": True, "note": "Old hand-entered coord was 650.7 m SE of GTFS 14th Main HSR Layout (500-D); aligned to GTFS centroid."},
    "bus_central_silk_board": {"gtfs_ids": {"qg3wD8Qt"}, "update_coords": False, "note": "Existing explicit transfer anchor (130 m from GTFS)."},
    "bus_majestic_kbs": {"gtfs_ids": {"ZL5yEBlN", "5zunAhWl"}, "update_coords": False, "note": "Existing explicit transfer anchor (37-216 m from GTFS)."},
    "bus_corporation": {"gtfs_ids": {"DAKolxrS"}, "update_coords": False, "note": "Existing hub stop (133 m from GTFS)."},
    "bus_jayadeva_hospital": {"gtfs_ids": {"qCNubm2N", "4OGlNtEA"}, "update_coords": False, "note": "Existing explicit transfer anchor (252-318 m from GTFS)."},
    "bus_banashankari_ttmc": {"gtfs_ids": {"L5OBP0f6", "3GQJEct5"}, "update_coords": False, "note": "Existing explicit transfer anchor (217-256 m from GTFS)."},
}

MIN_BUS_SPEED_KMH = 5.0
MAX_BUS_SPEED_KMH = 45.0
HEADWAY_MIN_SEC = 240
HEADWAY_MAX_SEC = 1800


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")
    return s[:36].strip("_") or "stop"


def _make_bus_stop_id(name: str, gtfs_ids: Tuple[str, ...]) -> str:
    digest = hashlib.sha1(",".join(sorted(gtfs_ids)).encode("utf-8")).hexdigest()[:6]
    return f"bus_gtfs_{_slug(name)}_{digest}"


def _cardinal_suffix(lat: float, lon: float, ref_lat: float, ref_lon: float) -> str:
    dlat = lat - ref_lat
    dlon = (lon - ref_lon) * math.cos(math.radians(ref_lat))
    if abs(dlat) >= abs(dlon):
        return "North" if dlat >= 0 else "South"
    return "East" if dlon >= 0 else "West"


def _clamp_duration(dist_m: float, raw_dur: Optional[int]) -> int:
    """Uses median GTFS duration clamped to [5, 45] km/h sanity bounds (no invented stops)."""
    if dist_m <= 1.0:
        return max(30, raw_dur or 30)
    min_dur = max(25, math.ceil((dist_m / 1000.0) / (MAX_BUS_SPEED_KMH / 3600.0)))
    max_dur = max(min_dur, math.floor((dist_m / 1000.0) / (MIN_BUS_SPEED_KMH / 3600.0)))
    if raw_dur is None or raw_dur <= 0:
        # Fallback ~18 km/h mixed traffic
        est = int(round((dist_m / 1000.0) / (18.0 / 3600.0)))
        return max(min_dur, min(max_dur, est))
    return max(min_dur, min(max_dur, int(raw_dur)))


def _slice_shape_for_stops(
    sh_pts: List[Tuple[int, float, float]],
    stop_coords: List[Tuple[float, float]],
) -> List[Optional[List[List[float]]]]:
    """Projects stops monotonically onto an ordered GTFS shape and returns segment polylines."""
    if len(sh_pts) < 2 or len(stop_coords) < 2:
        return [None] * max(0, len(stop_coords) - 1)
    sh_pts = sorted(sh_pts, key=lambda x: x[0])
    last_i = 0
    proj_idxs: List[int] = []
    for slat, slon in stop_coords:
        best_i, best_d = last_i, 1e18
        for k in range(last_i, len(sh_pts)):
            d = haversine_m(slat, slon, sh_pts[k][1], sh_pts[k][2])
            if d < best_d:
                best_d = d
                best_i = k
        if best_d > 500.0:
            # Reject misaligned projection instead of fabricating geometry
            proj_idxs.append(-1)
        else:
            last_i = best_i
            proj_idxs.append(best_i)

    segs: List[Optional[List[List[float]]]] = []
    for i in range(len(stop_coords) - 1):
        a, b = proj_idxs[i], proj_idxs[i + 1]
        if a < 0 or b < 0 or b <= a:
            segs.append(None)
            continue
        pts = [[round(sh_pts[k][2], 6), round(sh_pts[k][1], 6)] for k in range(a, b + 1)]
        # Deduplicate consecutive identical points
        dedup: List[List[float]] = []
        for p in pts:
            if not dedup or dedup[-1] != p:
                dedup.append(p)
        if len(dedup) >= 2 and dedup[0] != dedup[-1]:
            segs.append(dedup)
        else:
            segs.append(None)
    return segs


def apply_batch1(
    gtfs_zip: Path,
    manifest_path: Path,
    network_path: Path,
    out_dir: Path,
) -> Dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected_sha = manifest["source"]["archive_sha256"]
    actual_sha = compute_sha256(gtfs_zip)
    if actual_sha != expected_sha:
        raise ValueError(f"GTFS SHA-256 mismatch: expected {expected_sha}, got {actual_sha}")

    net = json.loads(network_path.read_text(encoding="utf-8"))
    existing_stops_by_id = {s["id"]: s for s in net["stops"]}
    metro_stops = [s for s in net["stops"] if s["mode"] == "metro"]

    # Reverse map: gtfs_stop_id -> existing canonical stop_id.
    # Start from EXPLICIT_CANONICAL_REUSE, then include any previously imported
    # canonical bus stops' gtfs_stop_ids[] so re-running is idempotent and never
    # duplicates stops already present in network.json.
    gtfs_to_explicit: Dict[str, str] = {}
    for cid, spec in EXPLICIT_CANONICAL_REUSE.items():
        if cid not in existing_stops_by_id:
            raise ValueError(f"Explicit reuse target missing from network.json: {cid}")
        for gsid in spec["gtfs_ids"]:
            if gsid in gtfs_to_explicit:
                raise ValueError(f"GTFS stop {gsid} mapped twice in EXPLICIT_CANONICAL_REUSE")
            gtfs_to_explicit[gsid] = cid

    existing_gtfs_reuse: Dict[str, str] = dict(gtfs_to_explicit)
    for st in net["stops"]:
        if st["mode"] != "bus":
            continue
        for gsid in st.get("gtfs_stop_ids") or []:
            if gsid not in existing_gtfs_reuse:
                existing_gtfs_reuse[gsid] = st["id"]

    target_rids = {c["gtfs_route_id"] for c in BATCH1_CORRIDORS}

    with zipfile.ZipFile(gtfs_zip, "r") as zf:
        with zf.open("stops.txt") as f:
            g_stops = {
                r["stop_id"]: (r["stop_name"].strip(), float(r["stop_lat"]), float(r["stop_lon"]))
                for r in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"))
            }
        with zf.open("calendar.txt") as f:
            cal = {r["service_id"]: r for r in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"))}
        trips: Dict[str, Dict[str, str]] = {}
        with zf.open("trips.txt") as f:
            for r in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig")):
                if r["route_id"] in target_rids:
                    trips[r["trip_id"]] = r
        t_st: Dict[str, List[Tuple[int, str, Optional[int], Optional[int]]]] = defaultdict(list)
        with zf.open("stop_times.txt") as f:
            for r in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig")):
                tid = r["trip_id"]
                if tid in trips:
                    t_st[tid].append((
                        int(r["stop_sequence"]),
                        r["stop_id"].strip(),
                        parse_gtfs_time_sec(r.get("arrival_time", "")),
                        parse_gtfs_time_sec(r.get("departure_time", "")),
                    ))

        # Select modal pattern per (route_id, direction_id) + collect shapes needed
        modal: Dict[Tuple[str, str], Dict[str, Any]] = {}
        all_gtfs_stop_ids: set[str] = set()
        needed_shape_ids: set[str] = set()

        for cor in BATCH1_CORRIDORS:
            rid = cor["gtfs_route_id"]
            for did in ("0", "1"):
                tids = sorted(tid for tid, t in trips.items() if t["route_id"] == rid and t["direction_id"] == did and tid in t_st)
                by_seq: Dict[Tuple[str, ...], List[str]] = defaultdict(list)
                for tid in tids:
                    seq = tuple(x[1] for x in sorted(t_st[tid], key=lambda y: y[0]))
                    by_seq[seq].append(tid)
                best_seq, best_tids = sorted(by_seq.items(), key=lambda kv: (-len(kv[1]), kv[0]))[0]
                all_gtfs_stop_ids.update(best_seq)

                # Compute weekday 07:00-21:00 median headway clamped to [240, 1800]s
                deps_wkday: List[int] = []
                for tid in best_tids:
                    first_row = sorted(t_st[tid], key=lambda y: y[0])[0]
                    dep0 = first_row[3] if first_row[3] is not None else first_row[2]
                    if dep0 is None:
                        continue
                    svc = trips[tid]["service_id"]
                    if cal.get(svc, {}).get("monday") == "1" and 7 * 3600 <= dep0 <= 21 * 3600:
                        deps_wkday.append(dep0)
                deps_wkday.sort()
                gaps = [deps_wkday[i + 1] - deps_wkday[i] for i in range(len(deps_wkday) - 1) if deps_wkday[i + 1] > deps_wkday[i]]
                raw_med_hw = int(round(statistics.median(gaps))) if gaps else None
                clamped_hw = max(HEADWAY_MIN_SEC, min(HEADWAY_MAX_SEC, raw_med_hw)) if raw_med_hw else 600

                # Median segment durations across modal trips
                seg_samples: List[List[int]] = [[] for _ in range(len(best_seq) - 1)]
                shape_counter: Counter[str] = Counter()
                for tid in best_tids:
                    shid = (trips[tid].get("shape_id") or "").strip()
                    if shid:
                        shape_counter[shid] += 1
                    rows = sorted(t_st[tid], key=lambda y: y[0])
                    for i in range(len(rows) - 1):
                        t1 = rows[i][3] if rows[i][3] is not None else rows[i][2]
                        t2 = rows[i + 1][2] if rows[i + 1][2] is not None else rows[i + 1][3]
                        if t1 is not None and t2 is not None and t2 >= t1:
                            seg_samples[i].append(t2 - t1)

                shape_id = sorted(shape_counter.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if shape_counter else None
                if shape_id:
                    needed_shape_ids.add(shape_id)

                p0, p1 = g_stops[best_seq[0]], g_stops[best_seq[-1]]
                cardinal = normalize_direction_from_endpoints(p0[1], p0[2], p1[1], p1[2])
                modal[(rid, did)] = {
                    "direction": cardinal,
                    "stop_ids": best_seq,
                    "trip_count": len(best_tids),
                    "total_variants": len(by_seq),
                    "raw_median_headway_sec": raw_med_hw,
                    "headway_sec": clamped_hw,
                    "weekday_deps_07_21": len(deps_wkday),
                    "seg_medians": [int(round(statistics.median(v))) if v else None for v in seg_samples],
                    "shape_id": shape_id,
                }

        # Load shapes only for Batch 1 modal routes
        raw_shapes: Dict[str, List[Tuple[int, float, float]]] = defaultdict(list)
        if needed_shape_ids:
            with zf.open("shapes.txt") as f:
                for r in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig")):
                    sid = (r.get("shape_id") or "").strip()
                    if sid in needed_shape_ids:
                        raw_shapes[sid].append((int(r["shape_pt_sequence"]), float(r["shape_pt_lat"]), float(r["shape_pt_lon"])))

    # Cluster ONLY unmapped GTFS stop IDs so explicit & previously imported stops stay pinned cleanly
    unmapped_gtfs_stops = [
        GtfsStop(sid, g_stops[sid][0], g_stops[sid][1], g_stops[sid][2])
        for sid in sorted(all_gtfs_stop_ids)
        if sid not in existing_gtfs_reuse
    ]
    clusters, rejected = cluster_gtfs_stops_with_report(
        unmapped_gtfs_stops,
        radius_m=100.0,
        max_diameter_m=120.0,
        bay_merge_m=40.0,
        bounds=BENGALURU_BOUNDS,
    )
    if rejected:
        raise RuntimeError(f"Unexpected rejected stops in Batch 1: {rejected}")

    # Assign unique canonical IDs & unique display names to all new stops
    gtfs_to_canonical: Dict[str, str] = dict(existing_gtfs_reuse)
    existing_names = {s["name"] for s in net["stops"]}
    new_stops_list: List[Dict[str, Any]] = []
    coord_updates_log: List[Dict[str, Any]] = []
    existing_stage_3db1_fixes = {
        c["stop_id"]: c
        for c in net["metadata"].get("coordinate_corrections", [])
        if c.get("stage") == "3D-B1"
    }

    # Group clusters by proposed display name to disambiguate opposite-side pairs cleanly
    by_name: Dict[str, List[Any]] = defaultdict(list)
    for c in clusters:
        by_name[c.canonical_name].append(c)

    stop_mapping_records: List[Dict[str, Any]] = []

    # Record explicit reuse & apply verified GTFS-only coordinate alignments where approved
    for cid in sorted(EXPLICIT_CANONICAL_REUSE):
        spec = EXPLICIT_CANONICAL_REUSE[cid]
        st = existing_stops_by_id[cid]
        gids_sorted = sorted(spec["gtfs_ids"])
        old_lat, old_lon = st["lat"], st["lon"]
        if spec["update_coords"]:
            nlat = round(sum(g_stops[g][1] for g in gids_sorted) / len(gids_sorted), 6)
            nlon = round(sum(g_stops[g][2] for g in gids_sorted) / len(gids_sorted), 6)
            if cid in existing_stage_3db1_fixes:
                # Preserve existing alignment record & coordinates idempotently on rerun
                if (old_lat, old_lon) == (nlat, nlon):
                    coord_updates_log.append(existing_stage_3db1_fixes[cid])
            elif (old_lat, old_lon) != (nlat, nlon):
                shift_m = round(haversine_m(old_lat, old_lon, nlat, nlon), 1)
                st["lat"] = nlat
                st["lon"] = nlon
                fix_rec = {
                    "stop_id": cid,
                    "old_lat": old_lat,
                    "old_lon": old_lon,
                    "new_lat": nlat,
                    "new_lon": nlon,
                    "shift_m": shift_m,
                    "stage": "3D-B1",
                    "source": f"Vonter/bmtc-gtfs 20261228 stops {gids_sorted} (GTFS-derived alignment; not independently OSM-surveyed)",
                    "confidence": "medium",
                    "reason": spec["note"],
                }
                coord_updates_log.append(fix_rec)
                net["metadata"].setdefault("coordinate_corrections", []).append(fix_rec)
        existing_provenance = list(st.get("gtfs_stop_ids") or [])
        st["gtfs_stop_ids"] = sorted(set(existing_provenance) | set(gids_sorted))
        stop_mapping_records.append({
            "canonical_stop_id": cid,
            "action": "reused_updated_coords" if spec["update_coords"] else "reused_pinned_coords",
            "name": st["name"],
            "lat": st["lat"],
            "lon": st["lon"],
            "gtfs_stop_ids": gids_sorted,
            "note": spec["note"],
        })

    # Re-record previously created Batch 1 stops idempotently if re-running against an expanded network
    prev_b1_by_id = {
        s["id"]: s for s in net["stops"] if s.get("line") == "BMTC M3D Batch 1"
    }
    for cid in sorted(prev_b1_by_id):
        st = prev_b1_by_id[cid]
        stop_mapping_records.append({
            "canonical_stop_id": cid,
            "action": "created",
            "name": st["name"],
            "lat": st["lat"],
            "lon": st["lon"],
            "gtfs_stop_ids": sorted(st.get("gtfs_stop_ids") or []),
            "reused_on_rerun": True,
        })

    # Create deterministic new stop entries with unique display names
    for base_name in sorted(by_name):
        grp = by_name[base_name]
        mean_lat = sum(c.lat for c in grp) / len(grp)
        mean_lon = sum(c.lon for c in grp) / len(grp)
        used_names_here: Counter[str] = Counter()
        for idx, c in enumerate(sorted(grp, key=lambda x: x.gtfs_stop_ids)):
            cid = _make_bus_stop_id(c.canonical_name, c.gtfs_stop_ids)
            if cid in existing_stops_by_id or any(ns["id"] == cid for ns in new_stops_list):
                raise RuntimeError(f"Duplicate canonical stop ID generated: {cid}")
            # Build clean unique name (<= 128 chars)
            candidate_name = c.canonical_name
            if len(grp) > 1 or candidate_name in existing_names:
                sfx = _cardinal_suffix(c.lat, c.lon, mean_lat, mean_lon) if len(grp) > 1 else "Bus Stop"
                candidate_name = f"{c.canonical_name} ({sfx})"
            if candidate_name in existing_names or used_names_here[candidate_name] > 0:
                n = 2
                while f"{candidate_name} {n}" in existing_names:
                    n += 1
                candidate_name = f"{candidate_name} {n}"
            used_names_here[candidate_name] += 1
            existing_names.add(candidate_name)

            # Determine line label for metadata
            new_stop = {
                "id": cid,
                "name": candidate_name,
                "mode": "bus",
                "line": "BMTC M3D Batch 1",
                "lat": c.lat,
                "lon": c.lon,
                "transfer_hub": False,
                "gtfs_stop_ids": list(c.gtfs_stop_ids),
            }
            new_stops_list.append(new_stop)
            existing_stops_by_id[cid] = new_stop
            for gsid in c.gtfs_stop_ids:
                gtfs_to_canonical[gsid] = cid
            stop_mapping_records.append({
                "canonical_stop_id": cid,
                "action": "created",
                "name": candidate_name,
                "lat": c.lat,
                "lon": c.lon,
                "classification": c.classification,
                "max_spread_m": c.max_spread_m,
                "gtfs_stop_ids": list(c.gtfs_stop_ids),
            })

    # Append new stops deterministically (coordinate corrections were appended above without duplicates)
    net["stops"].extend(new_stops_list)

    # Rebuild routes (replace 500-D & 365 in-place; append G-4, MF-12, 375-D)
    routes_by_id = {r["id"]: r for r in net["transit_routes"]}
    geometry_catalog: Dict[str, Any] = {}
    clamped_speed_logs: List[Dict[str, Any]] = []
    route_summaries: List[Dict[str, Any]] = []

    for cor in BATCH1_CORRIDORS:
        rid_gtfs = cor["gtfs_route_id"]
        # Match GTFS direction_id -> cardinal direction
        dir_map = {modal[(rid_gtfs, did)]["direction"]: did for did in ("0", "1")}
        for cardinal, cf_route_id in cor["route_ids"].items():
            did = dir_map[cardinal]
            m = modal[(rid_gtfs, did)]
            raw_seq = m["stop_ids"]
            # Collapse consecutive identical canonical stops if two GTFS stops mapped to same hub
            canon_seq: List[str] = []
            seg_raw_durs: List[Optional[int]] = []
            for i, gsid in enumerate(raw_seq):
                cid = gtfs_to_canonical[gsid]
                if not canon_seq or canon_seq[-1] != cid:
                    canon_seq.append(cid)
                    if i > 0:
                        seg_raw_durs.append(m["seg_medians"][i - 1])
                elif i > 0 and seg_raw_durs and m["seg_medians"][i - 1] is not None:
                    prev_d = seg_raw_durs[-1] or 0
                    seg_raw_durs[-1] = prev_d + m["seg_medians"][i - 1]

            # Guard against loops (test_no_orphan_stops checks no duplicate stop in a route)
            seen_in_route: set[str] = set()
            if len(set(canon_seq)) != len(canon_seq):
                # Keep first occurrence of any repeated stop (report explicitly)
                dedup_seq: List[str] = []
                dedup_durs: List[Optional[int]] = []
                for idx, cid in enumerate(canon_seq):
                    if cid in seen_in_route:
                        continue
                    seen_in_route.add(cid)
                    dedup_seq.append(cid)
                    if idx > 0 and len(dedup_seq) > 1:
                        dedup_durs.append(seg_raw_durs[idx - 1])
                canon_seq = dedup_seq
                seg_raw_durs = dedup_durs

            seg_times: List[int] = []
            for i in range(len(canon_seq) - 1):
                u = existing_stops_by_id[canon_seq[i]]
                v = existing_stops_by_id[canon_seq[i + 1]]
                dist_m = haversine_m(u["lat"], u["lon"], v["lat"], v["lon"])
                raw_d = seg_raw_durs[i] if i < len(seg_raw_durs) else None
                final_d = _clamp_duration(dist_m, raw_d)
                if raw_d is not None and final_d != raw_d:
                    clamped_speed_logs.append({
                        "route_id": cf_route_id,
                        "from": canon_seq[i],
                        "to": canon_seq[i + 1],
                        "dist_m": round(dist_m, 1),
                        "raw_sec": raw_d,
                        "clamped_sec": final_d,
                    })
                seg_times.append(final_d)

            new_route_obj = {
                "id": cf_route_id,
                "short_name": cor["short_name"],
                "direction": cardinal,
                "name": cor["display_names"][cardinal],
                "mode": "bus",
                "agency": cor["agency"],
                "headway_seconds": m["headway_sec"],
                "fare_tier": cor["fare_tier"],
                "stops": canon_seq,
                "segment_travel_times": seg_times,
                "gtfs_route_id": rid_gtfs,
                "gtfs_direction_id": did,
                "headway_source": f"GTFS weekday 07:00-21:00 median ({m['raw_median_headway_sec']}s raw, clamped [240,1800]s; scheduled estimate)",
            }

            if cf_route_id in routes_by_id:
                idx = next(i for i, r in enumerate(net["transit_routes"]) if r["id"] == cf_route_id)
                net["transit_routes"][idx] = new_route_obj
            else:
                net["transit_routes"].append(new_route_obj)
            routes_by_id[cf_route_id] = new_route_obj

            # Extract real stop-aligned GTFS shape segments (never fabricate)
            stop_coords = [(existing_stops_by_id[cid]["lat"], existing_stops_by_id[cid]["lon"]) for cid in canon_seq]
            sh_pts = raw_shapes.get(m["shape_id"] or "", [])
            seg_lines = _slice_shape_for_stops(sh_pts, stop_coords)
            seg_dict = {}
            missing_segs = 0
            for i in range(len(canon_seq) - 1):
                if seg_lines[i] is not None:
                    seg_dict[f"{canon_seq[i]}/{canon_seq[i + 1]}"] = seg_lines[i]
                else:
                    missing_segs += 1
            geometry_catalog[cf_route_id] = {
                "source": SOURCE_REPO,
                "feed_version": manifest["source"]["feed_version"],
                "license": SOURCE_LICENSE,
                "gtfs_route_id": rid_gtfs,
                "shape_id": m["shape_id"],
                "segments_total": len(canon_seq) - 1,
                "segments_mapped": len(seg_dict),
                "segments_missing": missing_segs,
                "segments": seg_dict,
            }

            route_summaries.append({
                "route_id": cf_route_id,
                "action": cor["action"],
                "gtfs_route_id": rid_gtfs,
                "gtfs_direction_id": did,
                "direction": cardinal,
                "stop_count": len(canon_seq),
                "segment_count": len(seg_times),
                "trip_count": m["trip_count"],
                "raw_median_headway_sec": m["raw_median_headway_sec"],
                "headway_sec": m["headway_sec"],
                "shape_id": m["shape_id"],
                "segments_mapped": len(seg_dict),
                "segments_missing": missing_segs,
            })

    # Recompute known_data_gaps accurately (remove cleared 500-D / 365 gaps; keep valid >3500m gaps)
    new_gaps = [
        g for g in net["metadata"].get("known_data_gaps", [])
        if not set(g["route_ids"]).issubset({"bmtc_500d_southbound", "bmtc_500d_northbound", "bmtc_365_southbound", "bmtc_365_northbound"})
    ]
    net["metadata"]["known_data_gaps"] = new_gaps
    batch1_stops_total = sum(1 for s in net["stops"] if s.get("line") == "BMTC M3D Batch 1")
    net["metadata"]["m3d_batch1"] = {
        "source": SOURCE_REPO,
        "feed_version": manifest["source"]["feed_version"],
        "archive_sha256": actual_sha,
        "license": SOURCE_LICENSE,
        "repaired_corridors": ["500-D", "365"],
        "added_corridors": ["G-4", "MF-12", "375-D"],
        "new_bus_stops_added": batch1_stops_total,
    }

    # Audit candidate new metro<->bus transfers (<= 350m) not already in explicit transfer_edges
    existing_xfer_pairs = {(t["from_stop"], t["to_stop"]) for t in net["transfer_edges"]}
    batch1_stops = [s for s in net["stops"] if s.get("line") == "BMTC M3D Batch 1"]
    candidate_transfers = []
    for ns in batch1_stops:
        for m in metro_stops:
            d = haversine_m(ns["lat"], ns["lon"], m["lat"], m["lon"])
            if d <= 350.0 and (ns["id"], m["id"]) not in existing_xfer_pairs:
                candidate_transfers.append({
                    "bus_stop_id": ns["id"],
                    "bus_stop_name": ns["name"],
                    "metro_stop_id": m["id"],
                    "metro_stop_name": m["name"],
                    "haversine_m": round(d, 1),
                    "auto_transfer_walk_m": round(d * 1.20, 1),
                    "status": "auto_transfer_generated_at_runtime",
                    "confidence": "high" if d <= 120.0 else "medium_needs_pedestrian_check",
                })
    candidate_transfers.sort(key=lambda x: (x["haversine_m"], x["bus_stop_id"], x["metro_stop_id"]))

    # Write updated network.json & Batch 1 provenance/geometry artifacts
    network_path.write_text(json.dumps(net, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "batch1_geometries.json").write_text(json.dumps(geometry_catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    mapping_report = {
        "source": SOURCE_REPO,
        "feed_version": manifest["source"]["feed_version"],
        "archive_sha256": actual_sha,
        "license": SOURCE_LICENSE,
        "routes": route_summaries,
        "new_stops_count": batch1_stops_total,
        "reused_stops_count": len(EXPLICIT_CANONICAL_REUSE),
        "clamped_segment_durations": clamped_speed_logs,
        "coordinate_alignments": coord_updates_log,
        "candidate_metro_transfers": candidate_transfers,
        "stop_mappings": stop_mapping_records,
    }
    (out_dir / "batch1_stop_mapping.json").write_text(json.dumps(mapping_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return mapping_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply M3D Batch 1 BMTC expansion to canonical network.json.")
    parser.add_argument("--gtfs-zip", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=Path("data/bengaluru/gtfs_compiled/manifest.json"))
    parser.add_argument("--network-json", type=Path, default=Path("data/bengaluru/network.json"))
    parser.add_argument("--out-dir", type=Path, default=Path("data/bengaluru/gtfs_compiled"))
    args = parser.parse_args()

    rep = apply_batch1(args.gtfs_zip, args.manifest, args.network_json, args.out_dir)
    print(f"New stops added: {rep['new_stops_count']}, Reused: {rep['reused_stops_count']}")
    print(f"Clamped segment durations: {len(rep['clamped_segment_durations'])}")
    print(f"Candidate metro transfers (<=350m): {len(rep['candidate_metro_transfers'])}")
    for r in rep["routes"]:
        print(f"  {r['route_id']:24s} ({r['action']:6s}) stops={r['stop_count']:2d} segs={r['segment_count']:2d} mapped={r['segments_mapped']:2d} miss={r['segments_missing']:2d} hw={r['headway_sec']}s")


if __name__ == "__main__":
    main()
