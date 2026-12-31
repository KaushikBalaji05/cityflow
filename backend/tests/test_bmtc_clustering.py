"""Unit tests for deterministic adaptive BMTC GTFS stop clustering."""
from scripts.bmtc_clustering import (
    GtfsStop,
    cluster_gtfs_stops,
    extract_bay_tag,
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
