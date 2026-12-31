"""Automated integrity checks for the canonical Bengaluru transit network and DB sync.

Thresholds are intentionally configurable constants at the top of this module:
- BENGALURU_BOUNDS: matches the regional extract envelope used by CityFlow's OSM tools.
- METRO_SPEED_KMH: Namma Metro averages ~28-35 km/h incl. dwell; [12, 70] catches
  impossible jumps (like the former 124.3 km/h KR Puram-ITPL gap) without flagging
  short express/curved hops.
- BUS_SPEED_KMH: BMTC mixed-traffic averages ~10-25 km/h; [5, 45] catches severe
  duration corruption without flagging off-peak arterial segments.
- MAX_METRO_GAP_M: 3,000 m covers the longest valid intra-city metro spacing in this
  corridor (Baiyappanahalli-Benniganahalli / KR Puram) while catching missing stations.
- MAX_BUS_GAP_M: 3,500 m catches sparse BMTC gaps; existing unverified gaps are
  explicitly tracked in data['metadata']['known_data_gaps'] so any NEW unexplained
  gap immediately fails CI.
- WALK_SPEED_MPS: [0.9, 1.6] m/s brackets realistic urban pedestrian speeds around the
  routing engine's 1.2 m/s default.
"""
import json
import math
import random
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from app.core.config import settings
from app.db.repository import SpatialDatabaseRepository
from app.routing.graph import TransitNetwork, haversine_distance_meters
from app.routing.graph_builder import (
    AUTO_TRANSFER_MAX_METERS,
    build_multimodal_graph_from_network,
    find_auto_transfer_pairs,
)
from scripts.sync_network_sql import render_sql

REPO_ROOT = Path(__file__).resolve().parents[2]
NETWORK_PATH = Path(settings.NETWORK_DATA_PATH)
MIGRATION_001_PATH = REPO_ROOT / "backend" / "migrations" / "001_create_spatial_schema.sql"
MIGRATION_005_PATH = REPO_ROOT / "backend" / "migrations" / "005_sync_canonical_network.sql"
MIGRATION_006_PATH = REPO_ROOT / "backend" / "migrations" / "006_stage3_schema_prep.sql"
MIGRATION_007_PATH = REPO_ROOT / "backend" / "migrations" / "007_metro_completeness.sql"
MIGRATION_008_PATH = REPO_ROOT / "backend" / "migrations" / "008_cleanup_legacy_transfers.sql"

BENGALURU_BOUNDS = (12.70, 13.27, 77.35, 77.90)  # min_lat, max_lat, min_lon, max_lon
METRO_SPEED_KMH = (12.0, 70.0)
BUS_SPEED_KMH = (5.0, 45.0)
MAX_METRO_GAP_M = 3000.0
MAX_BUS_GAP_M = 3500.0
WALK_SPEED_MPS = (0.9, 1.6)
MAX_TRANSFER_SEPARATION_M = 750.0


@pytest.fixture(scope="module")
def network_data():
    return json.loads(NETWORK_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def stops_by_id(network_data):
    return {s["id"]: s for s in network_data["stops"]}


def _documented_gap_pairs(network_data):
    pairs = set()
    for gap in network_data.get("metadata", {}).get("known_data_gaps", []):
        u, v = gap["segment"]
        for rid in gap["route_ids"]:
            pairs.add((rid, frozenset((u, v))))
    return pairs


def test_stops_unique_valid_coords_and_in_bengaluru(network_data):
    stops = network_data["stops"]
    assert stops, "Canonical network must contain stops"

    ids = [s["id"] for s in stops]
    names = [s["name"] for s in stops]
    assert not [k for k, v in Counter(ids).items() if v > 1], "Duplicate stop IDs found"
    assert not [k for k, v in Counter(names).items() if v > 1], "Duplicate stop names found"

    min_lat, max_lat, min_lon, max_lon = BENGALURU_BOUNDS
    for s in stops:
        lat, lon = s["lat"], s["lon"]
        assert isinstance(lat, (int, float)) and isinstance(lon, (int, float))
        assert math.isfinite(lat) and math.isfinite(lon)
        assert min_lat <= lat <= max_lat, f"{s['id']} latitude out of Bengaluru bounds: {lat}"
        assert min_lon <= lon <= max_lon, f"{s['id']} longitude out of Bengaluru bounds: {lon}"
        assert s["mode"] in ("bus", "metro"), f"Invalid mode for {s['id']}: {s['mode']}"


def test_no_orphan_stops_and_valid_route_references(network_data, stops_by_id):
    usage = defaultdict(int)
    for route in network_data["transit_routes"]:
        r_stops = route["stops"]
        seg_times = route["segment_travel_times"]
        assert len(r_stops) >= 2, f"Route {route['id']} must have at least 2 stops"
        assert len(seg_times) == len(r_stops) - 1, f"Mismatched segment_travel_times in {route['id']}"
        assert len(set(r_stops)) == len(r_stops), f"Duplicate stop in route {route['id']}"
        for sid in r_stops:
            assert sid in stops_by_id, f"Route {route['id']} references unknown stop {sid}"
            assert stops_by_id[sid]["mode"] == route["mode"], (
                f"Mode mismatch: stop {sid} ({stops_by_id[sid]['mode']}) on route {route['id']} ({route['mode']})"
            )
            usage[sid] += 1

    orphans = [sid for sid in stops_by_id if usage[sid] == 0]
    assert not orphans, f"Orphan stops not referenced by any route: {orphans}"


def test_segment_speeds_and_spacing_respect_thresholds_and_known_gaps(network_data, stops_by_id):
    documented_gaps = _documented_gap_pairs(network_data)
    observed_gaps = set()

    for route in network_data["transit_routes"]:
        r_stops = route["stops"]
        seg_times = route["segment_travel_times"]
        lo_kmh, hi_kmh = METRO_SPEED_KMH if route["mode"] == "metro" else BUS_SPEED_KMH
        max_gap = MAX_METRO_GAP_M if route["mode"] == "metro" else MAX_BUS_GAP_M

        for i in range(len(r_stops) - 1):
            u_id, v_id = r_stops[i], r_stops[i + 1]
            u, v = stops_by_id[u_id], stops_by_id[v_id]
            dist_m = haversine_distance_meters(u["lat"], u["lon"], v["lat"], v["lon"])
            dur_s = seg_times[i]
            assert dur_s > 0, f"Non-positive duration on {route['id']} {u_id}->{v_id}"

            speed_kmh = (dist_m / 1000.0) / (dur_s / 3600.0)
            assert lo_kmh <= speed_kmh <= hi_kmh, (
                f"Implausible speed {speed_kmh:.1f} km/h on {route['id']} {u_id}->{v_id} ({dist_m:.1f}m / {dur_s}s)"
            )

            if dist_m > max_gap:
                assert route["mode"] == "bus", (
                    f"Unexpected metro gap {dist_m:.1f}m on {route['id']} {u_id}->{v_id}"
                )
                assert (route["id"], frozenset((u_id, v_id))) in documented_gaps, (
                    f"Undocumented bus gap {dist_m:.1f}m on {route['id']} {u_id}->{v_id}"
                )
                observed_gaps.add((route["id"], frozenset((u_id, v_id))))

    # Ensure documented gaps are not stale entries that no longer match the data
    stale_gaps = documented_gaps - observed_gaps
    assert not stale_gaps, f"Stale entries in metadata.known_data_gaps: {sorted(stale_gaps)}"


def test_expected_metro_sequences_and_direction_symmetry(network_data, stops_by_id):
    rmap = {r["id"]: r for r in network_data["transit_routes"]}

    expected_purple_eb = [
        "metro_challaghatta", "metro_kengeri", "metro_kengeri_bus_terminal", "metro_pattanagere",
        "metro_jnanabharathi", "metro_rr_nagar", "metro_nayandahalli", "metro_mysuru_road",
        "metro_deepanjali_nagar", "metro_attiguppe",
        "metro_vijayanagar", "metro_hosahalli", "metro_magadi_road", "metro_city_railway",
        "metro_majestic", "metro_central_college", "metro_vidhana_soudha", "metro_cubbon_park",
        "metro_mg_road", "metro_trinity", "metro_halasuru", "metro_indiranagar",
        "metro_swami_vivekananda", "metro_baiyappanahalli", "metro_benniganahalli", "metro_kr_puram",
        "metro_singayyanapalya", "metro_garudacharpalya", "metro_hoodi", "metro_seetharampalya",
        "metro_kundalahalli", "metro_nallurhalli", "metro_sathya_sai_hospital", "metro_itpl",
        "metro_kadugodi_tree_park", "metro_hopefarm", "metro_whitefield",
    ]
    expected_green_sb = [
        "metro_madavara", "metro_chikkabidarakallu", "metro_manjunathanagara", "metro_nagasandra",
        "metro_dasarahalli", "metro_jalahalli", "metro_peenya_industry", "metro_peenya",
        "metro_goraguntepalya",
        "metro_yeshwanthpur", "metro_sandal_soap", "metro_mahalakshmi", "metro_rajajinagar",
        "metro_mahakavi_kuvempu_road", "metro_srirampura", "metro_sampige_road", "metro_majestic",
        "metro_chickpete", "metro_kr_market", "metro_national_college", "metro_lalbagh",
        "metro_south_end_circle", "metro_jayanagar", "metro_rv_road", "metro_banashankari",
        "metro_jp_nagar", "metro_yelachenahalli", "metro_konanakunte_cross", "metro_doddakallasandra",
        "metro_vajarahalli", "metro_thalaghattapura", "metro_silk_institute",
    ]
    expected_yellow_sb = [
        "metro_rv_road", "metro_ragigudda", "metro_jayadeva_hospital", "metro_btm_layout",
        "metro_central_silk_board", "metro_bommanahalli", "metro_hongasandra", "metro_kudlu_gate",
        "metro_singasandra", "metro_hosa_road", "metro_beratena_agrahara", "metro_electronic_city",
        "metro_konappana_agrahara", "metro_huskur_road", "metro_hebbagodi", "metro_bommasandra",
    ]
    expected_pink_nb = [
        "metro_kalena_agrahara", "metro_hulimavu", "metro_iim_bangalore",
        "metro_jp_nagar_4th_phase", "metro_jayadeva_hospital", "metro_suddagunte_palya",
    ]

    assert len(expected_purple_eb) == 37
    assert len(expected_green_sb) == 32
    assert len(expected_yellow_sb) == 16
    assert len(expected_pink_nb) == 6
    assert rmap["metro_purple_eastbound"]["stops"] == expected_purple_eb
    assert rmap["metro_green_southbound"]["stops"] == expected_green_sb
    assert rmap["metro_yellow_southbound"]["stops"] == expected_yellow_sb
    assert rmap["metro_pink_northbound"]["stops"] == expected_pink_nb

    # Verify unique metro station count and shared interchange nodes
    metro_stops = [s for s in network_data["stops"] if s["mode"] == "metro"]
    assert len(metro_stops) == 88
    for hub_id in ("metro_majestic", "metro_rv_road", "metro_jayadeva_hospital"):
        assert stops_by_id[hub_id]["transfer_hub"] is True
        assert "Interchange" in stops_by_id[hub_id]["line"]

    # Negative guard: no non-operational underground Pink Line or Blue Line metro stations
    forbidden_terms = (
        "dairy circle", "lakkasandra", "langford town", "rashtriya military school",
        "shivajinagar", "cantonment", "pottery town", "tannery road", "venkateshpura",
        "kadugondanahalli", "nagawara", "airport metro", "blue line",
    )
    for s in metro_stops:
        low_name = s["name"].lower()
        low_line = (s.get("line") or "").lower()
        for term in forbidden_terms:
            assert term not in low_name and term not in low_line, (
                f"Non-operational metro stop leaked into canonical network: {s['id']} ({s['name']})"
            )

    pairs = [
        ("metro_purple_eastbound", "metro_purple_westbound"),
        ("metro_green_southbound", "metro_green_northbound"),
        ("metro_yellow_southbound", "metro_yellow_northbound"),
        ("metro_pink_northbound", "metro_pink_southbound"),
        ("bmtc_500d_southbound", "bmtc_500d_northbound"),
        ("bmtc_335e_eastbound", "bmtc_335e_westbound"),
        ("bmtc_201_eastbound", "bmtc_201_westbound"),
        ("bmtc_365_southbound", "bmtc_365_northbound"),
    ]
    for fwd, rev in pairs:
        assert rmap[fwd]["stops"] == list(reversed(rmap[rev]["stops"])), f"Stop asymmetry: {fwd}/{rev}"
        assert rmap[fwd]["segment_travel_times"] == list(reversed(rmap[rev]["segment_travel_times"])), (
            f"Travel-time asymmetry: {fwd}/{rev}"
        )


def test_transfer_edges_plausible_symmetric_and_well_typed(network_data, stops_by_id):
    transfers = network_data["transfer_edges"]
    assert transfers, "Expected explicit transfer edges"
    pair_set = set()
    lo_mps, hi_mps = WALK_SPEED_MPS

    for t in transfers:
        u_id, v_id = t["from_stop"], t["to_stop"]
        assert u_id in stops_by_id and v_id in stops_by_id
        assert u_id != v_id
        assert isinstance(t.get("is_same_station"), bool), f"Missing explicit is_same_station on {u_id}->{v_id}"
        assert t.get("distance_source") in ("estimated_from_coordinates", "pedestrian_routed", "surveyed")

        u, v = stops_by_id[u_id], stops_by_id[v_id]
        hav = haversine_distance_meters(u["lat"], u["lon"], v["lat"], v["lon"])
        decl = float(t["distance_meters"])
        dur = int(t["walking_duration_sec"])

        assert decl >= hav, f"Transfer {u_id}->{v_id} distance {decl:.1f}m < Haversine {hav:.1f}m"
        assert decl <= MAX_TRANSFER_SEPARATION_M, f"Transfer {u_id}->{v_id} too long: {decl:.1f}m"
        assert dur > 0
        mps = decl / dur
        assert lo_mps <= mps <= hi_mps, f"Unrealistic transfer walk speed {mps:.2f} m/s on {u_id}->{v_id}"
        pair_set.add((u_id, v_id))

    # Every transfer edge must be bidirectional
    for u_id, v_id in pair_set:
        assert (v_id, u_id) in pair_set, f"Missing reverse transfer edge for {u_id}->{v_id}"

    # Verify repaired Whitefield/Kadugodi interchange is physically adjacent
    wf_m, wf_b = stops_by_id["metro_whitefield"], stops_by_id["bus_whitefield_ttmc"]
    assert "Kadugodi" in wf_b["name"]
    assert haversine_distance_meters(wf_m["lat"], wf_m["lon"], wf_b["lat"], wf_b["lon"]) < 120.0


def _parse_effective_varchar_limits():
    """
    Parses VARCHAR(n) column limits from 001_create_spatial_schema.sql and applies
    any ALTER TABLE ... ALTER COLUMN ... TYPE VARCHAR(n) or ADD COLUMN ... VARCHAR(n)
    changes across migrations 005 and 006.
    """
    sql_001 = MIGRATION_001_PATH.read_text(encoding="utf-8")
    limits = {}
    current_table = None
    for line in sql_001.splitlines():
        m_tbl = re.match(r"CREATE TABLE IF NOT EXISTS\s+(\w+)\s*\(", line.strip(), re.I)
        if m_tbl:
            current_table = m_tbl.group(1)
            continue
        if current_table and line.strip().startswith(");"):
            current_table = None
            continue
        if current_table:
            m_col = re.match(r"(\w+)\s+VARCHAR\((\d+)\)", line.strip(), re.I)
            if m_col:
                limits[(current_table, m_col.group(1))] = int(m_col.group(2))

    for mig_path in (MIGRATION_005_PATH, MIGRATION_006_PATH, MIGRATION_007_PATH):
        sql = mig_path.read_text(encoding="utf-8")
        for m_alt in re.finditer(
            r"ALTER TABLE\s+(\w+)\s+ALTER COLUMN\s+(\w+)\s+TYPE\s+VARCHAR\((\d+)\)",
            sql,
            re.I | re.S,
        ):
            limits[(m_alt.group(1), m_alt.group(2))] = int(m_alt.group(3))
        for m_add in re.finditer(
            r"ALTER TABLE\s+(\w+)\s+ADD COLUMN\s+(?:IF NOT EXISTS\s+)?(\w+)\s+VARCHAR\((\d+)\)",
            sql,
            re.I | re.S,
        ):
            limits[(m_add.group(1), m_add.group(2))] = int(m_add.group(3))
    return limits


def test_routes_have_explicit_short_name_and_direction(network_data):
    valid_directions = {"eastbound", "westbound", "southbound", "northbound"}
    for r in network_data["transit_routes"]:
        short_name = r.get("short_name")
        direction = r.get("direction")
        assert isinstance(short_name, str) and short_name.strip(), f"Missing short_name on {r['id']}"
        assert short_name != r["id"][:16], f"Truncated short_name on {r['id']}: {short_name}"
        assert direction in valid_directions, f"Invalid direction on {r['id']}: {direction}"
        if r["mode"] == "bus":
            assert not any(d in short_name.lower() for d in valid_directions), (
                f"BMTC short_name should be bare route number without direction: {short_name}"
            )
        else:
            assert short_name in ("Purple", "Green", "Yellow", "Pink"), f"Unexpected metro short_name: {short_name}"


def _pre_stage_3b_snapshot(network_data):
    """
    Reverts Stage 3B coordinate corrections recorded in metadata.coordinate_corrections
    so frozen historical migration 007_metro_completeness.sql can remain byte-for-byte
    intact while still verifying parity against its source state until migration 009
    is generated in Stage 3 M3C.
    """
    import copy

    snap = copy.deepcopy(network_data)
    m3b_fixes = {
        c["stop_id"]: c
        for c in snap.get("metadata", {}).get("coordinate_corrections", [])
        if c.get("stage") == "3B"
    }
    for s in snap["stops"]:
        fix = m3b_fixes.get(s["id"])
        if fix is not None:
            s["lat"] = fix["old_lat"]
            s["lon"] = fix["old_lon"]
    return snap


def test_migrations_005_006_frozen_and_007_matches_canonical_network_json(network_data):
    # Historical migrations 005 & 006 remain preserved untouched.
    for frozen_path in (MIGRATION_005_PATH, MIGRATION_006_PATH):
        assert frozen_path.exists(), f"Historical migration {frozen_path.name} must remain present"
        frozen_sql = frozen_path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(BEGIN|COMMIT)\s*;", frozen_sql, re.I | re.M)
        assert "TRUNCATE" not in frozen_sql.upper()

    # Migration 007 remains frozen as the M2 snapshot (pending M3C migration 009 for
    # Stage 3B coordinate repairs), and must match the pre-3B canonical state byte-for-byte.
    assert MIGRATION_007_PATH.exists(), "Migration 007 must exist"
    expected_sql = render_sql(_pre_stage_3b_snapshot(network_data))
    actual_sql = MIGRATION_007_PATH.read_text(encoding="utf-8")
    assert actual_sql == expected_sql, (
        "007_metro_completeness.sql drifted from the pre-Stage-3B canonical snapshot"
    )
    # Also verify render_sql produces valid SQL for the current post-3B network.json.
    current_sql = render_sql(network_data)
    assert "ON CONFLICT" in current_sql and "TRUNCATE" not in current_sql.upper()
    assert actual_sql.lstrip().startswith("--")
    assert not re.search(r"^\s*(BEGIN|COMMIT)\s*;", actual_sql, re.I | re.M)
    assert re.search(
        r"ALTER TABLE\s+transit_routes\s+ADD COLUMN IF NOT EXISTS\s+direction\s+VARCHAR\(32\);",
        actual_sql,
        re.I | re.S,
    )
    assert re.search(
        r"ALTER TABLE\s+transfer_edges\s+ALTER COLUMN\s+id\s+TYPE\s+VARCHAR\(128\);",
        actual_sql,
        re.I | re.S,
    )
    assert re.search(
        r"ALTER TABLE\s+transfer_edges\s+ADD COLUMN IF NOT EXISTS\s+internal_metro_transfer\s+BOOLEAN\s+NOT NULL\s+DEFAULT\s+FALSE;",
        actual_sql,
        re.I | re.S,
    )
    assert "ON CONFLICT" in actual_sql
    assert "TRUNCATE" not in actual_sql.upper()

    # Only one DELETE is allowed, and it must be strictly scoped to canonical routes/segments
    deletes = re.findall(r"DELETE\s+FROM\s+[^;]+;", actual_sql, re.I | re.S)
    assert len(deletes) == 1, f"Expected exactly 1 scoped DELETE statement, found {len(deletes)}"
    del_stmt = deletes[0]
    assert del_stmt.upper().startswith("DELETE FROM TRANSIT_SEGMENTS")
    assert "WHERE route_id IN (" in del_stmt
    assert "AND id NOT IN (" in del_stmt


def test_migration_007_respects_postgres_schema_constraints(network_data, stops_by_id):
    """
    Validates generated IDs, strings, PK uniqueness, and FK references against the
    effective PostgreSQL VARCHAR(n) limits from migrations 001 + 005 + 006 + 007 (no Docker needed).
    """
    limits = _parse_effective_varchar_limits()
    assert limits[("transit_segments", "id")] == 128
    assert limits[("transfer_edges", "id")] == 128
    assert limits[("transit_routes", "direction")] == 32

    stops = network_data["stops"]
    routes = network_data["transit_routes"]
    transfers = network_data["transfer_edges"]
    route_ids = set()
    stop_ids = set()

    for s in stops:
        assert s["id"] not in stop_ids, f"Duplicate stop PK: {s['id']}"
        stop_ids.add(s["id"])
        assert len(s["id"]) <= limits[("transit_stops", "id")]
        assert len(s["name"]) <= limits[("transit_stops", "name")]
        assert len(s["mode"]) <= limits[("transit_stops", "mode")]
        if s.get("line"):
            assert len(s["line"]) <= limits[("transit_stops", "line_name")]

    seg_ids = set()
    for r in routes:
        assert r["id"] not in route_ids, f"Duplicate route PK: {r['id']}"
        route_ids.add(r["id"])
        short_name = r["short_name"]
        assert len(r["id"]) <= limits[("transit_routes", "id")]
        assert len(short_name) <= limits[("transit_routes", "short_name")]
        assert len(r["direction"]) <= limits[("transit_routes", "direction")]
        assert len(r["name"]) <= limits[("transit_routes", "long_name")]
        assert len(r["mode"]) <= limits[("transit_routes", "mode")]
        assert len(r["agency"]) <= limits[("transit_routes", "agency")]
        assert len(r["fare_tier"]) <= limits[("transit_routes", "fare_tier")]

        r_stops = r["stops"]
        for i in range(len(r_stops) - 1):
            u_id, v_id = r_stops[i], r_stops[i + 1]
            seg_id = f"{r['id']}_{i}_{u_id}_{v_id}"
            assert seg_id not in seg_ids, f"Duplicate segment PK: {seg_id}"
            seg_ids.add(seg_id)
            assert len(seg_id) <= limits[("transit_segments", "id")], (
                f"Segment ID exceeds PostgreSQL VARCHAR({limits[('transit_segments', 'id')]}): "
                f"len={len(seg_id)} {seg_id}"
            )
            # Foreign keys
            assert r["id"] in route_ids
            assert u_id in stops_by_id and v_id in stops_by_id

    transfer_ids = set()
    for t in transfers:
        tid = f"trans_{t['from_stop']}_{t['to_stop']}"
        assert tid not in transfer_ids, f"Duplicate transfer PK: {tid}"
        transfer_ids.add(tid)
        assert len(tid) <= limits[("transfer_edges", "id")]
        assert t["from_stop"] in stops_by_id and t["to_stop"] in stops_by_id
        is_internal = bool(
            t.get("internal_metro_transfer") is True
            or (t.get("metadata") or {}).get("internal_metro_transfer") is True
        )
        if is_internal:
            assert stops_by_id[t["from_stop"]]["mode"] == "metro"
            assert stops_by_id[t["to_stop"]]["mode"] == "metro"


def test_migration_007_stale_segment_cleanup_is_scoped_and_idempotent(network_data, tmp_path):
    """
    Executes the exact scoped DELETE clause from migration 007 against SQLite to prove:
    - Obsolete segments on canonical routes (e.g., old KR Puram -> ITPL) are removed.
    - Unrelated custom routes and their segments are preserved untouched.
    - Running the cleanup a second time removes 0 rows (idempotent).
    """
    db_path = tmp_path / "stale_cleanup.db"
    repo = SpatialDatabaseRepository(db_path=str(db_path))
    repo.seed_from_json(str(NETWORK_PATH))

    sql_007 = MIGRATION_007_PATH.read_text(encoding="utf-8")
    del_stmt = re.search(r"DELETE\s+FROM\s+transit_segments\s+WHERE[^;]+;", sql_007, re.I | re.S).group(0)

    expected_canonical_segs = sum(len(r["stops"]) - 1 for r in network_data["transit_routes"])

    with repo.get_connection() as conn:
        # Insert an obsolete segment on a canonical route
        conn.execute(
            "INSERT INTO transit_segments VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
            ("metro_purple_eastbound_old_kr_puram_itpl", "metro_purple_eastbound", "metro_kr_puram", "metro_itpl", 8, 200, 6903.7, 4.5),
        )
        # Insert an unrelated non-canonical route and segment
        conn.execute(
            "INSERT INTO transit_routes (id, short_name, direction, long_name, mode, agency, fare_tier, headway_seconds) VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
            ("custom_feeder_99", "CF-99", "eastbound", "Custom Unrelated Feeder", "bus", "BMTC", "ordinary", 600),
        )
        conn.execute(
            "INSERT INTO transit_segments VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
            ("custom_feeder_99_0_a_b", "custom_feeder_99", "bus_majestic_kbs", "bus_corporation", 0, 300, 2100.0, 2.5),
        )
        conn.commit()

        # First execution removes only the 1 obsolete canonical-route segment
        cur1 = conn.execute(del_stmt)
        assert cur1.rowcount == 1
        # Second execution is a no-op (idempotent)
        cur2 = conn.execute(del_stmt)
        assert cur2.rowcount == 0

        remaining_ids = {r[0] for r in conn.execute("SELECT id FROM transit_segments;").fetchall()}
        assert "metro_purple_eastbound_old_kr_puram_itpl" not in remaining_ids
        assert "custom_feeder_99_0_a_b" in remaining_ids
        assert len(remaining_ids) == expected_canonical_segs + 1


def test_migration_008_removes_only_exact_10_legacy_transfers_and_is_idempotent(network_data, tmp_path):
    """
    Validates migration 008 deletes ONLY the exact 10 legacy transfer IDs seeded by
    migration 002 (no wildcard/prefix deletes), preserves all 22 canonical trans_*
    edges and unrelated custom transfers, and is safe to re-run.
    """
    assert MIGRATION_008_PATH.exists(), "Migration 008 must exist"
    sql_008 = MIGRATION_008_PATH.read_text(encoding="utf-8")
    assert not re.search(r"^\s*(BEGIN|COMMIT)\s*;", sql_008, re.I | re.M)
    assert "TRUNCATE" not in sql_008.upper()
    assert "LIKE" not in sql_008.upper()

    deletes = re.findall(r"DELETE\s+FROM\s+[^;]+;", sql_008, re.I | re.S)
    assert len(deletes) == 1
    del_stmt = deletes[0]
    assert del_stmt.upper().startswith("DELETE FROM TRANSFER_EDGES")
    assert "WHERE id IN (" in del_stmt

    expected_legacy_ids = [
        "transfer_majestic_m2b",
        "transfer_majestic_b2m",
        "transfer_indiranagar_m2b",
        "transfer_indiranagar_b2m",
        "transfer_kr_puram_m2b",
        "transfer_kr_puram_b2m",
        "transfer_banashankari_m2b",
        "transfer_banashankari_b2m",
        "transfer_whitefield_m2b",
        "transfer_whitefield_b2m",
    ]
    quoted_ids = re.findall(r"'([^']+)'", del_stmt)
    assert quoted_ids == expected_legacy_ids

    db_path = tmp_path / "legacy_xfer_cleanup.db"
    repo = SpatialDatabaseRepository(db_path=str(db_path))
    repo.seed_from_json(str(NETWORK_PATH))

    with repo.get_connection() as conn:
        for tid in expected_legacy_ids:
            conn.execute(
                "INSERT INTO transfer_edges VALUES (?, ?, ?, ?, ?, ?, ?);",
                (tid, "metro_majestic", "bus_majestic_kbs", 220.0, 183, 0, 0),
            )
        conn.execute(
            "INSERT INTO transfer_edges VALUES (?, ?, ?, ?, ?, ?, ?);",
            ("transfer_custom_keep_me", "metro_majestic", "bus_majestic_kbs", 300.0, 250, 0, 0),
        )
        conn.commit()

        cur1 = conn.execute(del_stmt)
        assert cur1.rowcount == 10
        cur2 = conn.execute(del_stmt)
        assert cur2.rowcount == 0

        remaining = {r[0] for r in conn.execute("SELECT id FROM transfer_edges;").fetchall()}
        assert not (remaining & set(expected_legacy_ids))
        assert "transfer_custom_keep_me" in remaining
        assert len(remaining) == len(network_data["transfer_edges"]) + 1


def test_auto_generated_transfers_are_valid_symmetric_and_non_duplicate(network_data, stops_by_id):
    """
    Validates runtime auto-generated transfers created by build_multimodal_graph_from_network.

    Explicit canonical transfers live in data/bengaluru/network.json["transfer_edges"]
    (curated interchange pairs, using ceil(haversine * 1.15 / 5) * 5 m estimates).
    Automatic transfers (edge_id prefix 'auto_transfer_') are synthesized dynamically at
    graph-build time for unlinked cross-modal or hub stop pairs within 350 m straight-line
    (using round(haversine * 1.20, 1) m and max(30, int(dist / 1.2)) s).
    """
    network = TransitNetwork(str(NETWORK_PATH))
    graph = build_multimodal_graph_from_network(network)

    explicit_pairs = set()
    auto_edges = {}
    lo_mps, hi_mps = WALK_SPEED_MPS

    for edges in graph.adjacency.values():
        for e in edges:
            if e.edge_type.value != "transfer":
                continue
            pair = (e.from_node, e.to_node)
            if e.edge_id.startswith("auto_transfer_"):
                assert pair not in auto_edges, f"Duplicate auto transfer: {pair}"
                assert e.metadata.get("internal_metro_transfer") is not True
                auto_edges[pair] = e
            else:
                assert pair not in explicit_pairs, f"Duplicate explicit transfer: {pair}"
                explicit_pairs.add(pair)

    # No overlap between explicit and automatically generated transfers
    overlap = explicit_pairs & set(auto_edges)
    assert not overlap, f"Duplicate explicit + auto transfer pairs: {sorted(overlap)}"

    for (u_id, v_id), e in auto_edges.items():
        assert u_id in stops_by_id and v_id in stops_by_id
        assert u_id != v_id
        assert (v_id, u_id) in auto_edges, f"Asymmetric auto transfer: {u_id}->{v_id}"

        u, v = stops_by_id[u_id], stops_by_id[v_id]
        hav = haversine_distance_meters(u["lat"], u["lon"], v["lat"], v["lon"])
        assert hav <= 350.0, f"Auto transfer {u_id}->{v_id} exceeds 350m threshold: {hav:.1f}m"
        assert e.distance_meters >= hav
        expected_dist = round(hav * 1.20, 1)
        expected_dur = max(30, int(expected_dist / 1.2))
        assert e.distance_meters == expected_dist
        assert e.base_duration_sec == expected_dur
        mps = e.distance_meters / e.base_duration_sec
        assert lo_mps <= mps <= hi_mps

    # Confirm the expected Graphite India <-> Nallurhalli and Tin Factory <-> Benniganahalli
    # interchanges are valid and symmetric.
    assert ("bus_graphite_india", "metro_nallurhalli") in auto_edges
    assert ("metro_nallurhalli", "bus_graphite_india") in auto_edges
    assert ("bus_tin_factory", "metro_benniganahalli") in auto_edges
    assert ("metro_benniganahalli", "bus_tin_factory") in auto_edges


def test_sqlite_seed_uses_real_distances_and_is_idempotent(network_data, stops_by_id, tmp_path):
    db_path = tmp_path / "integrity_test.db"
    repo = SpatialDatabaseRepository(db_path=str(db_path))

    repo.seed_from_json(str(NETWORK_PATH))
    stats_first = repo.get_database_stats()

    # Re-seed must be completely idempotent (no duplicate stops, routes, segments, transfers, or R-Tree rows)
    repo.seed_from_json(str(NETWORK_PATH))
    stats_second = repo.get_database_stats()

    expected_segments = sum(len(r["stops"]) - 1 for r in network_data["transit_routes"])
    assert stats_first == stats_second == {
        "total_stops": len(network_data["stops"]),
        "total_routes": len(network_data["transit_routes"]),
        "total_segments": expected_segments,
        "total_transfers": len(network_data["transfer_edges"]),
    }

    with repo.get_connection() as conn:
        rtree_count = conn.execute("SELECT COUNT(*) FROM idx_stops_spatial;").fetchone()[0]
        assert rtree_count == len(network_data["stops"])

        # Segment distances must match real Haversine separation, not hardcoded 1200.0
        rows = conn.execute(
            "SELECT from_stop_id, to_stop_id, distance_meters FROM transit_segments;"
        ).fetchall()
        for row in rows:
            u, v = stops_by_id[row["from_stop_id"]], stops_by_id[row["to_stop_id"]]
            expected_m = round(haversine_distance_meters(u["lat"], u["lon"], v["lat"], v["lon"]), 2)
            assert row["distance_meters"] == pytest.approx(expected_m, abs=0.05)

        # Routes must store explicit short_name and direction (no truncated IDs)
        route_rows = {
            r["id"]: (r["short_name"], r["direction"])
            for r in conn.execute("SELECT id, short_name, direction FROM transit_routes;").fetchall()
        }
        for r in network_data["transit_routes"]:
            assert route_rows[r["id"]] == (r["short_name"], r["direction"])

        # Transfer edges must include internal_metro_transfer column defaulting to 0
        t_rows = conn.execute("SELECT internal_metro_transfer FROM transfer_edges;").fetchall()
        assert len(t_rows) == len(network_data["transfer_edges"])
        assert all(r["internal_metro_transfer"] == 0 for r in t_rows)


def test_sqlite_legacy_schema_upgrades_additively(tmp_path):
    """
    Opens a pre-Stage-3 SQLite database lacking direction and internal_metro_transfer
    columns and verifies SpatialDatabaseRepository upgrades it without data loss.
    """
    db_path = tmp_path / "legacy_pre_stage3.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE transit_routes (
            id TEXT PRIMARY KEY,
            short_name TEXT NOT NULL,
            long_name TEXT NOT NULL,
            mode TEXT NOT NULL,
            agency TEXT NOT NULL,
            fare_tier TEXT NOT NULL,
            headway_seconds INTEGER NOT NULL DEFAULT 360,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE transfer_edges (
            id TEXT PRIMARY KEY,
            from_stop_id TEXT NOT NULL,
            to_stop_id TEXT NOT NULL,
            walking_distance_meters REAL NOT NULL,
            walking_duration_sec INTEGER NOT NULL,
            is_same_station INTEGER DEFAULT 0
        );
        """
    )
    conn.execute(
        "INSERT INTO transit_routes (id, short_name, long_name, mode, agency, fare_tier, headway_seconds) VALUES (?, ?, ?, ?, ?, ?, ?);",
        ("custom_route", "CR-1", "Legacy Custom Route", "bus", "BMTC", "ordinary", 600),
    )
    conn.commit()
    conn.close()

    repo = SpatialDatabaseRepository(db_path=str(db_path))
    with repo.get_connection() as conn:
        r_cols = {r[1] for r in conn.execute("PRAGMA table_info(transit_routes);").fetchall()}
        t_cols = {r[1] for r in conn.execute("PRAGMA table_info(transfer_edges);").fetchall()}
        assert "direction" in r_cols
        assert "internal_metro_transfer" in t_cols
        row = conn.execute("SELECT short_name, direction FROM transit_routes WHERE id='custom_route';").fetchone()
        assert row["short_name"] == "CR-1"
        assert row["direction"] is None


def _brute_force_auto_pairs(stop_items, threshold_m=AUTO_TRANSFER_MAX_METERS):
    out = []
    for i in range(len(stop_items)):
        s1 = stop_items[i]
        h1 = bool(s1.get("transfer_hub"))
        for j in range(i + 1, len(stop_items)):
            s2 = stop_items[j]
            if s1["mode"] != s2["mode"] or h1 or s2.get("transfer_hub"):
                d = haversine_distance_meters(s1["lat"], s1["lon"], s2["lat"], s2["lon"])
                if d <= threshold_m:
                    out.append((s1["id"], s2["id"], d))
    return out


def test_spatial_grid_auto_transfers_match_brute_force_and_are_deterministic(network_data):
    # 1. Canonical 84-stop dataset
    real_grid = [(u["id"], v["id"], d) for u, v, d in find_auto_transfer_pairs(network_data["stops"])]
    real_bf = _brute_force_auto_pairs(network_data["stops"])
    assert real_grid == real_bf

    # 2. Edge-boundary cases directly straddling grid cell lines (lat and lon)
    lat_step = AUTO_TRANSFER_MAX_METERS / 110500.0
    lon_step = AUTO_TRANSFER_MAX_METERS / (111000.0 * math.cos(math.radians(13.0)))
    boundary_lat = 4096 * lat_step
    boundary_lon = 24000 * lon_step
    boundary_stops = [
        {"id": "m_lat_a", "mode": "metro", "lat": boundary_lat - 0.00001, "lon": boundary_lon, "transfer_hub": False},
        {"id": "b_lat_in", "mode": "bus", "lat": boundary_lat + 0.00310, "lon": boundary_lon, "transfer_hub": False},
        {"id": "b_lat_out", "mode": "bus", "lat": boundary_lat + 0.00330, "lon": boundary_lon, "transfer_hub": False},
        {"id": "m_lon_a", "mode": "metro", "lat": boundary_lat + 0.05, "lon": boundary_lon - 0.00001, "transfer_hub": False},
        {"id": "b_lon_in", "mode": "bus", "lat": boundary_lat + 0.05, "lon": boundary_lon + 0.00315, "transfer_hub": False},
        {"id": "b_lon_out", "mode": "bus", "lat": boundary_lat + 0.05, "lon": boundary_lon + 0.00340, "transfer_hub": False},
        # Same-mode non-hub pair close together must NOT auto-link
        {"id": "b_same_1", "mode": "bus", "lat": 12.95, "lon": 77.60, "transfer_hub": False},
        {"id": "b_same_2", "mode": "bus", "lat": 12.9505, "lon": 77.6005, "transfer_hub": False},
    ]
    assert [(u["id"], v["id"], d) for u, v, d in find_auto_transfer_pairs(boundary_stops)] == _brute_force_auto_pairs(boundary_stops)

    # 3. Dense cluster inside a single cell (all 20 stops within ~100 m)
    cluster_stops = [
        {
            "id": f"c_{i}",
            "mode": "metro" if i % 2 == 0 else "bus",
            "lat": 12.9756 + (i % 5) * 0.00015,
            "lon": 77.5728 + (i // 5) * 0.00015,
            "transfer_hub": (i % 7 == 0),
        }
        for i in range(20)
    ]
    c_grid = [(u["id"], v["id"], d) for u, v, d in find_auto_transfer_pairs(cluster_stops)]
    assert c_grid == _brute_force_auto_pairs(cluster_stops)
    # Repeat call yields identical order (deterministic)
    assert c_grid == [(u["id"], v["id"], d) for u, v, d in find_auto_transfer_pairs(cluster_stops)]

    # 4. Random coordinates across Bengaluru bounds (multiple seeds)
    for seed in (7, 42, 99):
        rng = random.Random(seed)
        rand_stops = [
            {
                "id": f"r_{i}",
                "mode": "metro" if i % 8 == 0 else "bus",
                "lat": rng.uniform(12.80, 13.15),
                "lon": rng.uniform(77.45, 77.80),
                "transfer_hub": (i % 15 == 0),
            }
            for i in range(250)
        ]
        assert [(u["id"], v["id"], d) for u, v, d in find_auto_transfer_pairs(rand_stops)] == _brute_force_auto_pairs(rand_stops)
