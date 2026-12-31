"""Unit tests for the deterministic BMTC GTFS compiler (M3C)."""
import csv
import io
import json
import zipfile
from pathlib import Path

import pytest

from scripts.bmtc_gtfs_compiler import (
    classify_fare_tier,
    compile_gtfs_snapshot,
    normalize_direction_from_endpoints,
    normalize_public_route_number,
)


def _write_synthetic_gtfs_zip(zip_path: Path, tables: dict[str, list[dict[str, str]]]) -> None:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname, rows in tables.items():
            buf = io.StringIO()
            fieldnames = list(rows[0].keys())
            w = csv.DictWriter(buf, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(rows)
            zf.writestr(fname, buf.getvalue())


def _sample_network_json(path: Path) -> None:
    data = {
        "metadata": {"city": "Bengaluru"},
        "stops": [
            {"id": "bus_hebbal_flyover", "name": "Hebbal Flyover", "mode": "bus", "lat": 13.0389, "lon": 77.5896},
            {"id": "bus_central_silk_board", "name": "Central Silk Board", "mode": "bus", "lat": 12.9172, "lon": 77.6227},
            {"id": "bus_majestic_kbs", "name": "Majestic KBS", "mode": "bus", "lat": 12.9772, "lon": 77.5713},
            {"id": "bus_whitefield_ttmc", "name": "Kadugodi Bus Station", "mode": "bus", "lat": 12.9957, "lon": 77.7583},
            {"id": "bus_banashankari_ttmc", "name": "Banashankari", "mode": "bus", "lat": 12.9158, "lon": 77.5739},
            {"id": "bus_indiranagar_100ft", "name": "Indiranagar", "mode": "bus", "lat": 12.9745, "lon": 77.6415},
            {"id": "bus_corporation", "name": "Corporation", "mode": "bus", "lat": 12.9660, "lon": 77.5870},
            {"id": "bus_jayadeva_hospital", "name": "Jayadeva Hospital", "mode": "bus", "lat": 12.9181, "lon": 77.5979},
        ],
        "transit_routes": [
            {
                "id": "bmtc_500d_southbound", "short_name": "500-D", "direction": "southbound",
                "name": "BMTC 500-D", "mode": "bus", "fare_tier": "bmtc_ordinary",
                "stops": ["bus_hebbal_flyover", "bus_central_silk_board"],
            },
            {
                "id": "bmtc_335e_eastbound", "short_name": "335-E", "direction": "eastbound",
                "name": "BMTC 335-E", "mode": "bus", "fare_tier": "bmtc_vajra",
                "stops": ["bus_majestic_kbs", "bus_whitefield_ttmc"],
            },
            {
                "id": "bmtc_201_eastbound", "short_name": "201", "direction": "eastbound",
                "name": "BMTC 201", "mode": "bus", "fare_tier": "bmtc_ordinary",
                "stops": ["bus_banashankari_ttmc", "bus_indiranagar_100ft"],
            },
            {
                "id": "bmtc_365_southbound", "short_name": "365", "direction": "southbound",
                "name": "BMTC 365", "mode": "bus", "fare_tier": "bmtc_ordinary",
                "stops": ["bus_majestic_kbs", "bus_corporation", "bus_jayadeva_hospital"],
            },
        ],
        "transfer_edges": [],
    }
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


@pytest.mark.parametrize(
    "desc,expected_tier,expected_conf",
    [
        ("Mobile ticketing; Ordinary", "bmtc_ordinary", "high"),
        ("Ordinary; Ordinary Express", "bmtc_ordinary", "high"),
        ("Mobile ticketing; Vajra", "bmtc_vajra", "high"),
        ("Vajra", "bmtc_vajra", "high"),
        ("Mobile ticketing; Vajra; Vayu Vajra", "uncertain", "low"),
        ("Mobile ticketing; Vayu Vajra", "uncertain", "low"),
        ("Mobile ticketing; Ordinary; Vajra", "uncertain", "low"),
        ("Express Vistara; Mobile ticketing", "uncertain", "low"),
        ("", "uncertain", "low"),
    ],
)
def test_fare_tier_classification_explicit_and_flags_ambiguous(desc, expected_tier, expected_conf):
    tier, conf, _ = classify_fare_tier(desc)
    assert tier == expected_tier
    assert conf == expected_conf


def test_direction_and_route_number_normalization():
    assert normalize_direction_from_endpoints(13.03, 77.59, 12.92, 77.62) == "southbound"
    assert normalize_direction_from_endpoints(12.92, 77.62, 13.03, 77.59) == "northbound"
    assert normalize_direction_from_endpoints(12.97, 77.57, 12.99, 77.75) == "eastbound"
    assert normalize_direction_from_endpoints(12.99, 77.75, 12.97, 77.57) == "westbound"
    assert normalize_public_route_number("  v-335e ") == "V-335E"
    assert normalize_public_route_number("201-g") == "201-G"
    assert normalize_public_route_number("500-d") != normalize_public_route_number("V-500D")


def test_compiler_validation_variants_geometry_and_determinism(tmp_path):
    gtfs_zip = tmp_path / "synthetic_bmtc.zip"
    net_json = tmp_path / "network.json"
    _sample_network_json(net_json)

    _write_synthetic_gtfs_zip(
        gtfs_zip,
        {
            "feed_info.txt": [
                {"feed_version": "test-20261228", "feed_start_date": "20261228", "feed_end_date": "20271228"}
            ],
            "stops.txt": [
                {"stop_id": "s_heb", "stop_name": "Hebbala", "stop_lat": "13.0389", "stop_lon": "77.5896"},
                {"stop_id": "s_mar", "stop_name": "Marathahalli", "stop_lat": "12.9562", "stop_lon": "77.7011"},
                {"stop_id": "s_csb", "stop_name": "Central Silk Board", "stop_lat": "12.9172", "stop_lon": "77.6227"},
                {"stop_id": "s_alt", "stop_name": "Agara", "stop_lat": "12.9240", "stop_lon": "77.6480"},
                {"stop_id": "s_dom", "stop_name": "Domlur", "stop_lat": "12.9610", "stop_lon": "77.6387"},
                {"stop_id": "s_sri", "stop_name": "Srinagara", "stop_lat": "12.9420", "stop_lon": "77.5520"},
                {"stop_id": "s_bsk", "stop_name": "Banashankari", "stop_lat": "12.9158", "stop_lon": "77.5739"},
                {"stop_id": "s_jbn", "stop_name": "Jeevanbheema Nagara", "stop_lat": "12.9680", "stop_lon": "77.6540"},
                {"stop_id": "s_bad", "stop_name": "Malformed", "stop_lat": "bad_lat", "stop_lon": "77.59"},
                {"stop_id": "s_heb", "stop_name": "Hebbala Dup", "stop_lat": "13.0390", "stop_lon": "77.5897"},
            ],
            "routes.txt": [
                {"route_id": "r_500d", "agency_id": "BMTC", "route_short_name": "500-D", "route_long_name": "Hebbal - CSB", "route_desc": "Mobile ticketing; Ordinary"},
                {"route_id": "r_201", "agency_id": "BMTC", "route_short_name": "201", "route_long_name": "Domlur - Srinagara", "route_desc": "Ordinary"},
                {"route_id": "r_201g", "agency_id": "BMTC", "route_short_name": "201-G", "route_long_name": "Banashankari - JBN", "route_desc": "Ordinary"},
                {"route_id": "r_v335e", "agency_id": "BMTC", "route_short_name": "V-335E", "route_long_name": "KBS - Kadugodi", "route_desc": "Mobile ticketing; Vajra; Vayu Vajra"},
            ],
            "shapes.txt": [
                {"shape_id": "sh_500d", "shape_pt_lat": "13.0389", "shape_pt_lon": "77.5896", "shape_pt_sequence": "0"},
                {"shape_id": "sh_500d", "shape_pt_lat": "12.9562", "shape_pt_lon": "77.7011", "shape_pt_sequence": "1"},
                {"shape_id": "sh_500d", "shape_pt_lat": "12.9172", "shape_pt_lon": "77.6227", "shape_pt_sequence": "2"},
            ],
            "trips.txt": [
                # Primary 500-D variant (2 trips, valid shape)
                {"route_id": "r_500d", "trip_id": "t_500d_1", "trip_headsign": "Silk Board", "direction_id": "0", "shape_id": "sh_500d"},
                {"route_id": "r_500d", "trip_id": "t_500d_2", "trip_headsign": "Silk Board", "direction_id": "0", "shape_id": "sh_500d"},
                # Secondary 500-D variant (1 trip, NO shape -> geometry_status='unavailable', not fabricated)
                {"route_id": "r_500d", "trip_id": "t_500d_var", "trip_headsign": "Silk Board", "direction_id": "0", "shape_id": ""},
                # Bad FK route
                {"route_id": "r_missing", "trip_id": "t_bad_fk", "trip_headsign": "Nowhere", "direction_id": "0", "shape_id": ""},
                # Only 1 stop -> rejected
                {"route_id": "r_500d", "trip_id": "t_one_stop", "trip_headsign": "Short", "direction_id": "0", "shape_id": ""},
                # Duplicate stop_sequence -> rejected
                {"route_id": "r_500d", "trip_id": "t_dup_seq", "trip_headsign": "DupSeq", "direction_id": "0", "shape_id": ""},
                # Negative duration -> rejected
                {"route_id": "r_500d", "trip_id": "t_neg_dur", "trip_headsign": "Neg", "direction_id": "0", "shape_id": ""},
                # Implausible fast speed -> accepted with warning
                {"route_id": "r_201", "trip_id": "t_201", "trip_headsign": "Srinagara", "direction_id": "0", "shape_id": "sh_missing"},
                # 201-G distinct from 201
                {"route_id": "r_201g", "trip_id": "t_201g", "trip_headsign": "JBN", "direction_id": "0", "shape_id": ""},
                # V-335E ambiguous tier
                {"route_id": "r_v335e", "trip_id": "t_v335e", "trip_headsign": "Kadugodi", "direction_id": "0", "shape_id": ""},
            ],
            "stop_times.txt": [
                {"trip_id": "t_500d_1", "arrival_time": "08:00:00", "departure_time": "08:00:00", "stop_id": "s_heb", "stop_sequence": "1"},
                {"trip_id": "t_500d_1", "arrival_time": "08:40:00", "departure_time": "08:40:00", "stop_id": "s_mar", "stop_sequence": "2"},
                {"trip_id": "t_500d_1", "arrival_time": "09:20:00", "departure_time": "09:20:00", "stop_id": "s_csb", "stop_sequence": "3"},
                {"trip_id": "t_500d_2", "arrival_time": "10:00:00", "departure_time": "10:00:00", "stop_id": "s_heb", "stop_sequence": "1"},
                {"trip_id": "t_500d_2", "arrival_time": "10:42:00", "departure_time": "10:42:00", "stop_id": "s_mar", "stop_sequence": "2"},
                {"trip_id": "t_500d_2", "arrival_time": "11:22:00", "departure_time": "11:22:00", "stop_id": "s_csb", "stop_sequence": "3"},
                {"trip_id": "t_500d_var", "arrival_time": "08:00:00", "departure_time": "08:00:00", "stop_id": "s_heb", "stop_sequence": "1"},
                {"trip_id": "t_500d_var", "arrival_time": "08:45:00", "departure_time": "08:45:00", "stop_id": "s_alt", "stop_sequence": "2"},
                {"trip_id": "t_500d_var", "arrival_time": "09:05:00", "departure_time": "09:05:00", "stop_id": "s_csb", "stop_sequence": "3"},
                {"trip_id": "t_one_stop", "arrival_time": "08:00:00", "departure_time": "08:00:00", "stop_id": "s_heb", "stop_sequence": "1"},
                {"trip_id": "t_dup_seq", "arrival_time": "08:00:00", "departure_time": "08:00:00", "stop_id": "s_heb", "stop_sequence": "1"},
                {"trip_id": "t_dup_seq", "arrival_time": "08:10:00", "departure_time": "08:10:00", "stop_id": "s_csb", "stop_sequence": "1"},
                {"trip_id": "t_neg_dur", "arrival_time": "08:10:00", "departure_time": "08:10:00", "stop_id": "s_heb", "stop_sequence": "1"},
                {"trip_id": "t_neg_dur", "arrival_time": "08:05:00", "departure_time": "08:05:00", "stop_id": "s_csb", "stop_sequence": "2"},
                # 201: ~9.6 km in 1 minute -> implausible speed warning
                {"trip_id": "t_201", "arrival_time": "08:00:00", "departure_time": "08:00:00", "stop_id": "s_dom", "stop_sequence": "1"},
                {"trip_id": "t_201", "arrival_time": "08:01:00", "departure_time": "08:01:00", "stop_id": "s_sri", "stop_sequence": "2"},
                # 201-G
                {"trip_id": "t_201g", "arrival_time": "08:00:00", "departure_time": "08:00:00", "stop_id": "s_bsk", "stop_sequence": "1"},
                {"trip_id": "t_201g", "arrival_time": "08:40:00", "departure_time": "08:40:00", "stop_id": "s_jbn", "stop_sequence": "2"},
                # V-335E
                {"trip_id": "t_v335e", "arrival_time": "08:00:00", "departure_time": "08:00:00", "stop_id": "s_dom", "stop_sequence": "1"},
                {"trip_id": "t_v335e", "arrival_time": "08:30:00", "departure_time": "08:30:00", "stop_id": "s_mar", "stop_sequence": "2"},
                # Orphan FK stop_time
                {"trip_id": "t_ghost", "arrival_time": "08:00:00", "departure_time": "08:00:00", "stop_id": "s_heb", "stop_sequence": "1"},
                {"trip_id": "t_201g", "arrival_time": "09:00:00", "departure_time": "09:00:00", "stop_id": "s_bad", "stop_sequence": "3"},
            ],
        },
    )

    out1 = tmp_path / "run1"
    out2 = tmp_path / "run2"
    m1 = compile_gtfs_snapshot(gtfs_zip, net_json, out1)
    m2 = compile_gtfs_snapshot(gtfs_zip, net_json, out2)

    # Determinism: byte-for-byte identical outputs across runs
    assert m1 == m2
    for fname in (
        "manifest.json",
        "stops_report.json",
        "route_patterns_summary.json",
        "existing_corridor_proposals.json",
        "candidate_geometries.json",
    ):
        assert (out1 / fname).read_text(encoding="utf-8") == (out2 / fname).read_text(encoding="utf-8")

    # Foreign-key & sequence rejections recorded
    assert m1["rejections"]["stop:malformed_coordinate"] == 1
    assert m1["rejections"]["stop:duplicate_stop_id"] == 1
    assert m1["rejections"]["trip:fk_missing_route"] == 1
    assert m1["rejections"]["trip:fewer_than_2_stops"] == 1
    assert m1["rejections"]["trip:duplicate_stop_sequence"] == 1
    assert m1["rejections"]["trip:negative_segment_duration"] == 1
    assert m1["rejections"]["stop_time:fk_missing_trip"] == 1
    assert m1["rejections"]["stop_time:fk_missing_stop"] == 1
    assert m1["warnings"]["trip:missing_or_invalid_shape"] == 1
    assert m1["warnings"]["trip:implausible_segment_speed"] == 1
    assert m1["warnings"]["trip:fewer_than_5_stops"] == 6

    # Route variant detection & non-fabricated geometry
    pats = json.loads((out1 / "route_patterns_summary.json").read_text(encoding="utf-8"))["patterns"]
    p_500d = [p for p in pats if p["gtfs_route_id"] == "r_500d"]
    assert len(p_500d) == 2
    assert p_500d[0]["trip_count"] == 2 and p_500d[0]["is_primary_in_direction"] is True
    assert p_500d[0]["geometry_status"] == "available" and p_500d[0]["shape_id"] == "sh_500d"
    assert p_500d[1]["trip_count"] == 1 and p_500d[1]["is_primary_in_direction"] is False
    assert p_500d[1]["geometry_status"] == "unavailable" and p_500d[1]["shape_id"] is None

    # Existing corridor proposals preserve identity, assign distinct new IDs for 201/201-G,
    # and keep V-335E uncertain per M3C Decisions 2 & 3.
    props = {
        c["corridor_label"]: c
        for c in json.loads((out1 / "existing_corridor_proposals.json").read_text(encoding="utf-8"))["corridors"]
    }
    assert props["500-D"]["status"] == "identity_match_expand_stops"

    p201 = props["201"]
    assert p201["status"] == "identity_conflict_new_ids_proposed"
    assert p201["legacy_identity_status"] == "unresolved_deprecated_pending_m3d"
    assert p201["existing_routes"][0]["id"] == "bmtc_201_eastbound"
    assert p201["existing_routes"][0]["legacy_status"] == "unresolved_deprecated_pending_m3d"
    new_201_ids = p201["proposed_new_route_ids"]
    assert set(new_201_ids) == {"r_201", "r_201g"}
    all_proposed = [
        d["proposed_cityflow_route_id"]
        for c in p201["gtfs_candidates"]
        for d in c["primary_directions"]
    ]
    assert len(all_proposed) == len(set(all_proposed))
    assert "bmtc_201_eastbound" not in all_proposed
    assert "bmtc_201_westbound" not in all_proposed
    assert "bmtc_gtfs_201_" in next(x for x in all_proposed if "201g" not in x)
    assert "bmtc_gtfs_201g_" in next(x for x in all_proposed if "201g" in x)

    assert props["335-E"]["status"] == "tier_uncertain_investigate"
    assert props["335-E"]["gtfs_candidates"][0]["fare_tier"] == "uncertain"
    assert props["335-E"]["gtfs_candidates"][0]["fare_tier_confidence"] == "low"
    assert "investigation_notes" in props["335-E"]
    assert m1["canonical_network_modified"] is False
    assert m1["source"]["license"] == "ODbL-1.0"
    assert "route_patterns_summary.json" in m1["artifacts"]["excluded_from_git"]
    assert (out1 / "route_patterns_summary.json").exists()

    # Bad expected SHA-256 must fail loudly
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        compile_gtfs_snapshot(gtfs_zip, net_json, tmp_path / "run_bad", expected_sha256="0" * 64)


def test_gitignore_excludes_only_large_route_patterns_summary():
    import subprocess

    repo_root = Path(__file__).resolve().parents[2]
    res_ignored = subprocess.run(
        ["git", "check-ignore", "data/bengaluru/gtfs_compiled/route_patterns_summary.json"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    assert res_ignored.returncode == 0

    for kept in (
        "data/bengaluru/gtfs_compiled/manifest.json",
        "data/bengaluru/gtfs_compiled/stops_report.json",
        "data/bengaluru/gtfs_compiled/existing_corridor_proposals.json",
        "data/bengaluru/gtfs_compiled/candidate_geometries.json",
    ):
        res_kept = subprocess.run(
            ["git", "check-ignore", kept],
            cwd=repo_root,
            capture_output=True,
            text=True,
        )
        assert res_kept.returncode == 1, f"Expected {kept} NOT to be ignored by .gitignore"
