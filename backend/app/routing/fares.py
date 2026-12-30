"""Distance-based Namma Metro (BMRCL) fare calculations.

Active default policy:
    Standard Token / QR fares from BMRCL's Fare Fixation Committee (FFC)
    structure effective February 9, 2025 (confirmed on bmrc.co.in).
    Smart Card / NCMC discounts (5% peak Mon-Sat, 10% off-peak / Sundays /
    national holidays) are not applied by default.

Pending revision note (NOT active):
    On February 5, 2026 BMRCL announced an automatic 5% annual revision
    (₹11-₹95) scheduled for February 9, 2026. On February 8, 2026 BMRCL placed
    that revision on hold "till further orders", leaving the February 9, 2025
    ₹10-₹90 slab table in effect. The proposed 2026 table is recorded below as
    a reference constant only.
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

ACTIVE_BMRCL_SLABS = BMRCL_SLABS_FEB_2025
ACTIVE_BMRCL_POLICY = "BMRCL FFC Token/QR (effective 2025-02-09)"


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
    if (
        distance_meters is None
        or isinstance(distance_meters, bool)
        or not isinstance(distance_meters, (int, float))
        or not math.isfinite(distance_meters)
        or distance_meters < 0.0
    ):
        raise ValueError(f"Invalid metro journey distance: {distance_meters!r}")

    for upper_m, fare_inr in slabs:
        if distance_meters <= upper_m:
            return float(fare_inr)
    return float(slabs[-1][1])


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
