"""Adaptive deterministic BMTC GTFS stop clustering (M3C hardened).

Does NOT mutate canonical data/bengaluru/network.json. Used to evaluate merging
opposite-side stops and duplicate pole entries into canonical CityFlow bus stop
nodes while preserving full GTFS provenance (`gtfs_stop_ids`) and flagging
complex multi-bay hubs for manual review.

Clustering rules:
1. Validate and deduplicate input stops deterministically:
   - Reject missing/blank stop_id or non-finite / malformed / out-of-range coords.
   - Deduplicate repeated GTFS stop_ids (sorted canonically; duplicates recorded
     as rejected with reason='duplicate_stop_id').
2. Normalize stop names (lowercase, fold Bengaluru spelling variants such as
   hebbala->hebbal, manyatha->manyata, bellanduru->bellandur, kalyananagara->
   kalyan nagar, strip platform/bay/punctuation qualifiers).
3. Collect candidate stop pairs within `radius_m` (default 100.0 m) using a
   spatial grid index, sorted deterministically by (distance, i, j).
4. Merge two components using complete-linkage greedy clustering only when:
   - Normalized names match OR core-token Jaccard similarity >= `min_name_similarity`
     (default 0.65).
   - **Max diameter invariant:** EVERY pair across the merged cluster has
     Haversine distance <= `max_diameter_m` (default 120.0 m), preventing
     single-linkage chaining across large terminals.
   - **Bay/platform chain guard:** NO two stops inside the merged cluster may
     carry *different* explicit bay/platform tags if their separation exceeds
     `bay_merge_m` (default 40.0 m), even if bridged by untagged intermediate
     stops.
5. Classify each multi-stop cluster as:
   - `duplicate_pole` (2 stops < 8 m apart)
   - `opposite_side_pair` (2 stops 8-max_diameter_m apart)
   - `hub_multi_bay` (>=3 stops or distinct bay/platform tags -> manual review)
6. Output order is completely deterministic (sorted by normalized name, then
   sorted unique `gtfs_stop_ids`).
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

EARTH_RADIUS_M = 6371000.0
BENGALURU_BOUNDS: Tuple[float, float, float, float] = (12.50, 13.45, 77.20, 78.10)

_SPELLING_FOLDS = {
    "hebbala": "hebbal",
    "manyatha": "manyata",
    "bellanduru": "bellandur",
    "kalyananagara": "kalyan nagar",
    "kasthurinagara": "kasturinagar",
    "kundanahalli": "kundalahalli",
    "kundalhalli": "kundalahalli",
    "bannerughatta": "bannerghatta",
    "singayyanapalya": "singayyanapalya",
    "yeshavanthapura": "yeshwanthpur",
    "yeshwantpur": "yeshwanthpur",
    "majestic": "kbs majestic",
    "kbs": "kbs majestic",
}

_GENERIC_TOKENS = frozenset({
    "bus", "stop", "stand", "station", "terminus", "terminal", "ttmc", "road",
    "rd", "main", "cross", "gate", "circle", "junction", "jn", "signal", "bridge",
    "flyover", "opp", "near", "beside", "cs", "pf", "platform", "bay", "bmtc",
    "towards", "to", "from", "orr", "ring",
})

_BAY_RE = re.compile(r"\b(?:pf|platform|bay)\s*[-#:]?\s*(\d+[a-z]?)\b", re.IGNORECASE)


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_M * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def extract_bay_tag(name: str) -> Optional[str]:
    """Extracts explicit platform/bay identifier (e.g., 'PF-1' -> '1'), or None."""
    m = _BAY_RE.search(name or "")
    return m.group(1).lower() if m else None


def normalize_stop_name(name: str) -> str:
    """Normalizes Bengaluru BMTC stop names for deterministic matching."""
    text = (name or "").lower()
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    tokens: List[str] = []
    for tok in text.split():
        folded = _SPELLING_FOLDS.get(tok, tok)
        tokens.extend(folded.split())
    # Deduplicate adjacent repeated tokens created by folding (e.g. "kbs majestic")
    deduped: List[str] = []
    for tok in tokens:
        if not deduped or deduped[-1] != tok:
            deduped.append(tok)
    return " ".join(deduped)


def _core_tokens(normalized_name: str) -> frozenset[str]:
    toks = normalized_name.split()
    filtered = {t for t in toks if t not in _GENERIC_TOKENS and not t.isdigit()}
    return frozenset(filtered if filtered else toks)


def name_similarity(a_norm: str, b_norm: str) -> float:
    """Token-set Jaccard similarity on core (non-generic) stop-name tokens."""
    if not a_norm or not b_norm:
        return 0.0
    if a_norm == b_norm:
        return 1.0
    ta, tb = _core_tokens(a_norm), _core_tokens(b_norm)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


@dataclass(frozen=True)
class GtfsStop:
    stop_id: str
    name: str
    lat: float
    lon: float


@dataclass(frozen=True)
class RejectedStop:
    stop_id: str
    name: str
    reason: str
    raw_lat: object = None
    raw_lon: object = None


@dataclass(frozen=True)
class StopCluster:
    canonical_name: str
    normalized_name: str
    lat: float
    lon: float
    gtfs_stop_ids: Tuple[str, ...]
    classification: str  # 'singleton', 'duplicate_pole', 'opposite_side_pair', 'hub_multi_bay'
    max_spread_m: float
    needs_manual_review: bool
    rationale: str
    bay_tags: Tuple[str, ...] = field(default_factory=tuple)


class _UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> int:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return ra
        if ra < rb:
            self.parent[rb] = ra
            return ra
        self.parent[ra] = rb
        return rb


def _valid_coord(value: object, lo: float, hi: float) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    if not math.isfinite(val) or not (lo <= val <= hi):
        return None
    return val


def validate_and_deduplicate_stops(
    stops: Sequence[GtfsStop],
    bounds: Optional[Tuple[float, float, float, float]] = None,
) -> Tuple[List[GtfsStop], List[RejectedStop]]:
    """
    Validates coordinates/IDs and deduplicates repeated GTFS stop_ids
    deterministically. Returns (accepted_sorted_stops, rejected_stops).
    """
    valid: List[GtfsStop] = []
    rejected: List[RejectedStop] = []

    for s in stops:
        sid = str(s.stop_id).strip() if s.stop_id is not None else ""
        sname = str(s.name).strip() if s.name is not None else ""
        if not sid:
            rejected.append(RejectedStop("", sname, "missing_stop_id", s.lat, s.lon))
            continue
        lat = _valid_coord(s.lat, -90.0, 90.0)
        lon = _valid_coord(s.lon, -180.0, 180.0)
        if lat is None or lon is None:
            rejected.append(RejectedStop(sid, sname, "malformed_coordinate", s.lat, s.lon))
            continue
        if bounds is not None:
            min_lat, max_lat, min_lon, max_lon = bounds
            if not (min_lat <= lat <= max_lat and min_lon <= lon <= max_lon):
                rejected.append(RejectedStop(sid, sname, "out_of_bounds", lat, lon))
                continue
        valid.append(GtfsStop(stop_id=sid, name=sname, lat=lat, lon=lon))

    valid.sort(key=lambda s: (s.stop_id, s.name, round(s.lat, 6), round(s.lon, 6)))
    accepted: List[GtfsStop] = []
    seen_ids = set()
    for s in valid:
        if s.stop_id in seen_ids:
            rejected.append(RejectedStop(s.stop_id, s.name, "duplicate_stop_id", s.lat, s.lon))
            continue
        seen_ids.add(s.stop_id)
        accepted.append(s)

    rejected.sort(key=lambda r: (r.reason, r.stop_id, r.name))
    return accepted, rejected


def cluster_gtfs_stops_with_report(
    stops: Sequence[GtfsStop],
    radius_m: float = 100.0,
    max_diameter_m: float = 120.0,
    min_name_similarity: float = 0.65,
    bay_merge_m: float = 40.0,
    bounds: Optional[Tuple[float, float, float, float]] = None,
) -> Tuple[List[StopCluster], List[RejectedStop]]:
    """
    Deterministically clusters GTFS bus stops with complete-linkage max diameter
    and bay/platform chain guards. Returns (clusters, rejected_stops).
    """
    if radius_m <= 0.0:
        raise ValueError(f"radius_m must be positive, got {radius_m!r}")
    if max_diameter_m <= 0.0:
        raise ValueError(f"max_diameter_m must be positive, got {max_diameter_m!r}")

    ordered, rejected = validate_and_deduplicate_stops(stops, bounds=bounds)
    if not ordered:
        return [], rejected

    norms = [normalize_stop_name(s.name) for s in ordered]
    bays = [extract_bay_tag(s.name) for s in ordered]

    max_abs_lat = min(85.0, max(abs(s.lat) for s in ordered))
    lat_step = max(1e-6, radius_m / 110500.0)
    lon_step = max(1e-6, radius_m / (111000.0 * math.cos(math.radians(max_abs_lat))))

    buckets: Dict[Tuple[int, int], List[int]] = defaultdict(list)
    coords: List[Tuple[int, int]] = []
    for idx, s in enumerate(ordered):
        cy = math.floor(s.lat / lat_step)
        cx = math.floor(s.lon / lon_step)
        coords.append((cy, cx))
        buckets[(cy, cx)].append(idx)

    # Collect eligible pairwise edges sorted deterministically by (dist, i, j)
    edges: List[Tuple[float, int, int]] = []
    for i, s1 in enumerate(ordered):
        cy, cx = coords[i]
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for j in buckets.get((cy + dy, cx + dx), ()):
                    if j <= i:
                        continue
                    s2 = ordered[j]
                    dist = haversine_m(s1.lat, s1.lon, s2.lat, s2.lon)
                    if dist > radius_m:
                        continue
                    if name_similarity(norms[i], norms[j]) < min_name_similarity:
                        continue
                    if bays[i] and bays[j] and bays[i] != bays[j] and dist > bay_merge_m:
                        continue
                    edges.append((dist, i, j))
    edges.sort(key=lambda e: (round(e[0], 6), e[1], e[2]))

    uf = _UnionFind(len(ordered))
    members_by_root: Dict[int, List[int]] = {i: [i] for i in range(len(ordered))}
    bays_by_root: Dict[int, Dict[str, List[int]]] = {
        i: ({bays[i]: [i]} if bays[i] else {}) for i in range(len(ordered))
    }

    for _, i, j in edges:
        ri, rj = uf.find(i), uf.find(j)
        if ri == rj:
            continue

        # 1. Bay/platform chain guard: prevent different numbered bays farther than
        #    bay_merge_m from ever merging transitively through untagged intermediates.
        bi_map, bj_map = bays_by_root[ri], bays_by_root[rj]
        if bi_map and bj_map:
            bay_blocked = False
            for tag_a, idxs_a in bi_map.items():
                for tag_b, idxs_b in bj_map.items():
                    if tag_a == tag_b:
                        continue
                    for a in idxs_a:
                        for b in idxs_b:
                            if haversine_m(ordered[a].lat, ordered[a].lon, ordered[b].lat, ordered[b].lon) > bay_merge_m:
                                bay_blocked = True
                                break
                        if bay_blocked:
                            break
                    if bay_blocked:
                        break
                if bay_blocked:
                    break
            if bay_blocked:
                continue

        # 2. Complete-linkage maximum diameter guard: no pair may exceed max_diameter_m.
        mi_list, mj_list = members_by_root[ri], members_by_root[rj]
        exceeds_diameter = False
        for a in mi_list:
            for b in mj_list:
                if haversine_m(ordered[a].lat, ordered[a].lon, ordered[b].lat, ordered[b].lon) > max_diameter_m:
                    exceeds_diameter = True
                    break
            if exceeds_diameter:
                break
        if exceeds_diameter:
            continue

        new_root = uf.union(ri, rj)
        other_root = rj if new_root == ri else ri
        members_by_root[new_root].extend(members_by_root.pop(other_root))
        other_bays = bays_by_root.pop(other_root)
        target_bays = bays_by_root[new_root]
        for tag, idxs in other_bays.items():
            target_bays.setdefault(tag, []).extend(idxs)

    clusters: List[StopCluster] = []
    for idxs in members_by_root.values():
        idxs.sort()
        members = [ordered[k] for k in idxs]
        member_norms = [norms[k] for k in idxs]
        member_bays = tuple(sorted({bays[k] for k in idxs if bays[k]}))
        gtfs_ids = tuple(s.stop_id for s in members)  # unique and sorted
        clat = round(sum(s.lat for s in members) / len(members), 6)
        clon = round(sum(s.lon for s in members) / len(members), 6)

        max_spread = 0.0
        for a in range(len(members)):
            for b in range(a + 1, len(members)):
                d = haversine_m(members[a].lat, members[a].lon, members[b].lat, members[b].lon)
                if d > max_spread:
                    max_spread = d

        # Choose most frequent exact name (tie-break deterministically by shortest, then lex)
        name_counts: Dict[str, int] = defaultdict(int)
        for s in members:
            name_counts[s.name] += 1
        canonical_name = sorted(name_counts, key=lambda n: (-name_counts[n], len(n), n))[0]
        canon_norm = sorted(set(member_norms), key=lambda n: (-member_norms.count(n), len(n), n))[0]

        if len(members) == 1:
            cls = "singleton"
            review = False
            rationale = "Single GTFS stop within radius and name threshold."
        elif len(member_bays) >= 2:
            cls = "hub_multi_bay"
            review = True
            rationale = (
                f"Merged {len(members)} stops spanning {max_spread:.1f} m with nearby bays "
                f"{list(member_bays)} (all cross-bay pairs <= {bay_merge_m:.0f} m); verify hub layout."
            )
        elif len(members) == 2 and max_spread < 8.0:
            cls = "duplicate_pole"
            review = False
            rationale = f"Two stops only {max_spread:.1f} m apart with matching name; likely duplicate GTFS pole."
        elif len(members) == 2:
            cls = "opposite_side_pair"
            review = False
            rationale = (
                f"Two matching stops {max_spread:.1f} m apart (<= {max_diameter_m:.0f} m diameter); "
                "likely opposite-side carriageway pair."
            )
        else:
            cls = "hub_multi_bay"
            review = True
            rationale = (
                f"Cluster of {len(members)} stops spanning {max_spread:.1f} m "
                f"(<= {max_diameter_m:.0f} m diameter); flag major hub/bay cluster for manual validation."
            )

        clusters.append(
            StopCluster(
                canonical_name=canonical_name,
                normalized_name=canon_norm,
                lat=clat,
                lon=clon,
                gtfs_stop_ids=gtfs_ids,
                classification=cls,
                max_spread_m=round(max_spread, 1),
                needs_manual_review=review,
                rationale=rationale,
                bay_tags=member_bays,
            )
        )

    clusters.sort(key=lambda c: (c.normalized_name, c.gtfs_stop_ids))
    return clusters, rejected


def cluster_gtfs_stops(
    stops: Sequence[GtfsStop],
    radius_m: float = 100.0,
    max_diameter_m: float = 120.0,
    min_name_similarity: float = 0.65,
    bay_merge_m: float = 40.0,
    bounds: Optional[Tuple[float, float, float, float]] = None,
) -> List[StopCluster]:
    """Backwards-compatible wrapper returning only deterministic StopClusters."""
    clusters, _ = cluster_gtfs_stops_with_report(
        stops,
        radius_m=radius_m,
        max_diameter_m=max_diameter_m,
        min_name_similarity=min_name_similarity,
        bay_merge_m=bay_merge_m,
        bounds=bounds,
    )
    return clusters


def summarize_clusters(clusters: Iterable[StopCluster]) -> Dict[str, int]:
    counts: Dict[str, int] = defaultdict(int)
    for c in clusters:
        counts[c.classification] += 1
        if c.needs_manual_review:
            counts["needs_manual_review"] += 1
    counts["total_clusters"] = sum(
        counts[k] for k in ("singleton", "duplicate_pole", "opposite_side_pair", "hub_multi_bay")
    )
    return dict(counts)
