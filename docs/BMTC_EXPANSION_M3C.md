# CityFlow Stage 3 — Milestone M3C: BMTC GTFS Compiler & Existing Corridor Audit

> Scope: Hardened deterministic stop clustering, reusable BMTC GTFS compiler,
> validation on the audited `Vonter/bmtc-gtfs` snapshot (`20261228`), and
> separate repair proposals for the 4 existing BMTC corridors.
> **Canonical `data/bengaluru/network.json` was NOT overwritten.**
> Migrations `001–008`, live PostgreSQL/PostGIS, Docker, BMRCL metro data/fares,
> and the Tin Factory ↔ Benniganahalli transfer were untouched.

---

## 1. Source Snapshot & Licensing (ODbL-1.0)

- **Repository:** `https://github.com/Vonter/bmtc-gtfs`
- **Feed version / snapshot:** `20261228` (`20261228` → `20271228`)
- **Local archive:** `C:\Users\kaush\AppData\Local\Temp\cityflow_bmtc_research\bmtc.zip` (89,828,371 bytes; **not committed**)
- **Verified SHA-256:** `61676fea58a92ace8e60309bfa306b7e0a1d9f3e997d6ec185a1add674b349f8`
- **License:** Open Database License **ODbL-1.0** (`https://opendatacommons.org/licenses/odbl/1-0/`)
- **Attribution & Share-Alike:** Any public redistribution or Derivative Database produced from `Vonter/bmtc-gtfs` must credit `Vonter/bmtc-gtfs` (plus Namma BMTC / OpenStreetMap contributors), state ODbL-1.0 licensing, document changes, and release the Derivative Database under ODbL-1.0 (or compatible license).
- **Provenance boundary:** GTFS-derived outputs live strictly under `data/bengaluru/gtfs_compiled/` and are **not** official BMTC verified data unless separately confirmed.

---

## 2. Hardened Stop Clustering (`backend/scripts/bmtc_clustering.py`)

Improvements implemented over M3B:
1. **Input validation & deterministic deduplication (`validate_and_deduplicate_stops`):** Rejects blank `stop_id`, non-finite/bool/out-of-range coordinates, optional `bounds` violations, and duplicate `stop_id`s (sorted canonically; duplicates recorded as `RejectedStop(..., reason="duplicate_stop_id")`).
2. **Complete-linkage maximum diameter (`max_diameter_m=120.0`):** Candidate pairs within `radius_m=100.0` are sorted by `(round(dist, 6), i, j)` and merged only if **every** pairwise distance across the resulting cluster is `<= max_diameter_m`. Eliminates single-linkage chaining.
3. **Bay/platform chain guard (`bay_merge_m=40.0`):** Tracks all explicit bay/platform tags per component and blocks any merge that would place two differently tagged bays farther apart than `bay_merge_m` in the same cluster — even when bridged by untagged intermediate stops.
4. **Backwards compatibility:** `cluster_gtfs_stops(...)` preserved; `cluster_gtfs_stops_with_report(...)` returns `(clusters, rejected_stops)`.

### Before vs After Hub Validation (`bmtc.zip`, `r=100 m`, `max_diameter=120 m`, `bay_merge=40 m`)

| Hub (search radius) | Stops | M3B Single-Linkage | M3C Hardened | Notes |
|---|---:|---|---|---|
| **Majestic / KBS** (`350 m`) | 76 | 39 clusters (`max=348.8 m`) | **49 clusters (`max=107.1 m`)** | Bay guard split far-apart platforms (prev. diameter-only exp. gave 43) |
| **Central Silk Board** (`450 m`) | 30 | 4 clusters (`max=192.3 m`) | **12 clusters (`max=110.7 m`)** | Clean bay groups (`2a/3a/4a`, `2b–4c`, `1a/1b`, `1c–3d`) |
| **Hebbal** (`500 m`) | 8 | 5 clusters (`max=85.3 m`) | **5 clusters (`max=85.3 m`)** | 3 clean opposite-side pairs |
| **KR Puram** (`450 m`) | 6 | 4 clusters (`max=67.3 m`) | **4 clusters (`max=67.3 m`)** | Metro + Railway opposite-side pairs |
| **Banashankari** (`400 m`) | 15 | 3 clusters (`max=123.5 m`) | **4 clusters (`max=119.8 m`)** | 2 multi-bay review clusters |
| **Full feed** | 10,171 | 5,284 clusters (`max=348.8 m`) | **5,342 clusters (`max=119.8 m`)** | 49 out-of-bounds stops rejected; 456 multi-bay review clusters |

---

## 3. Deterministic GTFS Compiler (`backend/scripts/bmtc_gtfs_compiler.py`)

Capabilities:
- SHA-256 archive verification (fails loudly on mismatch).
- Full parsing & FK validation of `stops.txt`, `routes.txt`, `trips.txt`, `stop_times.txt`, and `shapes.txt`.
- Sequence validation (monotonic sorting, duplicate `stop_sequence` rejection, `< 2` stops rejected, `< 5` stops warned, negative durations rejected, segment speeds `< 2` or `> 65 km/h` warned).
- Explicit fare-tier classification strictly from `route_desc` tokens (mixed/airport/Vistara/unknown tagged `uncertain` with `low` confidence; never guesses from route name alone; M3B fare slabs untouched).
- Cardinal direction normalization from endpoint bearing while preserving raw `gtfs_direction_id` and `headsign`.
- Trip grouping into distinct `(route_id, direction_id, tuple(stop_ids))` patterns preserving all route variants and computing median segment durations.
- Real shape geometry export for matched corridor patterns without fabricating missing shapes.

### Snapshot Run Summary (`data/bengaluru/gtfs_compiled/`)

| Metric | Count |
|---|---:|
| Raw / Accepted / Rejected stops | `10,171` / `10,122` / `49` (`out_of_bounds`) |
| Raw / Accepted routes | `5,005` / `5,005` |
| Raw / Accepted / Rejected trips | `67,343` / `67,343` / `0` |
| Raw `stop_times` | `2,126,568` (`474` rejected: `fk_missing_stop`) |
| Raw `shape_points` / Valid shapes | `4,247,587` / `8,657` |
| Compiled route-direction patterns | `8,582` (`8,582` with geometry, `0` without) |
| Fare-tier counts | `bmtc_ordinary: 4,879`, `bmtc_vajra: 72`, `uncertain: 54` |
| Warnings | `fewer_than_5_stops: 1,511`, `implausible_segment_speed: 1,232`, `loop_or_repeated_stop: 1` |

Generated files under `data/bengaluru/gtfs_compiled/` (total ~7.17 MB):
- **Tracked in Git (compact outputs, ~795 KB total):**
  - `manifest.json`
  - `stops_report.json`
  - `existing_corridor_proposals.json`
  - `candidate_geometries.json`
- **Excluded from Git via `.gitignore` (M3C Decision 1):**
  - `/data/bengaluru/gtfs_compiled/route_patterns_summary.json` (~6.37 MB; retained locally and deterministically regenerable — no other candidate JSON is ignored).

### Regeneration Command
```powershell
python backend/scripts/bmtc_gtfs_compiler.py `
  --gtfs-zip "C:\Users\kaush\AppData\Local\Temp\cityflow_bmtc_research\bmtc.zip" `
  --expected-sha256 "61676fea58a92ace8e60309bfa306b7e0a1d9f3e997d6ec185a1add674b349f8" `
  --network-json "data/bengaluru/network.json" `
  --output-dir "data/bengaluru/gtfs_compiled"
```

---

## 4. Approved M3C Decisions & Existing Corridor Repair Proposals

### Decision 1 — Exclude `route_patterns_summary.json`
- Added `/data/bengaluru/gtfs_compiled/route_patterns_summary.json` to `.gitignore` only.
- Local file remains intact; compiler continues regenerating it deterministically.
- All four compact artifacts remain unignored and reviewable in Git.

### Decision 2 — Route `201` Identity (`NEW-ID` Approach)
- **Existing IDs preserved (NOT reassigned):** `bmtc_201_eastbound` / `bmtc_201_westbound` (*Banashankari ↔ Indiranagar*, 9 stops) are kept intact and explicitly flagged `unresolved_deprecated_pending_m3d`. Neither GTFS corridor is equivalent to the legacy Banashankari ↔ Indiranagar entry.
- **Distinct proposed new IDs for M3D review:**
  - GTFS `201` (`BMTC:7f03f3f2febc`, **Domlur ⇔ Srinagara**, 60/61 stops, ~5.2 km endpoint err): `bmtc_gtfs_201_eastbound` / `bmtc_gtfs_201_westbound`.
  - GTFS `201-G` (`BMTC:8adac5a0c091`, **Banashankari ⇔ Jeevanbheema Nagara**, 33/33 stops, ~2.2 km endpoint err): `bmtc_gtfs_201g_eastbound` / `bmtc_gtfs_201g_westbound`.
- **Evidence needed to resolve legacy `bmtc_201_*`:** Official BMTC route-201 timetable/stage chart or Namma BMTC 2.0 confirmation establishing whether any Banashankari ↔ Indiranagar 100ft Road service still operates or whether the legacy seed abbreviated/merged `201-G`.

### Decision 3 — `V-335E` Classification (`INVESTIGATE`)
- Fare tier remains **`uncertain` (`low` confidence)**; the separate 7-trip `BMTC:9e549c347c7d` record is kept separate. No fare slabs were modified.
- **Direct GTFS evidence verified from `bmtc.zip` (`20261228`):**
  - **Airport proximity (verified fact):** **`0`** stops mentioning `airport` / `kia` or north of `lat 13.15` across all `254` trips (`247` + `7`) on both `V-335E` records.
  - **Primary record `BMTC:2f6283bb6e81` (247 trips, `route_desc='Mobile ticketing; Vajra; Vayu Vajra'`):** `fare_rules.txt` spans **`₹20–₹70`** (`20, 25, 30, 40, 45, 50, 55, 60, 65, 70` — skips `₹35`), matching post-November 2026 BMTC **Vajra city AC** fares (NOT airport Vayu Vajra `₹200–₹425`).
  - **Secondary record `BMTC:9e549c347c7d` (7 WB trips, `route_desc='Mobile ticketing; Vayu Vajra'`):** **Identical** 43-stop westbound sequence to `BMTC:2f6283bb6e81`, with `fare_rules.txt` spanning **`₹15–₹55`** (`15, 20, 25, 30, 35, 40, 45, 50, 55`) — consistent with **pre-November 2026 city Vajra** fares (stale upstream entry).
  - **Corroborating upstream pattern:** Multiple other non-airport city AC routes in `routes.txt` carry `'Vayu Vajra'` (`V-500A`, `V-500E`, `V-500K`, `V-600K`, `V-G-3`, `V-365 KBS-RMM`), indicating upstream Namma BMTC 2.0 AC fleet/service tag conflation rather than airport service.
- **Remaining uncertainty:** Official BMTC confirmation of `V-335E` service classification (and whether `BMTC:9e549c347c7d` represents a stale schedule/fare export) is still required before moving `V-335E` from `uncertain` to `bmtc_vajra` in M3D.

### Summary Table

| Corridor | Status | Existing CityFlow | Matched GTFS Candidate(s) | Recommended Action (M3D) |
|---|---|---|---|---|
| **500-D** | `identity_match_expand_stops` | `bmtc_500d_*` (13 stops, `bmtc_ordinary`) | `BMTC:547f8d325735` (`500-D`, Ordinary, `36/36` stops, `172/166` trips, `0` speed warns) | Preserve `bmtc_500d_*` IDs; expand stops. Keep `V-500D` (`BMTC:5ec999e42040`, Vajra) separate; ignore 1-trip mislabelled `BMTC:0a7c0e45720a`. |
| **335-E** | `tier_uncertain_investigate` | `bmtc_335e_*` (16 stops, `short_name="335-E"`, `bmtc_vajra`) | `BMTC:2f6283bb6e81` (`V-335E`, `46/43` stops, `129/118` trips, `₹20–₹70`, `uncertain`) + `BMTC:9e549c347c7d` (7 WB trips, `₹15–₹55`, `uncertain`) | Keep `uncertain` and keep 7-trip record separate until official BMTC confirmation; then confirm `short_name="V-335E"`. |
| **201** | `identity_conflict_new_ids_proposed` | `bmtc_201_*` (9 stops, "Banashankari to Indiranagar", `unresolved_deprecated_pending_m3d`) | `BMTC:7f03f3f2febc` (`201`, Domlur ⇔ Srinagara → `bmtc_gtfs_201_*`) & `BMTC:8adac5a0c091` (`201-G`, Banashankari ⇔ JBN → `bmtc_gtfs_201g_*`) | Preserve `bmtc_201_*` deprecated/unresolved; import verified corridors under new distinct IDs in M3D. |
| **365** | `identity_match_partial_corridor_expand_stops` | `bmtc_365_*` (3 stops, Majestic → Jayadeva) | `BMTC:a0d04378f379` (`365`, Ordinary, Bannerughatta NP ⇔ Majestic KBS, `40/43` stops, `69/72` trips, `0` speed warns) | Preserve `bmtc_365_*` IDs; expand full Bannerughatta corridor. Keep `365-J` (`BMTC:45c9ae1e5081`) and `V-365` (`BMTC:a93c3a0eaf1e`) separate. |
