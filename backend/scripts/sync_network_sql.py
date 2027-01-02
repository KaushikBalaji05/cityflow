"""Generate idempotent Stage 3 PostGIS migration 006+ directly from canonical data/bengaluru/network.json.

Historical migrations 001-005 are frozen and must not be rewritten by this tool.
"""
import argparse
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def sql_str(value: Any) -> str:
    if value is None:
        return "NULL"
    return "'" + str(value).replace("'", "''") + "'"


def sql_bool(value: Any) -> str:
    return "TRUE" if value else "FALSE"


def segment_base_fare(fare_tier: str) -> float:
    if fare_tier == "metro_standard":
        return 4.5
    if fare_tier == "bmtc_vajra":
        return 7.0
    return 2.5


def resolve_internal_metro_transfer(edge: Dict[str, Any], stop_map: Dict[str, Dict[str, Any]]) -> bool:
    raw_meta = edge.get("metadata") or {}
    flag_top = edge.get("internal_metro_transfer")
    flag_meta = raw_meta.get("internal_metro_transfer")
    if flag_top is not None and not isinstance(flag_top, bool):
        raise ValueError(f"Transfer {edge['from_stop']}->{edge['to_stop']} internal_metro_transfer must be boolean")
    if flag_meta is not None and not isinstance(flag_meta, bool):
        raise ValueError(f"Transfer {edge['from_stop']}->{edge['to_stop']} metadata.internal_metro_transfer must be boolean")
    if flag_top is False and flag_meta is True:
        raise ValueError(f"Conflicting internal_metro_transfer flags on {edge['from_stop']}->{edge['to_stop']}")
    is_internal = bool(flag_top is True or flag_meta is True)
    if is_internal:
        u_mode = stop_map.get(edge["from_stop"], {}).get("mode")
        v_mode = stop_map.get(edge["to_stop"], {}).get("mode")
        if u_mode != "metro" or v_mode != "metro":
            raise ValueError(
                f"internal_metro_transfer=True is only allowed between metro stops "
                f"({edge['from_stop']}:{u_mode} -> {edge['to_stop']}:{v_mode})"
            )
    return is_internal


def extract_segment_ids_from_sql(sql_path: Path) -> List[str]:
    sql = sql_path.read_text(encoding="utf-8")
    start = sql.index("-- 3. Transit Segments")
    end = sql.index("-- 4. Transfer Edges", start)
    return re.findall(r"^\('([^']+)'", sql[start:end], re.M)


def render_sql(
    data: Dict[str, Any],
    migration_label: str = "007: Stage 3 Milestone 2 — Namma Metro Completeness",
    obsolete_segment_ids: Optional[List[str]] = None,
) -> str:
    stops = data.get("stops", [])
    routes = data.get("transit_routes", [])
    transfers = data.get("transfer_edges", [])
    stop_map = {s["id"]: s for s in stops}

    lines = [
        "-- =====================================================================",
        f"-- CityFlow Database Migration {migration_label}",
        "-- Generated deterministically from data/bengaluru/network.json",
        "-- via backend/scripts/sync_network_sql.py (do not edit by hand).",
        "-- Migrations 001-006 are preserved untouched as historical snapshots.",
        "-- No explicit BEGIN/COMMIT is embedded so this script matches 001-005",
        "-- and works cleanly inside psycopg transactions and `psql -1`.",
        "-- Steps:",
        "--   0. Additive Stage 3 schema updates (idempotent for fresh & existing DBs).",
        "--   1-4. Idempotent upserts for canonical stops, routes, segments, transfers.",
        "--   5. Delete obsolete transit_segments belonging ONLY to the canonical",
        "--      routes being synchronized (never touches unrelated routes/rows).",
        "-- =====================================================================",
        "",
        "-- 0. Additive schema updates (safe on fresh DBs after 001-005 and re-runs)",
        "ALTER TABLE transit_routes",
        "    ADD COLUMN IF NOT EXISTS direction VARCHAR(32);",
        "ALTER TABLE transit_segments",
        "    ALTER COLUMN id TYPE VARCHAR(128);",
        "ALTER TABLE transfer_edges",
        "    ALTER COLUMN id TYPE VARCHAR(128);",
        "ALTER TABLE transfer_edges",
        "    ADD COLUMN IF NOT EXISTS internal_metro_transfer BOOLEAN NOT NULL DEFAULT FALSE;",
        "",
        f"-- 1. Transit Stops ({len(stops)})",
        "INSERT INTO transit_stops (id, name, mode, line_name, location, is_transfer_hub) VALUES",
    ]

    stop_rows = []
    for s in stops:
        stop_rows.append(
            f"({sql_str(s['id'])}, {sql_str(s['name'])}, {sql_str(s['mode'])}, "
            f"{sql_str(s.get('line'))}, ST_SetSRID(ST_MakePoint({s['lon']:.6f}, {s['lat']:.6f}), 4326), "
            f"{sql_bool(s.get('transfer_hub', False))})"
        )
    lines.append(",\n".join(stop_rows))
    lines.extend([
        "ON CONFLICT (id) DO UPDATE SET",
        "    name = EXCLUDED.name,",
        "    mode = EXCLUDED.mode,",
        "    line_name = EXCLUDED.line_name,",
        "    location = EXCLUDED.location,",
        "    is_transfer_hub = EXCLUDED.is_transfer_hub;",
        "",
        f"-- 2. Transit Routes ({len(routes)})",
        "INSERT INTO transit_routes (id, short_name, direction, long_name, mode, agency, fare_tier, headway_seconds) VALUES",
    ])

    route_rows = []
    for r in routes:
        short_name = r.get("short_name")
        if not isinstance(short_name, str) or not short_name.strip():
            raise ValueError(f"Route {r['id']!r} is missing explicit short_name")
        direction: Optional[str] = r.get("direction")
        route_rows.append(
            f"({sql_str(r['id'])}, {sql_str(short_name.strip())}, {sql_str(direction)}, {sql_str(r['name'])}, "
            f"{sql_str(r['mode'])}, {sql_str(r['agency'])}, {sql_str(r['fare_tier'])}, "
            f"{int(r['headway_seconds'])})"
        )
    lines.append(",\n".join(route_rows))
    lines.extend([
        "ON CONFLICT (id) DO UPDATE SET",
        "    short_name = EXCLUDED.short_name,",
        "    direction = EXCLUDED.direction,",
        "    long_name = EXCLUDED.long_name,",
        "    mode = EXCLUDED.mode,",
        "    agency = EXCLUDED.agency,",
        "    fare_tier = EXCLUDED.fare_tier,",
        "    headway_seconds = EXCLUDED.headway_seconds;",
        "",
    ])

    seg_rows = []
    canonical_seg_ids = []
    for r in routes:
        r_stops = r.get("stops", [])
        seg_times = r.get("segment_travel_times", [])
        fare = segment_base_fare(r.get("fare_tier", "ordinary"))
        for i in range(len(r_stops) - 1):
            u_id, v_id = r_stops[i], r_stops[i + 1]
            u, v = stop_map[u_id], stop_map[v_id]
            dist_m = round(haversine_meters(u["lat"], u["lon"], v["lat"], v["lon"]), 2)
            dur_sec = int(seg_times[i])
            seg_id = f"{r['id']}_{i}_{u_id}_{v_id}"
            canonical_seg_ids.append(seg_id)
            seg_rows.append(
                f"({sql_str(seg_id)}, {sql_str(r['id'])}, {sql_str(u_id)}, {sql_str(v_id)}, "
                f"{i}, {dur_sec}, {dist_m:.2f}, {fare:.2f})"
            )

    lines.extend([
        f"-- 3. Transit Segments ({len(seg_rows)})",
        "INSERT INTO transit_segments (id, route_id, from_stop_id, to_stop_id, stop_sequence, scheduled_travel_time_sec, distance_meters, base_fare) VALUES",
        ",\n".join(seg_rows),
        "ON CONFLICT (id) DO UPDATE SET",
        "    route_id = EXCLUDED.route_id,",
        "    from_stop_id = EXCLUDED.from_stop_id,",
        "    to_stop_id = EXCLUDED.to_stop_id,",
        "    stop_sequence = EXCLUDED.stop_sequence,",
        "    scheduled_travel_time_sec = EXCLUDED.scheduled_travel_time_sec,",
        "    distance_meters = EXCLUDED.distance_meters,",
        "    base_fare = EXCLUDED.base_fare;",
        "",
        f"-- 4. Transfer Edges ({len(transfers)})",
        "INSERT INTO transfer_edges (id, from_stop_id, to_stop_id, walking_distance_meters, walking_duration_sec, is_same_station, internal_metro_transfer) VALUES",
    ])

    transfer_rows = []
    for t in transfers:
        tid = f"trans_{t['from_stop']}_{t['to_stop']}"
        is_internal = resolve_internal_metro_transfer(t, stop_map)
        transfer_rows.append(
            f"({sql_str(tid)}, {sql_str(t['from_stop'])}, {sql_str(t['to_stop'])}, "
            f"{float(t['distance_meters']):.2f}, {int(t['walking_duration_sec'])}, "
            f"{sql_bool(t.get('is_same_station', False))}, {sql_bool(is_internal)})"
        )
    lines.append(",\n".join(transfer_rows))
    lines.extend([
        "ON CONFLICT (id) DO UPDATE SET",
        "    from_stop_id = EXCLUDED.from_stop_id,",
        "    to_stop_id = EXCLUDED.to_stop_id,",
        "    walking_distance_meters = EXCLUDED.walking_distance_meters,",
        "    walking_duration_sec = EXCLUDED.walking_duration_sec,",
        "    is_same_station = EXCLUDED.is_same_station,",
        "    internal_metro_transfer = EXCLUDED.internal_metro_transfer;",
        "",
    ])
    if obsolete_segment_ids is not None:
        explicit_obsolete = sorted(set(obsolete_segment_ids) - set(canonical_seg_ids))
        lines.extend([
            f"-- 5. Remove ONLY the exact {len(explicit_obsolete)} obsolete canonical segment IDs.",
            "--    Custom/unrelated segments are never deleted, even on canonical routes.",
        ])
        if explicit_obsolete:
            lines.extend([
                "DELETE FROM transit_segments",
                "WHERE id IN (",
                ",\n".join(f"    {sql_str(seg_id)}" for seg_id in explicit_obsolete),
                ");",
                "",
            ])
    else:
        lines.extend([
            "-- 5. Remove obsolete segments ONLY for the canonical routes synced above.",
            "--    Unrelated routes and their segments are never modified or deleted.",
            "DELETE FROM transit_segments",
            "WHERE route_id IN (",
            ",\n".join(f"    {sql_str(r['id'])}" for r in routes),
            ")",
            "  AND id NOT IN (",
            ",\n".join(f"    {sql_str(seg_id)}" for seg_id in canonical_seg_ids),
            ");",
            "",
        ])
    return "\n".join(lines)


def main() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--network",
        type=Path,
        default=repo_root / "data" / "bengaluru" / "network.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repo_root / "backend" / "migrations" / "007_metro_completeness.sql",
    )
    parser.add_argument(
        "--label",
        default="007: Stage 3 Milestone 2 — Namma Metro Completeness",
    )
    parser.add_argument(
        "--obsolete-from",
        type=Path,
        default=None,
        help="Optional prior migration SQL whose superseded segment IDs should be explicitly deleted via WHERE id IN (...).",
    )
    args = parser.parse_args()

    if args.output.name.startswith(("001_", "002_", "003_", "004_", "005_", "006_", "007_", "008_", "009_")):
        raise ValueError(f"Refusing to overwrite frozen historical migration: {args.output.name}")

    data = json.loads(args.network.read_text(encoding="utf-8"))
    obsolete_ids = extract_segment_ids_from_sql(args.obsolete_from) if args.obsolete_from else None
    sql = render_sql(data, migration_label=args.label, obsolete_segment_ids=obsolete_ids)
    args.output.write_text(sql, encoding="utf-8")
    print(f"Wrote {args.output} ({len(sql)} bytes)")


if __name__ == "__main__":
    main()
