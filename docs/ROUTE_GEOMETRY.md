# Route geometry and planner validation

CityFlow selects and ranks journeys with its existing routing engine. At the HTTP boundary a display-only step resolves each returned leg. A direct cab option can consist of one road route. A walking, bus, Metro and walking itinerary keeps four separate legs. The code never submits the entire transit itinerary to a road router.

## Original rendering defect

The direct walking and driving builders, access-edge construction and transit graph builder supplied pairs of endpoints in the existing `polyline` field. Grouping transit edges concatenated those pairs. MapLibre interpreted them as real line geometry. The diagram therefore looked plausible for nearby stops and became a diagonal across town for a long road leg. The old React map also depended on changing callbacks in its initialization effect and could destroy the map during ordinary edits.

## Road engine decision

| Engine | Local deployment and tradeoff for CityFlow |
| --- | --- |
| GraphHopper 11.1 | One Java process and one Bengaluru graph serve the foot and car profiles. The same config ran on native Windows and in Linux Docker. Car turn restrictions are enabled. Apache 2.0. |
| Valhalla | Tiled OSM graph, dynamic pedestrian and auto costing, and maintained Linux container tooling. A viable alternative if the project later needs its additional costing features. MIT. |
| OSRM | Mature Linux Docker tooling and fast preprocessed routes. Its usual deployment preprocesses a dataset per Lua profile, which adds a second graph/service for this two-profile use. BSD 2-Clause. |

All three depend on the underlying OSM coverage and access tags. GraphHopper met both profile requirements with the installed Windows JVM. Only GraphHopper was installed and measured. User journey coordinates go to the configured local service. OpenFreeMap still serves the browser basemap and existing geocoding provider rules still apply. [GraphHopper](https://github.com/graphhopper/graphhopper/tree/11.1) · [Valhalla](https://github.com/valhalla/valhalla) · [OSRM](https://github.com/Project-OSRM/osrm-backend)

## Geometry contract

Both GET and POST planning endpoints retain the existing response structure. The enclosing journey ID and existing `leg_index` identify each leg. Mode, agency, endpoint coordinates/names/stop IDs, fare, duration, waits and transfer totals retain their meanings. The original model estimates still determine ranking. The distance printed in a journey can differ from the length of its mapped path.

| Field | Meaning |
| --- | --- |
| `route_id`, `stop_sequence` | Directed graph service and exact ordered transit stop IDs from the selected edges. Includes boarding and alighting stops. |
| `geometry_status` | `available`, `partial`, `unavailable` or `not_needed` for a zero-distance leg. |
| `polyline` | A complete continuous line in **[longitude, latitude]** order. Empty for an unavailable or partial leg. |
| `geometry_parts` | Independently renderable runs of a partially mapped leg, in travel order. Gaps stay empty. |
| `geometry_source`, `geometry_note` | Local road profile or OSM relation URL, plus an explanation when a path cannot be fully drawn. |

Road requests use the leg's two actual endpoints, unencoded coordinates, and foot or car costing. The backend checks coordinate bounds and rejects an endpoint snap over 75 m. It never adds a line from a pin to a snapped point. A mapped access, egress or transfer walk over the configured walking radius is withheld and labelled. Direct walking comparisons retain their original behavior. A short per-plan lookup budget, per-request deduplication and a connection-failure short circuit keep provider failures separate from itinerary selection.

## Transit coverage

The offline compiler maps the graph's directed services and stops to identified OSM route relations and their exact platform/stop members. It joins consecutive way members by shared OSM end-node identity. Each accepted graph stop lies within 250 m of its identified relation member. Projection of that member onto a relation way must be within 50 m. Both anchors must be ordered on the same continuous run and agree with the direction's platform order. Each output segment is cut from the actual ways. The compiler omits unknown, disconnected or badly displaced pairs.

| Directed source | Accepted adjacent graph pairs in this extract |
| --- | ---: |
| [Purple eastbound](https://www.openstreetmap.org/relation/7841331) / [westbound](https://www.openstreetmap.org/relation/1798771) | 4 / 4 |
| [Green southbound](https://www.openstreetmap.org/relation/7842287) / [northbound](https://www.openstreetmap.org/relation/1798772) | 8 / 9 |
| [335-E eastbound](https://www.openstreetmap.org/relation/14419835) / [westbound](https://www.openstreetmap.org/relation/1938848) | 1 / 0 |

The verified eastbound 335-E pair runs from ITPL Main Gate to Hope Farm. Other BMTC services currently lack reviewed, usable shapes. For example the fixture called Whitefield (Kadugodi) Metro is several kilometres from the relation's terminus. Moving the fixture would change routing, so the compiler rejects that match. The UI labels partial itineraries and retains the full leg list. Mapped segments represent OSM's recorded alignment, with no claim about current diversions, platform access or real-time train positions. OSM contributors supply the route data under the ODbL. [OSM attribution and licence](https://www.openstreetmap.org/copyright)

## Run on the prepared Windows machine

The JAR, regional extract, generated transit catalog and persistent graph are already in the ignored `data/raw/geometry` directory. From the repository root, start the native geometry service when it is needed:

```powershell
java -Xmx1400m -jar data/raw/geometry/graphhopper-web-11.1.jar server geometry/graphhopper.yml
```

In another shell, check `Invoke-RestMethod http://127.0.0.1:8989/health`, then run the existing API and frontend launchers. The API defaults to this loopback address. Optional process environment overrides are `GRAPHHOPPER_URL` and `TRANSIT_GEOMETRY_PATH`. An empty road URL disables road requests. Restart the API after replacing the transit catalog. The Java process can be stopped with Ctrl+C. The graph remains on disk.

### Prepare another checkout

Use a Java runtime compatible with GraphHopper 11.1 (tested with JDK 25), the project's Python virtual environment and these commands from the repository root. Run the extract steps into a fresh working directory or archive the old import when changing datasets. The PBF writer requires a new output file. Rebuild the graph cache when updating the PBF, profiles or engine.

```powershell
New-Item -ItemType Directory -Force data/raw/geometry | Out-Null
curl.exe -fLsS -o data/raw/geometry/graphhopper-web-11.1.jar https://repo.maven.apache.org/maven2/com/graphhopper/graphhopper-web/11.1/graphhopper-web-11.1.jar
Get-FileHash data/raw/geometry/graphhopper-web-11.1.jar -Algorithm SHA256
curl.exe -fLsS -o data/raw/geometry/karnataka.osm.pbf https://download.openstreetmap.fr/extracts/asia/india/karnataka.osm.pbf
.\backend\venv\Scripts\python -m pip install osmium==4.2.0
.\backend\venv\Scripts\python backend/scripts/extract_geometry_region.py data/raw/geometry/karnataka.osm.pbf data/raw/geometry/bengaluru.osm.pbf
Set-Location backend
.\venv\Scripts\python -m scripts.build_transit_geometry ../data/raw/geometry/karnataka.osm.pbf ../data/bengaluru/network.json ../data/raw/geometry/transit.json
Set-Location ..
```

Verified JAR SHA-256 is `8462f758d9ea49edaded557cec5c687a0a24f004ec371cd4daaeb0534824ea33`. The rolling Karnataka extract used for this run had SHA-256 `ad166a6c7b24e863f4c6b230bb6e000563567ed047056ae07f1221752ace8f55`. Archive that input externally for bit-for-bit reproduction. Pyosmium is an offline import dependency. The running API uses its existing HTTP client. [Karnataka extract provider](https://download.openstreetmap.fr/extracts/asia/india/)

The city filter uses bounds 77.35–77.90° E and 12.70–13.27° N. It includes crossing ways with an in-bounds node and preserves their referenced nodes and eligible restrictions. Routing near the extract boundary is limited. The road PBF was **16,624,278 bytes**, the native graph cache **44,089,851 bytes**, and GraphHopper reported **500,669 nodes and 619,175 edges**. An isolated Docker run used **876.6 MiB** in one post-query snapshot with a 2 GiB limit. This is a single observation, not peak import memory.

### Docker alternative

Use the prepared files above, Docker Desktop with Linux containers, and the geometry overlay alongside the regular Compose file:

```powershell
docker compose -f docker-compose.yml -f docker-compose.geometry.yml up -d graphhopper
Invoke-RestMethod http://127.0.0.1:8989/health
docker compose -f docker-compose.yml -f docker-compose.geometry.yml up -d backend
```

The override supplies the container hostname and read-only transit catalog to the backend. The router has a separate persistent graph volume. The default host port is 8989. Set `$env:GEOMETRY_PORT='18989'` to avoid a native router on the same port. The API container still uses port 8989 on its internal network. The isolated overlay router was health-checked and served both profiles. The full existing application stack was not redeployed during this validation.

## Validation record · 28 November 2026

| Check | Result |
| --- | --- |
| Baseline | 59 backend tests including isolated live PostGIS, 6 frontend tests, TypeScript and production build passed |
| Final | 71 backend tests including live PostGIS and seven regional geometry cases, 7 frontend tests, TypeScript and production build passed |
| Geometry gate before redesign | Walking only, BMTC, Metro, bus plus Metro, cab/auto, multiple transfers and incomplete coverage passed. Comparing every non-geometry response field before/after enrichment preserved journey identity, order, costs and transfers. |
| Reproduction of cross-city diagonal | Live autocomplete for Jalahalli and Ramamurthy Nagar returned Jalahalli 1st Main Road and Ramamurthy Nagar Bridge as the top hits. Using those exact endpoints, the API returned **517 walking vertices and 222 driving vertices**. These hits identify a road and bridge, not locality centroids. |
| Transit regressions | 66.1 m Murugeshpalya access and 87.7 m Whitefield egress retained. Offline and missing-middle tests return empty lines or separate runs. |
| Production browser | Edge at 1440×900, 1366×768, 820×1180 and 390×844. Map sizes were 1010×838, 956×706, 470×1118 and 390×278 respectively. No horizontal page overflow. |
| Interactions | Map expansion/picking, swapping, live geocoding with keyboard selection and credits, presets, all five objectives, alternative selection, steps, map key and network tools passed. Unit tests cover debounce, cancellation, late responses and error states. |
| External resources | OpenFreeMap supplied the basemap during browser QA. Tiles and live geocoding require their respective services. Local journey geometry works independently of these external map tiles. |

Run with the existing isolated QA PostGIS connection supplied as `TEST_POSTGIS_URL` (test database only):

```powershell
Set-Location backend
$env:TEST_LOCAL_GEOMETRY='1'
.\venv\Scripts\python -m pytest -q
Set-Location ../frontend
npm.cmd test
npm.cmd run build
.\node_modules\.bin\tsc.cmd --noEmit
```

Run browser QA against a running production build with the API, GraphHopper and geocoding services available. The browser driver is an optional QA dependency and uses installed Microsoft Edge:

```powershell
.\backend\venv\Scripts\python -m pip install playwright
.\backend\venv\Scripts\python frontend/qa/planner_browser.py --url http://127.0.0.1:3000 --output docs/qa
```

[Desktop screenshot](qa/planner-desktop.png) · [Mobile screenshot](qa/planner-mobile.png) · [Planner design system](PLANNER_DESIGN.md)

## Changed files

| Area | Files |
| --- | --- |
| Plan assembly and API | `backend/app/routing/{engine,graph_builder,geometry}.py`, `backend/app/schemas/journey.py`, `backend/app/api/v1/routes.py`, `backend/app/static/index.html` |
| Import and deployment | `backend/scripts/{extract_geometry_region,build_transit_geometry}.py`, `geometry/graphhopper.yml`, `docker-compose.geometry.yml` |
| Planner and map | `frontend/src/app/{page.tsx,layout.tsx,globals.css}`, `frontend/src/components/{Map,JourneyOptions,LocationSearch}.tsx`, `frontend/src/lib/journey-display.ts`, `frontend/src/types/journey.ts`, `frontend/next.config.ts` |
| QA | `backend/tests/test_geometry.py`, `frontend/src/app/page.test.tsx`, `frontend/src/lib/journey-display.test.ts`, `frontend/vitest.config.mts`, `frontend/qa/planner_browser.py`, desktop and mobile PNGs |
| Documentation | `README.md`, `docs/api/API_REFERENCE.md`, this guide and `docs/PLANNER_DESIGN.md` |
