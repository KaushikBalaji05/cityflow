# CityFlow Stage 3 — M3D Batch 1: BMTC South/Southwest Expansion

**Status:** Implemented, verified, awaiting review (not committed, migration `009` deferred).  
**Branch:** `feature/geocoding-engine` (base commit `4d4f8c2`).

## 1. Source & Licence Provenance

- **Primary BMTC reference:** `Vonter/bmtc-gtfs`, feed version `20261228`.
- **Archive SHA-256:** `61676fea58a92ace8e60309bfa306b7e0a1d9f3e997d6ec185a1add674b349f8` (verified against `data/bengaluru/gtfs_compiled/manifest.json`).
- **Licence:** `ODbL-1.0` (Open Database License). Attribution required; derivative databases distributed publicly are subject to ODbL-1.0 Share-Alike obligations.
- **Note:** All imported headways, travel times, shapes, and `stage="3D-B1"` stop coordinate alignments are **GTFS-derived scheduled estimates**, not live frequencies or independent OSM ground surveys.

## 2. Network Count Summary

| Metric | Pre-Batch 1 | Post-Batch 1 | Delta |
|---|---:|---:|---:|
| Total stops | 123 | 252 | +129 |
| Metro stops | 88 | 88 | 0 |
| Bus stops | 35 | 164 | +129 |
| Directed routes | 16 | 22 | +6 |
| Metro directed routes | 8 | 8 | 0 |
| Bus directed routes | 8 | 14 | +6 |
| Directed segments | 248 | 524 | +276 |
| Metro segments | 174 | 174 | 0 |
| Bus segments | 74 | 350 | +276 |
| Explicit transfers | 22 | 22 | 0 |

PostgreSQL schema constraints remain respected: max stop ID `52` (<=64), max stop name `51` (<=128), max route ID `23` (<=64), max segment ID **`117`** (<=128, zero overflows).

## 3. Corridors Repaired & Added (all `bmtc_ordinary`)

| Route | Action | GTFS ID | Canonical Route IDs | Stops (dir) | Segments | Shape Mapped | Headway (GTFS wkday 07–21 median, clamped 240–1800s) |
|---|---|---|---|---:|---:|---:|---:|
| `500-D` | Repair | `BMTC:547f8d325735` | `bmtc_500d_northbound`, `bmtc_500d_southbound` | 36 / 36 | 35 / 35 | 35/35, 34/35 | 300s / 300s |
| `365` | Repair | `BMTC:a0d04378f379` | `bmtc_365_northbound`, `bmtc_365_southbound` | 40 / 43 | 39 / 42 | 39/39, 42/42 | 600s / 600s |
| `G-4` | Add | `BMTC:428d2cd439bb` | `bmtc_g4_northbound`, `bmtc_g4_southbound` | 36 / 37 | 35 / 36 | 35/35, 36/36 | 900s / 1200s |
| `MF-12` | Add | `BMTC:ee032b944e72` | `bmtc_mf12_northbound`, `bmtc_mf12_southbound` | 21 / 19 | 20 / 18 | 20/20, 18/18 | 600s / 600s |
| `375-D` | Add | `BMTC:f24361ed9448` | `bmtc_375d_westbound`, `bmtc_375d_eastbound` | 23 / 23 | 22 / 22 | 22/22, 22/22 | 300s / 300s |

Zero segment durations required clamping (`[5, 45] km/h`). All 4 former `500-D`/`365` gaps were cleared from `metadata.known_data_gaps`; only the pre-existing `bmtc_335e_*` Mayo Hall ↔ Domlur TTMC gap (`3,618.3 m`) remains.

## 4. Stop Identity, Reuse & Coordinate Alignments

- **Importer:** `backend/scripts/apply_m3d_batch1.py` (uses M3C `bmtc_clustering.py` complete-linkage `max_diameter_m=120`, `bay_merge_m=40`).
- **New stops:** `129` deterministic `bus_gtfs_<slug>_<sha1_6>` stops, each retaining `gtfs_stop_ids[]` provenance. Opposite-side pairs >120 m apart received cardinal disambiguators `(North)/(South)/(East)/(West)`.
- **Reused canonical stops:** `17` existing stops mapped in `data/bengaluru/gtfs_compiled/batch1_stop_mapping.json`:
  - `13` hub/explicit-transfer/M3B-OSM stops **kept pinned** (`bus_hebbal_flyover`, `bus_manyata_tech_park`, `bus_tin_factory`, `bus_kr_puram_railway`, `bus_mahadevapura`, `bus_marathahalli_bridge`, `bus_bellandur_ecospace`, `bus_iblur_junction`, `bus_central_silk_board`, `bus_majestic_kbs`, `bus_corporation`, `bus_jayadeva_hospital`, `bus_banashankari_ttmc`).
  - `4` displaced hand-entered `500-D` stops aligned to GTFS coordinates (`stage="3D-B1"`, confidence `medium`):
    - `bus_kalyan_nagar`: shift `787.7 m`
    - `bus_hsr_layout_bd6`: shift `674.7 m`
    - `bus_agara_junction`: shift `612.8 m`
    - `bus_kadubeesanahalli`: shift `561.6 m`

## 5. Geometry

- Real GTFS shape polylines are stored in `data/bengaluru/gtfs_compiled/batch1_geometries.json` (**303/304** segments mapped, `0` out-of-bounds points).
- Single honest gap: `bmtc_500d_southbound` segment `bus_hebbal_flyover/bus_gtfs_kempapura_hebbala_orr_734326` (pinned OSM Hebbal node sits `516 m` south of GTFS `Ao1qentb`, exceeding the `500 m` monotonic projection guard).
- `data/raw/geometry/transit.json` remains **OSM-only and untouched** (`test_geometry.py:108` requires OSM relation sources). Integrating GTFS shapes into live map rendering requires a separate `geometry.py` catalog-source decision after Batch 1 review.

## 6. Candidate Metro Transfers (Not Promoted to Explicit)

20 new bus stops lie within `350 m` of an existing metro station (all served dynamically via runtime `auto_transfer_` edges; `internal_metro_transfer` never set). Top 7 high-confidence (`<= 120 m`):

- `Tavarekere Metro Station(Bannerughatta Road)` ↔ `Suddagunte Palya (Tavarekere)` (`37.6 m`)
- `Mysore Road Metro Station` ↔ `Mysuru Road` (`39.9 m`)
- `Apollo Hospital (Bannerughatta Road)` ↔ `IIM Bangalore` (`57.9 m`)
- `Hulimavu Gate` ↔ `Hulimavu` (`65.1 m`)
- `Attiguppe Metro Station (Bus Stop)` ↔ `Attiguppe` (`68.2 m`)
- `Deepanjalinagara (South)` ↔ `Deepanjali Nagar` (`75.2 m`)
- `Vijayanagara` ↔ `Vijayanagar` (`117.5 m`)

Full 20-item list (including `13` medium-confidence `121.6–330.8 m` candidates such as `Kengeri Bus Stand ↔ Kengeri Bus Terminal Metro` at `145.4 m`) is recorded in `batch1_stop_mapping.json`.

## 7. Simulator & Live-State Consistency

- Fixed `backend/app/streaming/simulator.py`:
  - `bmtc_g4_southbound`: label corrected to `BMTC Route G-4 (Brigade Rd to Bannerughatta NP)` and stop corrected from `bus_central_silk_board` to `bus_jayadeva_hospital` (actually on `G-4`).
  - `bmtc_365_southbound`: label corrected to `BMTC Route 365 (Majestic to Bannerughatta NP)`.
  - `bmtc_500d_northbound` / `bmtc_500d_southbound`: swapped direction labels corrected.
- Unchanged deferred/pre-existing simulator references:
  - `bmtc_kia9_northbound` (and `live_state.py` `bmtc_kia9_*`): intentionally deferred; KIA-9 not added.
  - Pre-existing `bmtc_335e_westbound`/`bus_kr_puram_railway` and `bmtc_335e_eastbound`/`bus_indiranagar_100ft` mismatches left untouched outside Batch 1 scope.

## 8. Key Journey Improvements (Deterministic, `FASTEST`)

| Query | Pre-Batch 1 | Post-Batch 1 |
|---|---|---|
| `BSK → Kengeri` | `4378s`, ₹80, 1 xfer (Green→Purple) | `2377s`, ₹35, **0 xfer** (`375-D`) |
| `BSK → Vijayanagar` | `2336s`, ₹60, 1 xfer (Green→Purple) | `1925s`, ₹35, **0 xfer** (`MF-12`) |
| `Bannerghatta NP → Brigade Rd` | `16008s` walk-only (`19.2 km`) | `3974s`, ₹48, 1 xfer (`365→G-4`) / `4092s`, ₹38, **0 xfer** (`G-4`) |
| `Hebbal → Electronic City` | `8714s`, ₹125, 3 xfer | `7639s`, ₹90, **1 xfer** (`500-D→Yellow`) |
| `Majestic → Kengeri` | `2878s`, ₹60, 0 xfer (Purple) | Unchanged |
| `Kengeri → Yeshwanthpur` | `3915s`, ₹80, 1 xfer (Purple→Green) | Unchanged |
| `CSB → Vijayanagar` | `3236s`, ₹90, 2 xfer | Unchanged |

## 9. Critical Performance Finding (Do Not Merge Batch 2 Before Fixing)

| Query | Pre p50 / p95 | Post p50 / p95 | Regression |
|---|---:|---:|---:|
| `BSK → Kengeri` | 41.67 / 44.65 ms | 562.06 / 586.40 ms | **13.5×** |
| `BSK → Vijayanagar` | 26.38 / 32.83 ms | 515.94 / 532.29 ms | **19.6×** |
| `Bannerghatta NP → Brigade Rd` | 0.56 / 0.58 ms | 2491.49 / 2545.80 ms | **4,449×** |
| `Majestic → Kengeri` | 34.30 / 39.80 ms | 147.48 / 172.74 ms | **4.3×** |
| `Kengeri → Yeshwanthpur` | 12.48 / 20.63 ms | 676.78 / 689.45 ms | **54.2×** |
| `CSB → Vijayanagar` | 37.41 / 40.58 ms | 1986.00 / 2081.69 ms | **53.1×** |
| `Indiranagar → MG Rd` | 9.23 / 10.84 ms | 34.32 / 36.13 ms | **3.7×** |
| `Hebbal → Electronic City` | 23.60 / 25.62 ms | 1308.31 / 1317.70 ms | **55.4×** |
| `Murugeshpalya → Whitefield` | 36.16 / 40.63 ms | 994.52 / 1026.45 ms | **27.5×** |

`cProfile` isolated **96.6%** of total query time inside `ParetoDijkstraRouter._add_to_frontier` (`backend/app/routing/pareto_router.py:354-444`):
- `_canonical_key(cand)` (full path tuple construction) is recomputed inside the inner farthest-point loop (~176,205 calls on `Bannerghatta NP → Brigade Rd`).
- `min(sum((cv[d] - sv[d]) ** 2 for d in range(4)) ...)` recomputes all pairwise distances from scratch in `O(K³·D)` on every frontier truncation (amplified by parallel overlapping `365`/`G-4` stops).

Per Batch 1 scope rules, `pareto_router.py` was **not modified**. Recommended pre-Batch-2 fix: precompute `_canonical_key` once per candidate and maintain incremental `best_sq_dist[]` with unrolled 4-term arithmetic (zero semantic change).

## 10. Deferred / Unresolved Items

- Migration `009` generation & live PostGIS upgrade (deferred until after Batch 1 review).
- Batches 2–5, `V-335E` (`uncertain`), legacy `bmtc_201_*` / `201-G`, `KIA-9`.
- `batch1_geometries.json` integration into `backend/app/routing/geometry.py` live map serving.
- `ParetoDijkstraRouter._add_to_frontier` implementation-level optimization before Batch 2.
- Regeneration command:
  ```powershell
  python backend/scripts/apply_m3d_batch1.py --gtfs-zip "<path-to-bmtc.zip>"
  ```
