"""Deterministic, idempotent M3D Batch 3 BMTC importer.

Adds the 5 approved Eastern & Southern BMTC corridors:
  - V-500CA (BMTC:0bbf9a9ecba4, bmtc_vajra): Banashankari <-> ITPL
  - 600-F   (BMTC:76cc672bf8bc, bmtc_ordinary): Banashankari <-> Attibele
  - MF-5    (BMTC:bbca8b2976ef, bmtc_ordinary): Central Silk Board <-> SMVT Railway Terminal
  - 342-F   (BMTC:e3f79795b09e, bmtc_ordinary): Majestic <-> Sarjapura
  - 507     (BMTC:1185401df4fc, bmtc_ordinary): KR Puram <-> Peenya

Reads Vonter/bmtc-gtfs feed 20261228 (ODbL-1.0), verifies SHA-256 against
data/bengaluru/gtfs_compiled/manifest.json, clusters genuinely new stops with
M3C complete-linkage + bay-guard safeguards, reuses verified existing canonical
stops without moving coordinates, preserves all 88 metro stops and all 22 explicit
transfers byte-for-byte, updates data/bengaluru/network.json, and writes
batch3_geometries.json and batch3_stop_mapping.json.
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

BATCH3_CORRIDORS: List[Dict[str, Any]] = [
    {
        "label": "V-500CA",
        "gtfs_route_id": "BMTC:0bbf9a9ecba4",
        "short_name": "V-500CA",
        "fare_tier": "bmtc_vajra",
        "agency": "BMTC",
        "route_ids": {
            "westbound": "bmtc_v500ca_westbound",
            "eastbound": "bmtc_v500ca_eastbound",
        },
        "display_names": {
            "westbound": "BMTC Vajra V-500CA (ITPL to Banashankari)",
            "eastbound": "BMTC Vajra V-500CA (Banashankari to ITPL)",
        },
    },
    {
        "label": "600-F",
        "gtfs_route_id": "BMTC:76cc672bf8bc",
        "short_name": "600-F",
        "fare_tier": "bmtc_ordinary",
        "agency": "BMTC",
        "route_ids": {
            "eastbound": "bmtc_600f_eastbound",
            "westbound": "bmtc_600f_westbound",
        },
        "display_names": {
            "eastbound": "BMTC Route 600-F (Banashankari to Attibele)",
            "westbound": "BMTC Route 600-F (Attibele to Banashankari)",
        },
    },
    {
        "label": "MF-5",
        "gtfs_route_id": "BMTC:bbca8b2976ef",
        "short_name": "MF-5",
        "fare_tier": "bmtc_ordinary",
        "agency": "BMTC",
        "route_ids": {
            "northbound": "bmtc_mf5_northbound",
            "southbound": "bmtc_mf5_southbound",
        },
        "display_names": {
            "northbound": "BMTC Route MF-5 (Central Silk Board to SMVT)",
            "southbound": "BMTC Route MF-5 (SMVT to Central Silk Board)",
        },
    },
    {
        "label": "342-F",
        "gtfs_route_id": "BMTC:e3f79795b09e",
        "short_name": "342-F",
        "fare_tier": "bmtc_ordinary",
        "agency": "BMTC",
        "route_ids": {
            "westbound": "bmtc_342f_westbound",
            "eastbound": "bmtc_342f_eastbound",
        },
        "display_names": {
            "westbound": "BMTC Route 342-F (Sarjapura to Majestic KBS)",
            "eastbound": "BMTC Route 342-F (Majestic KBS to Sarjapura)",
        },
    },
    {
        "label": "507",
        "gtfs_route_id": "BMTC:1185401df4fc",
        "short_name": "507",
        "fare_tier": "bmtc_ordinary",
        "agency": "BMTC",
        "route_ids": {
            "westbound": "bmtc_507_westbound",
            "eastbound": "bmtc_507_eastbound",
        },
        "display_names": {
            "westbound": "BMTC Route 507 (KR Puram to Peenya 2nd Stage)",
            "eastbound": "BMTC Route 507 (Peenya 2nd Stage to KR Puram)",
        },
    },
]

# Verified same-physical-stop reuse (all pinned; existing canonical coordinates NEVER overwritten).
EXPLICIT_HUB_REUSE: Dict[str, Dict[str, Any]] = {
    "bus_central_silk_board": {
        "gtfs_ids": {"58cclAcl", "Mzuvo4eN", "htafGlrW", "lBIC04me", "p4PwnGUN", "qih5mR2N"},
        "note": "Central Silk Board interchange bays (113-189 m from pinned bus_central_silk_board).",
    },
    "bus_itpl_main_gate": {
        "gtfs_ids": {"meI4lbGW", "eGgH1oun"},
        "note": "ITPL terminal bays (53-124 m from pinned bus_itpl_main_gate).",
    },
    "bus_marathahalli_bridge": {
        "gtfs_ids": {"k5BiRqv4", "4RS7uUdv"},
        "note": "Marathahalli Bridge bays (61-138 m from pinned bus_marathahalli_bridge).",
    },
    "bus_kundalahalli_gate": {
        "gtfs_ids": {"CxxLzAy1", "ohJvZzrC"},
        "note": "Kundalahalli Gate bays (35-192 m from pinned bus_kundalahalli_gate).",
    },
    "bus_agara_junction": {
        "gtfs_ids": {"pHX293ul", "Epralzde"},
        "note": "Agara Junction bays (64-125 m from bus_agara_junction).",
    },
    "bus_indiranagar_100ft": {
        "gtfs_ids": {"QTLCVEwd", "eanLp5JN"},
        "note": "Indiranagara 6th Main / 100ft Rd bays (66-75 m from bus_indiranagar_100ft).",
    },
    "bus_btm_layout_water_tank": {
        "gtfs_ids": {"4ecFBfeF", "OAkbLs9F"},
        "note": "BTM Layout 16th Main / Water Tank bays (91-107 m from bus_btm_layout_water_tank; 55-73 m from metro_btm_layout).",
    },
    "bus_domlur_flyover": {
        "gtfs_ids": {"fmyxmKb7", "6SH890kb"},
        "note": "Dhoopanahalli / Domlur Flyover bays (177-194 m from bus_domlur_flyover).",
    },
    "bus_gtfs_peenya_2nd_stage_626ddc": {
        "gtfs_ids": {"iDGSuP9H"},
        "note": "Peenya 2nd Stage bay (9.7 m from existing Batch 2 stop).",
    },
    "bus_gtfs_ibbalur_0edf39": {
        "gtfs_ids": {"5MH4A8is"},
        "note": "Ibbalur bay (10.7 m from existing Batch 1 stop).",
    },
    "bus_gtfs_tvs_cross_peenya_5b79cf": {
        "gtfs_ids": {"80OBc19H"},
        "note": "TVS Cross Peenya bay (37.7 m from existing Batch 2 stop).",
    },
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
    if dist_m <= 1.0:
        return max(30, raw_dur or 30)
    min_dur = max(25, math.ceil((dist_m / 1000.0) / (MAX_BUS_SPEED_KMH / 3600.0)))
    max_dur = max(min_dur, math.floor((dist_m / 1000.0) / (MIN_BUS_SPEED_KMH / 3600.0)))
    if raw_dur is None or raw_dur <= 0:
        est = int(round((dist_m / 1000.0) / (18.0 / 3600.0)))
        return max(min_dur, min(max_dur, est))
    return max(min_dur, min(max_dur, int(raw_dur)))


def _slice_shape_for_stops(
    sh_pts: List[Tuple[int, float, float]],
    stop_coords: List[Tuple[float, float]],
) -> List[Optional[List[List[float]]]]:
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
        dedup: List[List[float]] = []
        for p in pts:
            if not dedup or dedup[-1] != p:
                dedup.append(p)
        if len(dedup) >= 2 and dedup[0] != dedup[-1]:
            segs.append(dedup)
        else:
            segs.append(None)
    return segs


def apply_batch3(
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

    gtfs_to_existing: Dict[str, str] = {}
    for cid, spec in EXPLICIT_HUB_REUSE.items():
        if cid not in existing_stops_by_id:
            raise ValueError(f"Explicit hub reuse target missing: {cid}")
        for gsid in spec["gtfs_ids"]:
            if gsid in gtfs_to_existing:
                raise ValueError(f"GTFS stop {gsid} mapped twice in EXPLICIT_HUB_REUSE")
            gtfs_to_existing[gsid] = cid
    for s in net["stops"]:
        if s["mode"] != "bus":
            continue
        for gsid in s.get("gtfs_stop_ids") or []:
            if gsid not in gtfs_to_existing:
                gtfs_to_existing[gsid] = s["id"]

    target_rids = {c["gtfs_route_id"] for c in BATCH3_CORRIDORS}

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

        modal: Dict[Tuple[str, str], Dict[str, Any]] = {}
        all_gtfs_stop_ids: set[str] = set()
        needed_shape_ids: set[str] = set()
        variant_decisions: List[Dict[str, Any]] = []

        for cor in BATCH3_CORRIDORS:
            rid = cor["gtfs_route_id"]
            for did in ("0", "1"):
                tids = sorted(
                    tid for tid, t in trips.items()
                    if t["route_id"] == rid and t["direction_id"] == did and tid in t_st
                )
                by_seq: Dict[Tuple[str, ...], List[str]] = defaultdict(list)
                for tid in tids:
                    seq = tuple(x[1] for x in sorted(t_st[tid], key=lambda y: y[0]))
                    by_seq[seq].append(tid)
                variants = sorted(by_seq.items(), key=lambda kv: (-len(kv[1]), kv[0]))
                best_seq, best_tids = variants[0]
                all_gtfs_stop_ids.update(best_seq)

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

                variant_decisions.append({
                    "corridor": cor["label"],
                    "gtfs_route_id": rid,
                    "gtfs_direction_id": did,
                    "direction": cardinal,
                    "selected_stop_count": len(best_seq),
                    "selected_trip_count": len(best_tids),
                    "selected_shape_id": shape_id,
                    "shape_distribution": dict(sorted(shape_counter.items())),
                    "total_variants": len(variants),
                    "rejected_variants": [
                        {"stop_count": len(vs), "trip_count": len(vt)} for vs, vt in variants[1:]
                    ],
                })
                modal[(rid, did)] = {
                    "direction": cardinal,
                    "stop_ids": best_seq,
                    "trip_count": len(best_tids),
                    "raw_median_headway_sec": raw_med_hw,
                    "headway_sec": clamped_hw,
                    "weekday_deps_07_21": len(deps_wkday),
                    "seg_medians": [int(round(statistics.median(v))) if v else None for v in seg_samples],
                    "shape_id": shape_id,
                }

        raw_shapes: Dict[str, List[Tuple[int, float, float]]] = defaultdict(list)
        if needed_shape_ids:
            with zf.open("shapes.txt") as f:
                for r in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig")):
                    sid = (r.get("shape_id") or "").strip()
                    if sid in needed_shape_ids:
                        raw_shapes[sid].append((int(r["shape_pt_sequence"]), float(r["shape_pt_lat"]), float(r["shape_pt_lon"])))

    unmapped_gtfs_stops = [
        GtfsStop(sid, g_stops[sid][0], g_stops[sid][1], g_stops[sid][2])
        for sid in sorted(all_gtfs_stop_ids)
        if sid not in gtfs_to_existing
    ]
    clusters, rejected = cluster_gtfs_stops_with_report(
        unmapped_gtfs_stops,
        radius_m=100.0,
        max_diameter_m=120.0,
        bay_merge_m=40.0,
        bounds=BENGALURU_BOUNDS,
    )
    if rejected:
        raise RuntimeError(f"Unexpected rejected stops in Batch 3: {rejected}")

    gtfs_to_canonical: Dict[str, str] = dict(gtfs_to_existing)
    existing_names = {s["name"] for s in net["stops"]}
    new_stops_list: List[Dict[str, Any]] = []
    stop_mapping_records: List[Dict[str, Any]] = []

    touched_existing_cids: Dict[str, List[str]] = defaultdict(list)
    for gsid in sorted(all_gtfs_stop_ids):
        if gsid in gtfs_to_existing:
            touched_existing_cids[gtfs_to_existing[gsid]].append(gsid)
    for cid in sorted(touched_existing_cids):
        st = existing_stops_by_id[cid]
        gids_used = sorted(touched_existing_cids[cid])
        prev_prov = list(st.get("gtfs_stop_ids") or [])
        st["gtfs_stop_ids"] = sorted(set(prev_prov) | set(gids_used))
        action = "reused_explicit_hub_pinned" if cid in EXPLICIT_HUB_REUSE else "reused_existing_gtfs_id"
        note = EXPLICIT_HUB_REUSE[cid]["note"] if cid in EXPLICIT_HUB_REUSE else "Matched existing canonical gtfs_stop_ids[]."
        stop_mapping_records.append({
            "canonical_stop_id": cid,
            "action": action,
            "name": st["name"],
            "lat": st["lat"],
            "lon": st["lon"],
            "gtfs_stop_ids": gids_used,
            "note": note,
        })

    # Re-record previously created Batch 3 stops on rerun (idempotency)
    prev_b3_by_id = {s["id"]: s for s in net["stops"] if s.get("line") == "BMTC M3D Batch 3"}
    for cid in sorted(prev_b3_by_id):
        if cid in touched_existing_cids:
            continue
        st = prev_b3_by_id[cid]
        stop_mapping_records.append({
            "canonical_stop_id": cid,
            "action": "created",
            "name": st["name"],
            "lat": st["lat"],
            "lon": st["lon"],
            "gtfs_stop_ids": sorted(st.get("gtfs_stop_ids") or []),
            "reused_on_rerun": True,
        })

    by_name: Dict[str, List[Any]] = defaultdict(list)
    for c in clusters:
        by_name[c.canonical_name].append(c)

    for base_name in sorted(by_name):
        grp = by_name[base_name]
        mean_lat = sum(c.lat for c in grp) / len(grp)
        mean_lon = sum(c.lon for c in grp) / len(grp)
        used_names_here: Counter[str] = Counter()
        for c in sorted(grp, key=lambda x: x.gtfs_stop_ids):
            cid = _make_bus_stop_id(c.canonical_name, c.gtfs_stop_ids)
            if cid in existing_stops_by_id or any(ns["id"] == cid for ns in new_stops_list):
                raise RuntimeError(f"Duplicate canonical stop ID generated: {cid}")
            candidate_name = c.canonical_name
            if len(grp) > 1 or candidate_name in existing_names:
                sfx = _cardinal_suffix(c.lat, c.lon, mean_lat, mean_lon) if len(grp) > 1 else "Bus Stop"
                candidate_name = f"{c.canonical_name} ({sfx})"
            if candidate_name in existing_names or used_names_here[candidate_name] > 0:
                k = 2
                while f"{candidate_name} {k}" in existing_names:
                    k += 1
                candidate_name = f"{candidate_name} {k}"
            used_names_here[candidate_name] += 1
            existing_names.add(candidate_name)

            new_stop = {
                "id": cid,
                "name": candidate_name,
                "mode": "bus",
                "line": "BMTC M3D Batch 3",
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

    net["stops"].extend(new_stops_list)

    routes_by_id = {r["id"]: r for r in net["transit_routes"]}
    geometry_catalog: Dict[str, Any] = {}
    clamped_speed_logs: List[Dict[str, Any]] = []
    collapsed_stop_logs: List[Dict[str, Any]] = []
    route_summaries: List[Dict[str, Any]] = []

    for cor in BATCH3_CORRIDORS:
        rid_gtfs = cor["gtfs_route_id"]
        dir_map = {modal[(rid_gtfs, did)]["direction"]: did for did in ("0", "1")}
        for cardinal, cf_route_id in cor["route_ids"].items():
            did = dir_map[cardinal]
            m = modal[(rid_gtfs, did)]
            raw_seq = m["stop_ids"]

            canon_seq: List[str] = []
            seg_raw_durs: List[Optional[int]] = []
            for i, gsid in enumerate(raw_seq):
                cid = gtfs_to_canonical[gsid]
                if not canon_seq or canon_seq[-1] != cid:
                    canon_seq.append(cid)
                    if i > 0:
                        seg_raw_durs.append(m["seg_medians"][i - 1])
                else:
                    collapsed_stop_logs.append({
                        "route_id": cf_route_id,
                        "gtfs_stop_ids": [raw_seq[i - 1], gsid],
                        "canonical_stop_id": cid,
                    })
                    if i > 0 and seg_raw_durs and m["seg_medians"][i - 1] is not None:
                        prev_d = seg_raw_durs[-1] or 0
                        seg_raw_durs[-1] = prev_d + m["seg_medians"][i - 1]

            # Guard against loops (keep first occurrence)
            if len(set(canon_seq)) != len(canon_seq):
                seen_in_route: set[str] = set()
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
                "gtfs_route_id": rid_gtfs,
                "gtfs_direction_id": did,
                "direction": cardinal,
                "fare_tier": cor["fare_tier"],
                "stop_count": len(canon_seq),
                "segment_count": len(seg_times),
                "trip_count": m["trip_count"],
                "raw_median_headway_sec": m["raw_median_headway_sec"],
                "headway_sec": m["headway_sec"],
                "shape_id": m["shape_id"],
                "segments_mapped": len(seg_dict),
                "segments_missing": missing_segs,
            })

    batch3_stops_total = sum(1 for s in net["stops"] if s.get("line") == "BMTC M3D Batch 3")
    net["metadata"]["m3d_batch3"] = {
        "source": SOURCE_REPO,
        "feed_version": manifest["source"]["feed_version"],
        "archive_sha256": actual_sha,
        "license": SOURCE_LICENSE,
        "added_corridors": [c["label"] for c in BATCH3_CORRIDORS],
        "new_bus_stops_added": batch3_stops_total,
    }

    existing_xfer_pairs = {(t["from_stop"], t["to_stop"]) for t in net["transfer_edges"]}
    batch3_stops = [s for s in net["stops"] if s.get("line") == "BMTC M3D Batch 3"]
    candidate_transfers = []
    for ns in batch3_stops:
        for ms in metro_stops:
            d = haversine_m(ns["lat"], ns["lon"], ms["lat"], ms["lon"])
            if d <= 350.0 and (ns["id"], ms["id"]) not in existing_xfer_pairs:
                candidate_transfers.append({
                    "bus_stop_id": ns["id"],
                    "bus_stop_name": ns["name"],
                    "metro_stop_id": ms["id"],
                    "metro_stop_name": ms["name"],
                    "haversine_m": round(d, 1),
                    "auto_transfer_walk_m": round(d * 1.20, 1),
                    "status": "auto_transfer_generated_at_runtime",
                    "confidence": "high" if d <= 120.0 else "medium_needs_pedestrian_check",
                })
    candidate_transfers.sort(key=lambda x: (x["haversine_m"], x["bus_stop_id"], x["metro_stop_id"]))

    stop_mapping_records.sort(key=lambda r: r["canonical_stop_id"])

    network_path.write_text(json.dumps(net, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "batch3_geometries.json").write_text(json.dumps(geometry_catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    mapping_report = {
        "source": SOURCE_REPO,
        "feed_version": manifest["source"]["feed_version"],
        "archive_sha256": actual_sha,
        "license": SOURCE_LICENSE,
        "routes": route_summaries,
        "variant_decisions": variant_decisions,
        "new_stops_count": batch3_stops_total,
        "reused_stops_count": len(touched_existing_cids),
        "collapsed_consecutive_stops": collapsed_stop_logs,
        "clamped_segment_durations": clamped_speed_logs,
        "candidate_metro_transfers": candidate_transfers,
        "stop_mappings": stop_mapping_records,
    }
    (out_dir / "batch3_stop_mapping.json").write_text(json.dumps(mapping_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return mapping_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply M3D Batch 3 BMTC expansion to canonical network.json.")
    parser.add_argument("--gtfs-zip", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=Path("data/bengaluru/gtfs_compiled/manifest.json"))
    parser.add_argument("--network-json", type=Path, default=Path("data/bengaluru/network.json"))
    parser.add_argument("--out-dir", type=Path, default=Path("data/bengaluru/gtfs_compiled"))
    args = parser.parse_args()

    rep = apply_batch3(args.gtfs_zip, args.manifest, args.network_json, args.out_dir)
    print(f"Batch 3 new stops: {rep['new_stops_count']}, Reused: {rep['reused_stops_count']}")
    print(f"Collapsed consecutive stops: {len(rep['collapsed_consecutive_stops'])}")
    print(f"Clamped segment durations: {len(rep['clamped_segment_durations'])}")
    print(f"Candidate metro transfers (<=350m): {len(rep['candidate_metro_transfers'])}")
    for r in rep["routes"]:
        print(f"  {r['route_id']:24s} ({r['fare_tier']:13s}) stops={r['stop_count']:2d} segs={r['segment_count']:2d} mapped={r['segments_mapped']:2d} miss={r['segments_missing']:2d} hw={r['headway_sec']}s")


if __name__ == "__main__":
    main()
