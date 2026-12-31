"""Adaptive deterministic BMTC GTFS stop clustering (design & validation module).

Does NOT mutate canonical data/bengaluru/network.json. Used to evaluate merging
opposite-side stops and duplicate pole entries into canonical CityFlow bus stop
nodes while preserving full GTFS provenance (`gtfs_stop_ids`) and flagging
complex multi-bay hubs for manual review.

Clustering rules:
1. Normalize stop names (lowercase, fold Bengaluru spelling variants such as
   hebbala->hebbal, manyatha->manyata, bellanduru->bellandur, kalyananagara->
   kalyan nagar, strip platform/bay/punctuation qualifiers).
2. Group candidate GTFS stops within `radius_m` (default 100.0 m; configurable)
   using a spatial grid index (no O(N^2) scan).
3. Merge two stops only when:
   - Haversine distance <= radius_m, AND
   - Normalized names match OR token-set Jaccard similarity >= `name_similarity`
     (default 0.65) — preventing distinct adjacent stops from collapsing.
   - Stops carrying *different* explicit bay/platform identifiers (e.g. "PF-1" vs
     "PF-14", "Bay 2" vs "Bay 9") are kept distinct if separation > `bay_merge_m`
     (default 40.0 m) and flagged as `hub_multi_bay` for manual review.
4. Classify each multi-stop cluster as:
   - `opposite_side_pair` (2 stops with matching normalized name, 8-100 m apart)
   - `hub_multi_bay` (>=3 stops or distinct bay/platform tags -> manual review)
   - `duplicate_pole` (2 stops < 8 m apart)
5. Output order is completely deterministic (sorted by normalized name, then
   sorted `gtfs_stop_ids`).
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

EARTH_RADIUS_M = 6371000.0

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

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


def cluster_gtfs_stops(
    stops: Sequence[GtfsStop],
    radius_m: float = 100.0,
    min_name_similarity: float = 0.65,
    bay_merge_m: float = 40.0,
) -> List[StopCluster]:
    """
    Deterministically clusters GTFS bus stops into candidate canonical stops.
    Input order does not affect output (stops are sorted by stop_id before indexing).
    """
    if not stops:
        return []
    ordered = sorted(stops, key=lambda s: s.stop_id)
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

    uf = _UnionFind(len(ordered))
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
                    sim = name_similarity(norms[i], norms[j])
                    if sim < min_name_similarity:
                        continue
                    # Preserve distinct far-apart numbered bus bays/platforms for manual review
                    if bays[i] and bays[j] and bays[i] != bays[j] and dist > bay_merge_m:
                        continue
                    uf.union(i, j)

    groups: Dict[int, List[int]] = defaultdict(list)
    for i in range(len(ordered)):
        groups[uf.find(i)].append(i)

    clusters: List[StopCluster] = []
    for idxs in groups.values():
        members = [ordered[k] for k in idxs]
        member_norms = [norms[k] for k in idxs]
        member_bays = tuple(sorted({bays[k] for k in idxs if bays[k]}))
        gtfs_ids = tuple(s.stop_id for s in members)  # already sorted by stop_id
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
            rationale = f"Merged {len(members)} nearby stops with distinct bays {list(member_bays)} (<= {bay_merge_m:.0f} m); verify hub layout."
        elif len(members) == 2 and max_spread < 8.0:
            cls = "duplicate_pole"
            review = False
            rationale = f"Two stops only {max_spread:.1f} m apart with matching name; likely duplicate GTFS pole."
        elif len(members) == 2:
            cls = "opposite_side_pair"
            review = False
            rationale = f"Two matching stops {max_spread:.1f} m apart (<= {radius_m:.0f} m); likely opposite-side carriageway pair."
        else:
            cls = "hub_multi_bay"
            review = True
            rationale = f"Cluster of {len(members)} stops spanning {max_spread:.1f} m; flag major hub/bay cluster for manual validation."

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
