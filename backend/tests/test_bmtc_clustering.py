"""Unit tests for deterministic M3C-hardened adaptive BMTC GTFS stop clustering."""
import math
import pytest

from scripts.bmtc_clustering import (
    BENGALURU_BOUNDS,
    GtfsStop,
    cluster_gtfs_stops,
    cluster_gtfs_stops_with_report,
    extract_bay_tag,
    haversine_m,
    name_similarity,
    normalize_stop_name,
    summarize_clusters,
)


def test_normalize_and_similarity_handle_bengaluru_variants():
    assert normalize_stop_name("Hebbala (ORR)") == "hebbal"
    assert normalize_stop_name("Manyatha Tech Park") == "manyata tech park"
    assert normalize_stop_name("Bellanduru") == "bellandur"
    assert name_similarity(
        normalize_stop_name("Manyatha Tech Park"),
        normalize_stop_name("Manyata Tech Park Bus Stop"),
    ) == 1.0
    # Distinct nearby stops must remain separate
    assert name_similarity(
        normalize_stop_name("Indiranagar Metro"),
        normalize_stop_name("Domlur TTMC"),
    ) == 0.0


def test_opposite_side_duplicate_and_distinct_name_handling():
    stops = [
        # Opposite-side pair (~45 m apart, matching normalized spelling)
        GtfsStop("g_eb", "Manyatha Tech Park", 13.041200, 77.620950),
        GtfsStop("g_wb", "Manyata Tech Park", 13.041060, 77.620550),
        # Duplicate pole (< 8 m apart)
        GtfsStop("g_d1", "Tin Factory", 12.996450, 77.668570),
        GtfsStop("g_d2", "Tin Factory", 12.996480, 77.668580),
        # Distinct name close to Tin Factory must NOT merge
        GtfsStop("g_other", "Benniganahalli Bridge", 12.996520, 77.668620),
    ]
    clusters = cluster_gtfs_stops(stops, radius_m=100.0)
    assert len(clusters) == 3

    by_ids = {c.gtfs_stop_ids: c for c in clusters}
    assert by_ids[("g_eb", "g_wb")].classification == "opposite_side_pair"
    assert by_ids[("g_eb", "g_wb")].needs_manual_review is False

    assert by_ids[("g_d1", "g_d2")].classification == "duplicate_pole"
    assert by_ids[("g_other",)].classification == "singleton"


def test_distinct_far_bays_stay_separate_and_input_order_is_invariant():
    stops = [
        GtfsStop("pf_1", "Kempegowda Bus Station PF-1", 12.977200, 77.571300),
        GtfsStop("pf_14", "Kempegowda Bus Station PF-14", 12.977900, 77.571300),  # ~78 m apart
        GtfsStop("pf_1b", "Kempegowda Bus Station PF-1", 12.977210, 77.571320),
    ]
    assert extract_bay_tag(stops[0].name) == "1"
    assert extract_bay_tag(stops[1].name) == "14"

    c_fwd = cluster_gtfs_stops(stops, radius_m=100.0, bay_merge_m=40.0)
    c_rev = cluster_gtfs_stops(list(reversed(stops)), radius_m=100.0, bay_merge_m=40.0)
    assert c_fwd == c_rev
    assert len(c_fwd) == 2
    assert {c.gtfs_stop_ids for c in c_fwd} == {("pf_1", "pf_1b"), ("pf_14",)}


def test_multi_stop_hub_cluster_flags_manual_review_and_preserves_provenance():
    stops = [
        GtfsStop("s1", "Central Silk Board", 12.91720, 77.62270),
        GtfsStop("s2", "Central Silk Board", 12.91750, 77.62285),
        GtfsStop("s3", "Central Silk Board", 12.91770, 77.62300),
    ]
    clusters = cluster_gtfs_stops(stops, radius_m=100.0)
    assert len(clusters) == 1
    assert clusters[0].classification == "hub_multi_bay"
    assert clusters[0].needs_manual_review is True
    assert clusters[0].gtfs_stop_ids == ("s1", "s2", "s3")
    stats = summarize_clusters(clusters)
    assert stats["hub_multi_bay"] == 1
    assert stats["needs_manual_review"] == 1


def test_max_diameter_prevents_single_linkage_chaining():
    """
    4 identical-name stops arranged linearly every ~60 m (total span ~180 m).
    Old single-linkage union-find chained all 4 into one 180 m cluster.
    With max_diameter_m=120.0, NO output cluster may contain two stops > 120 m apart.
    """
    # ~0.00054 deg latitude ~= 60.0 m
    stops = [
        GtfsStop(f"s{i}", "Kempegowda Bus Station", 12.9770 + i * 0.00054, 77.5713)
        for i in range(4)
    ]
    clusters = cluster_gtfs_stops(stops, radius_m=100.0, max_diameter_m=120.0)
    assert len(clusters) == 2
    for c in clusters:
        assert c.max_spread_m <= 120.0
        # Double-check actual pairwise diameter from coordinates
        by_id = {s.stop_id: s for s in stops}
        for a in c.gtfs_stop_ids:
            for b in c.gtfs_stop_ids:
                assert haversine_m(by_id[a].lat, by_id[a].lon, by_id[b].lat, by_id[b].lon) <= 120.0


def test_bay_platform_chain_blocked_through_untagged_intermediate():
    """
    PF-1 and PF-14 are ~70 m apart (> bay_merge_m=40 m), with an untagged
    intermediate node halfway between (~35 m from each).
    The untagged node must NOT bridge PF-1 and PF-14 into one cluster!
    """
    stops = [
        GtfsStop("pf1", "Kempegowda Bus Station Platform 1", 12.97700, 77.57130),
        GtfsStop("mid", "Kempegowda Bus Station", 12.97732, 77.57130),       # ~35.6 m from each
        GtfsStop("pf14", "Kempegowda Bus Station Platform 14", 12.97764, 77.57130),  # ~71.2 m from pf1
    ]
    clusters = cluster_gtfs_stops(stops, radius_m=100.0, max_diameter_m=120.0, bay_merge_m=40.0)
    for c in clusters:
        # No single cluster may carry both bay '1' and bay '14'
        assert not ({"1", "14"}.issubset(set(c.bay_tags)))
    assert len(clusters) == 2


def test_duplicate_stop_ids_and_malformed_coords_rejected_deterministically():
    stops = [
        GtfsStop("valid_a", "Hebbal", 13.0389, 77.5896),
        GtfsStop("valid_a", "Hebbal Duplicate", 13.0390, 77.5897),  # duplicate stop_id
        GtfsStop("", "No ID", 12.97, 77.59),
        GtfsStop("bad_nan", "Bad NaN", float("nan"), 77.59),
        GtfsStop("bad_inf", "Bad Inf", 12.97, float("inf")),
        GtfsStop("bad_range", "Out of range", 95.0, 77.59),
        GtfsStop("bad_bool", "Bool coord", True, 77.59),  # type: ignore[arg-type]
        GtfsStop("outside_blr", "Mysuru", 12.30, 76.64),
    ]
    clusters_a, rej_a = cluster_gtfs_stops_with_report(stops, bounds=BENGALURU_BOUNDS)
    clusters_b, rej_b = cluster_gtfs_stops_with_report(list(reversed(stops)), bounds=BENGALURU_BOUNDS)

    assert clusters_a == clusters_b
    # Normalize NaN values for equality assertion (float('nan') != float('nan'))
    norm = lambda rs: [
        (r.stop_id, r.name, r.reason, None if isinstance(r.raw_lat, float) and math.isnan(r.raw_lat) else r.raw_lat,
         None if isinstance(r.raw_lon, float) and math.isnan(r.raw_lon) else r.raw_lon)
        for r in rs
    ]
    assert norm(rej_a) == norm(rej_b)
    assert len(clusters_a) == 1
    assert clusters_a[0].gtfs_stop_ids == ("valid_a",)

    reasons = {r.reason for r in rej_a}
    assert reasons == {"duplicate_stop_id", "missing_stop_id", "malformed_coordinate", "out_of_bounds"}
    assert len(rej_a) == 7

    with pytest.raises(ValueError):
        cluster_gtfs_stops(stops, max_diameter_m=0.0)
    with pytest.raises(ValueError):
        cluster_gtfs_stops(stops, radius_m=-1.0)
