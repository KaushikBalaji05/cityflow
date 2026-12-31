# CityFlow Stage 3 — Milestone 3B: BMTC Fare Model, Coordinate Repair & Router Optimisation

> Scope: Foundation and accuracy work prior to BMTC GTFS route import (M3C).
> No new BMTC routes or stops were added; migrations `001`–`008` remain untouched;
> no migration `009` was created; Namma Metro data and fare slabs are unchanged.

---

## 1. Official BMTC Fare Research & Active Model

### Sources & Effective Date
- **Primary policy order:** **KSRTC General Standing Order (GSO) No. 832** (dated November 4, 2026; effective midnight November 4–5, 2026) implementing the **Public Transport Fare Regulatory Committee (PTFRC)** fare revision across Karnataka's state transport corporations, including BMTC (~33–35% stage-wise hike).
- **Confirmed by available GSO/reporting evidence:**
  - **Ordinary (non-AC) city services:** Minimum **₹10** (Stage 1, up to 2 km; previously ₹6), maximum city cap **₹45** (previously ₹35).
  - **Vajra (AC city) services:** Minimum **₹20** (previously ₹15), maximum city cap **₹90** (previously ₹75).
  - **Transfer policy:** Single BMTC tickets are **point-to-point per boarding with NO free bus-to-bus transfers**. Switching between two buses requires purchasing a separate ticket on the second bus.
- **Exclusions from default adult single-ticket calculation:**
  - **Shakti Scheme** (free travel for eligible women and transgender Karnataka residents on non-AC Ordinary/Express services).
  - **Revised November 2026 daily / monthly passes:** Non-AC Daily **₹100** (up from ₹80), Non-AC Monthly **₹1,500** (up from ₹1,200), Volvo/Vajra Daily **₹175** (up from ₹140), Diamond Volvo Monthly **₹2,500** (up from ₹2,000).
  - **Child fares** (60% of adult fare per GSO 832) and **Vayu Vajra** airport KIA services (up to ₹425).
- **Documented official gap:** The complete official BMTC stage-by-stage PDF matrix is not published in machine-readable form on `bmtc.karnataka.gov.in`.
- **Secondary corroboration & GTFS calibration:** Ordinary Stage 2–4 values (**₹18 / ₹25 / ₹30**) are corroborated by secondary reporting and the **Namma BMTC 2.0** GTFS snapshot via `Vonter/bmtc-gtfs` (`feed_version=20261228`, SHA-256 `61676fea58a92ace8e60309bfa306b7e0a1d9f3e997d6ec185a1add674b349f8`). Upper Ordinary bands (`> 8 km`) and intermediate Vajra bands are **empirically calibrated** from `fare_rules.txt` + `shapes.txt` in that GTFS snapshot (111 sampled pure Ordinary routes and all 61 matched pure Vajra routes). They are **not** officially published BMTC distance slabs; actual BMTC fares are indexed by route-defined ~2 km fare stages.

### Implemented Slab Tables (`backend/app/routing/fares.py`)

#### `BMTC_ORDINARY_SLABS_NOV_2026`
| Distance (km, inclusive) | Fare (₹) | Verification Basis |
|---|---:|---|
| 0 – 2 km | 10 | Confirmed by GSO/reporting evidence (GTFS p90 = 2.20 km) |
| 2 – 4 km | 18 | Secondary reporting + GTFS snapshot `20261228` (p90 = 4.21 km) |
| 4 – 6 km | 25 | Secondary reporting + GTFS snapshot `20261228` (p90 = 6.51 km) |
| 6 – 8 km | 30 | Secondary reporting + GTFS snapshot `20261228` (p90 = 8.54 km) |
| 8 – 14 km | 35 | GTFS-calibrated, not officially published (p90 = 13.74 km, max_med = 12.32 km) |
| 14 – 24 km | 38 | GTFS-calibrated, not officially published (p90 = 23.73 km, max_med = 20.32 km) |
| 24 – 34 km | 40 | GTFS-calibrated, not officially published (p90 = 33.59 km, max_med = 31.06 km) |
| 34 – 40 km | 42 | GTFS-calibrated, not officially published (med = 37.13 km, max_med = 35.90 km) |
| > 40 km | 45 | Maximum ordinary city cap (confirmed by GSO/reporting evidence) |

#### `BMTC_VAJRA_SLABS_NOV_2026`
| Distance (km, inclusive) | Fare (₹) | Verification Basis |
|---|---:|---|
| 0 – 2 km | 20 | Confirmed minimum (reporting evidence; GTFS max_med = 1.80 km) |
| 2 – 4 km | 25 | GTFS-calibrated, not officially published (max_med = 3.66 km) |
| 4 – 6 km | 30 | GTFS-calibrated, not officially published (max_med = 5.76 km) |
| 6 – 10 km | 40 | GTFS-calibrated, not officially published (p90 = 10.25 km, max_med = 9.86 km; **₹35 absent in feed**) |
| 10 – 14 km | 45 | GTFS-calibrated, not officially published (p90 = 13.86 km, max_med = 12.62 km) |
| 14 – 18 km | 50 | GTFS-calibrated, not officially published (p90 = 18.15 km, max_med = 17.35 km) |
| 18 – 22 km | 55 | GTFS-calibrated, not officially published (p90 = 23.00 km, max_med = 21.21 km) |
| 22 – 28 km | 60 | GTFS-calibrated, not officially published (p90 = 29.10 km, max_med = 27.18 km) |
| 28 – 34 km | 65 | GTFS-calibrated, not officially published (max_med = 32.30 km) |
| 34 – 42 km | 70 | GTFS-calibrated, not officially published (med = 38.13 km, max_med = 37.79 km) |
| 42 – 50 km | 75 | GTFS-calibrated, not officially published (med = 47.29 km) |
| 50 – 60 km | 80 | GTFS-calibrated, not officially published (med = 56.43 km, max_med = 58.65 km) |
| > 60 km | 90 | Maximum Vajra AC city cap (confirmed by reporting evidence) |

### Routing & Dominance Architecture
- `graph_builder.py` sets `base_fare_inr = 0.0` for `bmtc_ordinary` and `bmtc_vajra` edges and attaches `metadata={"fare_tier": fare_tier}`. Synthetic unit-test bus edges without `fare_tier` metadata continue using `base_fare_inr`.
- `SearchState` (`multimodal_graph.py`) adds `bus_dist_m: float = 0.0` and `bus_fare_tier: Optional[str] = None`.
- **Single-boarding invariant:** Continuing on the same `(route_id, fare_tier)` accumulates `bus_dist_m` and reprices via `calculate_bmtc_fare`. Boarding a different bus, entering metro, exiting via walk/non-internal transfer, or calling `finalized()` crystallizes the active bus fare into `non_metro_fare_inr`.
- **Pareto dominance:** When either state has `bus_dist_m > 0`, dominance requires identical `bus_fare_tier` and compares `(time_sec, non_metro_fare_inr, bus_dist_m, metro_dist_m, transfers, walk_dist_m)` so arrivals in the same slab with different cumulative distances cannot prune each other.
- **Leg fare allocation:** `engine.py._convert_state_to_journey` bills each grouped BMTC leg with `calculate_bmtc_fare(leg.distance_meters, leg_tier)` so leg fares sum cleanly to `journey.estimated_fare_inr`.
- **Namma Metro unchanged:** Continuous paid-area BMRCL FFC (`₹10–₹90`, effective Feb 9, 2025) behaviour is completely preserved.

---

## 2. BMTC Stop Coordinate Repairs (`data/bengaluru/network.json`)

All 7 flagged stops were independently verified against **both** `Vonter/bmtc-gtfs` (`20261228`) **and** `data/raw/geometry/karnataka.osm.pbf`. All existing stop IDs are preserved; provenance is recorded in `metadata.coordinate_corrections` (`stage: "3B"`).

| Stop ID | Old `(lat, lon)` | New `(lat, lon)` | Shift (m) | OSM Anchor | GTFS Match (sep.) |
|---|---|---|---:|---|---|
| `bus_kundalahalli_gate` | `(12.964800, 77.714500)` | `(12.955849, 77.713468)` | 1,001.7 | `node/2485090588` | `CxxLzAy1` (30 m) |
| `bus_hebbal_flyover` | `(13.035800, 77.597000)` | `(13.038897, 77.589616)` | 871.3 | `node/5303349404` | `qsp7MFZk` (32 m) |
| `bus_mahadevapura` | `(12.986000, 77.695000)` | `(12.988286, 77.689520)` | 645.9 | `node/12362143901` | `o1bD4vQy` (6.6 m) |
| `bus_tin_factory` | `(12.993000, 77.666000)` | `(12.996341, 77.668722)` | 474.8 | `node/4931120486` | `lQ8Frmts` (20 m) |
| `bus_bellandur_ecospace` | `(12.926000, 77.684500)` | `(12.928084, 77.681145)` | 431.4 | `node/14177265441` | `8KuJ8M0D` (33 m) |
| `bus_manyata_tech_park` | `(13.045000, 77.620000)` | `(13.041146, 77.620411)` | 430.9 | `node/7216699946` | `mGeDiWo1` (59 m) |
| `bus_richmond_circle` | `(12.969800, 77.598600)` | `(12.967433, 77.599419)` | 277.9 | `node/3356616804` | `8w2OPT70` (7 m) |

- **New valid interchange unlocked:** Moving `bus_tin_factory` placed it **31.5 m** from `metro_benniganahalli`, automatically generating a symmetric pedestrian `auto_transfer` (37.8 m / 31 s).
- **Sparse ORR gap documented:** `bus_mahadevapura ↔ bus_marathahalli_bridge` increased from `3,378.9 m` to **`3,782.0 m`** and was added to `metadata.known_data_gaps`. `approx_distance_m` for `manyata ↔ kalyan_nagar` (`3,553.1 m`) and `kalyan_nagar ↔ tin_factory` (`3,677.8 m`) were refreshed.
- **Database sync note:** Historical migrations `001`–`008` remain byte-for-byte unchanged. `test_migrations_005_006_frozen_and_007_matches_canonical_network_json` verifies `007_metro_completeness.sql` against the pre-3B snapshot until migration `009` is generated in M3C.
- **Frontend presets updated:** `bus_hebbal_flyover` and `bus_bellandur_ecospace` coordinates synced in `frontend/src/app/page.tsx` and `frontend/src/lib/api.ts`.

---

## 3. Adaptive Stop Clustering Design (`backend/scripts/bmtc_clustering.py`)

- **Algorithm:** Spatial-grid union-find clustering with `radius_m=100.0`, normalized Bengaluru stop-name folding (`hebbala→hebbal`, `manyatha→manyata`, `bellanduru→bellandur`, `kundanahalli→kundalahalli`, `majestic/kbs`), core-token Jaccard similarity (`>= 0.65`), and bay/platform preservation (`bay_merge_m=40.0` keeps distinct far-apart `PF-1` vs `PF-14` platforms separate).
- **Determinism:** Stops are sorted by `stop_id` before indexing; output sorted by `(normalized_name, gtfs_stop_ids)`. Provenance preserved via `gtfs_stop_ids[]`.
- **Full `bmtc.zip` validation (10,171 GTFS stops → 5,284 clusters):**
  - `singleton`: 1,216
  - `duplicate_pole` (`< 8 m`): 1,442
  - `opposite_side_pair` (`8–100 m`): 2,182
  - `hub_multi_bay` (`>= 3` stops or multi-bay, flagged `needs_manual_review`): 444
- **Major hubs:**
  - Majestic / KBS (350 m): 76 stops → 39 clusters (flags 37-stop KBS cluster, 348.8 m spread).
  - Central Silk Board (450 m): 30 stops → 4 clusters (flags 26-stop cluster, 192.3 m spread).
  - Hebbal (500 m): 8 stops → 5 clusters (3 opposite-side pairs).
  - KR Puram (450 m): 6 stops → 4 clusters (2 opposite-side pairs: Metro + Railway).
  - Banashankari (400 m): 15 stops → 3 clusters (flags 13-stop cluster, 123.5 m spread).
- **M3C caveat:** Single-linkage union-find can chain across large terminals (e.g. Majestic 348.8 m spread). M3C manual curation should enforce a maximum cluster diameter or anchor-relative radius when curating major bus stations.

---

## 4. Router Micro-Optimisation (`backend/app/routing/pareto_router.py`)

Hoisted `visited_nodes = {e[0].from_node for e in current.path}; visited_nodes.add(current.node_id)` outside the outgoing-edge loop.

### Independently Reproduced True-HEAD (`891e806`) vs M3B Comparison

| Query | Before e2e | After e2e | Before router | After router |
|---|---:|---:|---:|---:|
| Vijayanagar → Whitefield | 6.40 ms | 5.74 ms | 1.73 ms | 1.18 ms |
| Murugeshpalya → Whitefield | 33.17 ms | 30.41 ms | 13.08 ms | 11.40 ms |
| Indiranagar → Kalena Agrahara | 6.98 ms | 3.82 ms | 1.72 ms | 1.19 ms |
| Hebbal → Electronic City | 24.44 ms | 15.57 ms | 18.58 ms | 11.57 ms |
| Silk Board → ITPL | 28.59 ms | 25.26 ms | 13.98 ms | 13.62 ms |

- **End-to-end vs router-only:** End-to-end timings include virtual origin/destination stop lookup, per-request overlay construction, and `_convert_state_to_journey()` conversion; router-only timings measure `ParetoDijkstraRouter.search()` directly.
- **Isolated `visited_nodes` hoist speedup:** Approximately **1.05×–1.23×** on identical graph and M3B fare logic with exact Pareto equality verified across all 5 benchmark queries.
- **Correction note:** An earlier single-run baseline figure of `332.95 ms` for `Murugeshpalya → Whitefield` was a noisy/cold/contended outlier and must **not** be cited as a `9.2×` speedup.

---

## 5. Attribution & Licensing — `Vonter/bmtc-gtfs` (ODbL-1.0)

CityFlow uses **`Vonter/bmtc-gtfs`** (`https://github.com/Vonter/bmtc-gtfs`, snapshot `20261228`, commit `0fd5c06`, SHA-256 `61676fea58a92ace8e60309bfa306b7e0a1d9f3e997d6ec185a1add674b349f8`) as a reference and fare/stop cross-check dataset.

- **Licence:** Open Database License **ODbL-1.0** (`https://opendatacommons.org/licenses/odbl/1-0/`).
- **Attribution obligation:** Any public redistribution or user-facing deployment derived from `Vonter/bmtc-gtfs` must credit `Vonter/bmtc-gtfs` (and upstream **Namma BMTC / OpenStreetMap** contributors where applicable) and state that the data is available under ODbL-1.0.
- **Share-Alike obligation:** Any publicly distributed Derivative Database produced from `Vonter/bmtc-gtfs` (including future M3C imported BMTC stop/route tables derived from it) must also be made available under ODbL-1.0 (or a compatible license) with clear documentation of changes. Note: `bmtc.zip` itself is kept outside the Git repository.
