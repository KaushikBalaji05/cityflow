"""Distance-based Namma Metro (BMRCL) and BMTC bus fare calculations.

BMRCL (Namma Metro) active default policy:
    Standard Token / QR fares from BMRCL's Fare Fixation Committee (FFC)
    structure effective February 9, 2025 (confirmed on bmrc.co.in).
    Smart Card / NCMC discounts (5% peak Mon-Sat, 10% off-peak / Sundays /
    national holidays) are not applied by default.

BMRCL pending revision note (NOT active):
    On February 5, 2026 BMRCL announced an automatic 5% annual revision
    (₹11-₹95) scheduled for February 9, 2026. On February 8, 2026 BMRCL placed
    that revision on hold "till further orders", leaving the February 9, 2025
    ₹10-₹90 slab table in effect. The proposed 2026 table is recorded below as
    a reference constant only.

BMTC active default policy:
    KSRTC General Standing Order (GSO) No. 832 (dated November 4, 2026;
    effective midnight November 4-5, 2026) implementing the Public Transport
    Fare Regulatory Committee (PTFRC) fare revision across Karnataka's state
    transport corporations, including BMTC (~33-35% stage-wise hike):
    - Confirmed by available GSO/reporting evidence:
      * Ordinary (non-AC) city services: minimum ₹10 (Stage 1, up to 2 km;
        previously ₹6), maximum city cap ₹45 (previously ₹35).
      * Vajra (AC city) services: minimum ₹20 (previously ₹15), maximum city
        cap ₹90 (previously ₹75).
      * Bus-to-bus transfers: BMTC single tickets are point-to-point per
        boarding with NO free transfers; each separate bus boarding requires
        a new ticket.
    - Exclusions from default adult single-ticket fares:
      * Shakti Scheme (free non-AC travel for eligible women and transgender
        Karnataka residents).
      * Revised November 2026 BMTC passes: Non-AC Daily ₹100 (up from ₹80),
        Non-AC Monthly ₹1,500 (up from ₹1,200), Volvo/Vajra Daily ₹175 (up
        from ₹140), Diamond Volvo Monthly ₹2,500 (up from ₹2,000).
      * Child fares (60% of adult fare per GSO 832) and Vayu Vajra airport
        KIA services (up to ₹425).

    Note on Stage 2-4 Ordinary and GTFS-calibrated bands:
    The complete official BMTC stage-by-stage PDF matrix was not available in
    machine-readable form from bmtc.karnataka.gov.in. Ordinary Stage 2-4
    values (₹18 / ₹25 / ₹30) are corroborated by secondary reporting and the
    Namma BMTC 2.0 GTFS snapshot (Vonter/bmtc-gtfs, feed_version=20261228,
    ODbL-1.0); upper Ordinary bands (> 8 km) and intermediate Vajra bands are
    empirically calibrated from fare_rules.txt + shapes.txt in that GTFS
    snapshot (111 sampled pure Ordinary routes and 61 pure Vajra routes) and
    must NOT be treated as officially published BMTC distance slabs. Actual
    BMTC fares are indexed by route-defined ~2 km fare stages.
"""
import math
from typing import Tuple

# (upper_bound_meters_inclusive, fare_inr); math.inf denotes the open-ended top slab.
BMRCL_SLABS_FEB_2025: Tuple[Tuple[float, float], ...] = (
    (2000.0, 10.0),
    (4000.0, 20.0),
    (6000.0, 30.0),
    (8000.0, 40.0),
    (10000.0, 50.0),
    (15000.0, 60.0),
    (20000.0, 70.0),
    (25000.0, 80.0),
    (math.inf, 90.0),
)

# Reference only — announced Feb 5, 2026, put on hold Feb 8, 2026.
BMRCL_PROPOSED_SLABS_FEB_2026_ON_HOLD: Tuple[Tuple[float, float], ...] = (
    (2000.0, 11.0),
    (4000.0, 21.0),
    (6000.0, 32.0),
    (8000.0, 42.0),
    (10000.0, 53.0),
    (15000.0, 63.0),
    (20000.0, 74.0),
    (25000.0, 84.0),
    (30000.0, 90.0),
    (math.inf, 95.0),
)

# BMTC Ordinary (non-AC) city services — KSRTC GSO No. 832 (effective 2026-11-05)
# ₹10 min and ₹45 cap confirmed by GSO/reporting evidence; Stages 2-4 corroborated
# by secondary reporting + Namma BMTC 2.0 GTFS (20261228); upper bands (>8 km)
# calibrated from GTFS (NOT officially published distance slabs).
BMTC_ORDINARY_SLABS_NOV_2026: Tuple[Tuple[float, float], ...] = (
    (2000.0, 10.0),    # Stage 1 (GSO/reporting confirmed; GTFS p90=2.20 km)
    (4000.0, 18.0),    # Stage 2 (secondary reporting + GTFS p90=4.21 km)
    (6000.0, 25.0),    # Stage 3 (secondary reporting + GTFS p90=6.51 km)
    (8000.0, 30.0),    # Stage 4 (secondary reporting + GTFS p90=8.54 km)
    (14000.0, 35.0),   # GTFS-calibrated (p90=13.74 km, max_med=12.32 km)
    (24000.0, 38.0),   # GTFS-calibrated (p90=23.73 km, max_med=20.32 km)
    (34000.0, 40.0),   # GTFS-calibrated (p90=33.59 km, max_med=31.06 km)
    (40000.0, 42.0),   # GTFS-calibrated (med=37.13 km, max_med=35.90 km)
    (math.inf, 45.0),  # Maximum ordinary city cap (GSO/reporting confirmed)
)

# BMTC Vajra (AC city) services — November 2026 revision (effective 2026-11-05)
# ₹20 min and ₹90 max cap confirmed by reporting evidence; intermediate slabs
# calibrated from all 61 matched pure Vajra routes in Namma BMTC 2.0 GTFS
# (20261228, NOT officially published distance slabs; ₹35 absent in feed).
BMTC_VAJRA_SLABS_NOV_2026: Tuple[Tuple[float, float], ...] = (
    (2000.0, 20.0),    # Min fare (GTFS max_med=1.80 km)
    (4000.0, 25.0),    # GTFS max_med=3.66 km
    (6000.0, 30.0),    # GTFS max_med=5.76 km
    (10000.0, 40.0),   # GTFS p90=10.25 km, max_med=9.86 km (skips ₹35)
    (14000.0, 45.0),   # GTFS p90=13.86 km, max_med=12.62 km
    (18000.0, 50.0),   # GTFS p90=18.15 km, max_med=17.35 km
    (22000.0, 55.0),   # GTFS p90=23.00 km, max_med=21.21 km
    (28000.0, 60.0),   # GTFS p90=29.10 km, max_med=27.18 km
    (34000.0, 65.0),   # GTFS max_med=32.30 km
    (42000.0, 70.0),   # GTFS med=38.13 km, max_med=37.79 km
    (50000.0, 75.0),   # GTFS med=47.29 km
    (60000.0, 80.0),   # GTFS med=56.43 km, max_med=58.65 km
    (math.inf, 90.0),  # Nov 2026 Vajra AC city cap
)

BMTC_SLAB_TIERS = ("bmtc_ordinary", "bmtc_vajra")

ACTIVE_BMRCL_SLABS = BMRCL_SLABS_FEB_2025
ACTIVE_BMRCL_POLICY = "BMRCL FFC Token/QR (effective 2025-02-09)"
ACTIVE_BMTC_ORDINARY_SLABS = BMTC_ORDINARY_SLABS_NOV_2026
ACTIVE_BMTC_VAJRA_SLABS = BMTC_VAJRA_SLABS_NOV_2026
ACTIVE_BMTC_POLICY = "KSRTC GSO No. 832 (PTFRC revision incl. BMTC, effective 2026-11-05; upper Ordinary/intermediate Vajra calibrated via Namma BMTC 2.0 GTFS 20261228)"


def _lookup_slab_fare(distance_meters: float, slabs: Tuple[Tuple[float, float], ...], mode_label: str) -> float:
    if (
        distance_meters is None
        or isinstance(distance_meters, bool)
        or not isinstance(distance_meters, (int, float))
        or not math.isfinite(distance_meters)
        or distance_meters < 0.0
    ):
        raise ValueError(f"Invalid {mode_label} journey distance: {distance_meters!r}")

    for upper_m, fare_inr in slabs:
        if distance_meters <= upper_m:
            return float(fare_inr)
    return float(slabs[-1][1])


def calculate_bmrcl_fare(
    distance_meters: float,
    slabs: Tuple[Tuple[float, float], ...] = ACTIVE_BMRCL_SLABS,
) -> float:
    """
    Calculates the standard Namma Metro Token/QR fare in INR for a continuous
    in-system metro journey distance in meters.

    Raises ValueError for missing, non-numeric, boolean, NaN, infinite, or
    negative distances.
    """
    return _lookup_slab_fare(distance_meters, slabs, "metro")


def calculate_bmtc_fare(
    distance_meters: float,
    fare_tier: str = "bmtc_ordinary",
) -> float:
    """
    Calculates the adult single-ticket BMTC bus fare in INR for one continuous
    single-route boarding of distance_meters.

    Supported fare_tier values:
        - 'bmtc_ordinary' (non-AC city ordinary/express)
        - 'bmtc_vajra' (AC city Vajra)

    Raises ValueError for unknown fare tiers or invalid distances.
    """
    if fare_tier == "bmtc_ordinary":
        slabs = ACTIVE_BMTC_ORDINARY_SLABS
    elif fare_tier == "bmtc_vajra":
        slabs = ACTIVE_BMTC_VAJRA_SLABS
    else:
        raise ValueError(f"Unsupported BMTC fare tier: {fare_tier!r}")
    return _lookup_slab_fare(distance_meters, slabs, f"BMTC ({fare_tier})")


def get_bmtc_fare_tier(edge) -> str | None:
    """
    Returns the BMTC slab fare tier ('bmtc_ordinary' or 'bmtc_vajra') for a
    transit bus edge that opts into distance-based BMTC slab pricing, or None
    for non-bus edges and synthetic fixed-fare test edges.
    """
    if edge.edge_type.value == "transit" and edge.mode == "bus":
        tier = edge.metadata.get("fare_tier")
        if tier in BMTC_SLAB_TIERS:
            return tier
    return None


def is_internal_metro_transfer(edge) -> bool:
    """
    Returns True only when a TRANSFER edge explicitly represents walking inside
    the paid metro concourse (no fare-gate exit). Unmarked TRANSFER edges are
    treated as exiting the metro system so separate paid entries are billed
    independently.
    """
    return bool(
        edge.edge_type.value == "transfer"
        and edge.metadata.get("internal_metro_transfer") is True
    )
