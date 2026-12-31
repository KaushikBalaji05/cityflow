"""Compile reviewed directed OSM route relations to graph stop pairs. Requires osmium."""
import argparse
import json
import math
from pathlib import Path

import osmium

from app.routing.graph import haversine_distance_meters


# Each pair maps a fixture stop to its direction-specific relation stop/platform.
# A zero means the exact platform has not been identified on that relation.
LINES = [
    ("metro_purple_eastbound", 7841331, "metro_purple_westbound", 1798771, {
        "metro_challaghatta": (11248381604, 11248381605), "metro_kengeri": (7784456820, 9048813172),
        "metro_kengeri_bus_terminal": (7784456818, 9048813173), "metro_pattanagere": (9048813175, 9048813174),
        "metro_jnanabharathi": (5760197776, 9048813176), "metro_rr_nagar": (5760197777, 1576912366),
        "metro_nayandahalli": (5760197778, 1576912437), "metro_mysuru_road": (5760197781, 568345526),
        "metro_deepanjali_nagar": (5760197782, 568345184), "metro_attiguppe": (5760197783, 1565099087),
        "metro_vijayanagar": (5760197784, 1565099088), "metro_hosahalli": (5760197785, 1565099143),
        "metro_magadi_road": (5760197786, 1820408689), "metro_city_railway": (5760197788, 1560067666),
        "metro_majestic": (5760197800, 5305932617), "metro_central_college": (5760197802, 1087823607),
        "metro_vidhana_soudha": (5760197799, 568344479), "metro_cubbon_park": (5760197798, 3343297219),
        "metro_mg_road": (5760197795, 850782876), "metro_trinity": (5760197794, 428847118),
        "metro_halasuru": (5760197793, 431524247), "metro_indiranagar": (5760197792, 850782880),
        "metro_swami_vivekananda": (5760197790, 850782866), "metro_baiyappanahalli": (5760197769, 568363732),
        "metro_benniganahalli": (11248381603, 4548694596), "metro_kr_puram": (10761647016, 4548694631),
        "metro_singayyanapalya": (10761647036, 10761647035), "metro_garudacharpalya": (10761647034, 10761647033),
        "metro_hoodi": (10761647032, 2643922981), "metro_seetharampalya": (10763340457, 1576856364),
        "metro_kundalahalli": (10761647030, 10761647029), "metro_nallurhalli": (10761647028, 10761647027),
        "metro_sathya_sai_hospital": (10761647026, 10761647025), "metro_itpl": (10761647024, 10761647023),
        "metro_kadugodi_tree_park": (10761647022, 10761647021), "metro_hopefarm": (10761647020, 10761647019),
        "metro_whitefield": (10761647018, 10761647017),
    }),
    ("metro_green_southbound", 7842287, "metro_green_northbound", 1798772, {
        "metro_madavara": (12316543761, 12316543760), "metro_chikkabidarakallu": (12316543763, 12316543762),
        "metro_manjunathanagara": (12316543764, 12316543765), "metro_nagasandra": (1485686845, 5954688564),
        "metro_dasarahalli": (1485686896, 5954688572), "metro_jalahalli": (1565099155, 5954688578),
        "metro_peenya_industry": (1485686846, 5760198620), "metro_peenya": (3379412454, 5760198625),
        "metro_goraguntepalya": (668972579, 5760198626),
        "metro_yeshwanthpur": (568362567, 5760198627), "metro_sandal_soap": (1565099095, 5760198629),
        "metro_mahalakshmi": (1565099091, 5760198630), "metro_rajajinagar": (1565099120, 5760198632),
        "metro_mahakavi_kuvempu_road": (1565099154, 5760198631), "metro_srirampura": (5760198624, 1565099078),
        "metro_sampige_road": (1548828179, 5760198623), "metro_majestic": (5464787094, 5760198468),
        "metro_chickpete": (1548300484, 5760198469), "metro_kr_market": (1524381523, 5760198473),
        "metro_national_college": (1524381509, 5760198474), "metro_lalbagh": (1437223296, 5760198472),
        "metro_south_end_circle": (568351345, 5760198471), "metro_jayanagar": (1565099131, 5760198470),
        "metro_rv_road": (1565099104, 5760198467), "metro_banashankari": (1070314237, 5760198466),
        "metro_jp_nagar": (1565099119, 5760198465), "metro_yelachenahalli": (699576784, 5760198464),
        "metro_konanakunte_cross": (7235254981, 7235254980), "metro_doddakallasandra": (7235254983, 7235254982),
        "metro_vajarahalli": (7235263986, 5760198460), "metro_thalaghattapura": (7235263989, 5760198459),
        "metro_silk_institute": (5760198458, 7235263991),
    }),
    ("metro_yellow_southbound", 19421944, "metro_yellow_northbound", 19421927, {
        "metro_rv_road": (13046011007, 0),  # NB relation 19421927 currently omits RV Road stop member
        "metro_ragigudda": (13046011006, 13046011005), "metro_jayadeva_hospital": (13046007578, 13046007577),
        "metro_btm_layout": (13046007575, 13046007576), "metro_central_silk_board": (13046007574, 12040966324),
        "metro_bommanahalli": (13046007573, 13046007572), "metro_hongasandra": (13046007571, 13046007570),
        "metro_kudlu_gate": (5018250572, 13046007569), "metro_singasandra": (13046007568, 13046007567),
        "metro_hosa_road": (13046007566, 13046007564), "metro_beratena_agrahara": (13046007563, 13046007562),
        "metro_electronic_city": (13046007557, 13046007556), "metro_konappana_agrahara": (13046007549, 13046007548),
        "metro_huskur_road": (13046007543, 13046007542), "metro_hebbagodi": (13046007541, 13046007540),
        "metro_bommasandra": (13046007539, 13046007538),
    }),
    ("metro_pink_northbound", 21817260, "metro_pink_southbound", 21817259, {
        "metro_kalena_agrahara": (14330409085, 14330409086), "metro_hulimavu": (14330409083, 14330409084),
        "metro_iim_bangalore": (14330409082, 14330409081), "metro_jp_nagar_4th_phase": (14330409079, 14330409080),
        "metro_jayadeva_hospital": (14330409075, 14330409076), "metro_suddagunte_palya": (14330409077, 14330409078),
    }),
    ("bmtc_335e_eastbound", 14419835, "bmtc_335e_westbound", 1938848, {
        "bus_majestic_kbs": (2398074914, 2398074914), "bus_corporation": (452414811, 2393695722),
        "bus_richmond_circle": (3356616804, 428836836), "bus_mayo_hall": (4846787925, 0),
        "bus_kodihalli": (3304100394, 316997347), "bus_murugeshpalya": (3298916256, 0),
        "bus_hal_main_gate": (1467246058, 1454651907), "bus_marathahalli_bridge": (2477336840, 9862573405),
        "bus_kundalahalli_gate": (0, 2485090588), "bus_graphite_india": (2600915519, 825452795),
        "bus_itpl_main_gate": (2475474263, 0), "bus_hopefarm": (825452159, 1368829037),
    }),
]


def chains(ways):
    """Join only consecutive ways sharing their actual OSM end node."""
    runs = []
    for i, nodes in enumerate(ways):
        if len(nodes) < 2:
            runs.append([])
            continue
        if runs and runs[-1] and runs[-1][-1] in (nodes[0], nodes[-1]):
            if runs[-1][-1] == nodes[-1]:
                nodes = nodes[::-1]
            runs[-1].extend(nodes[1:])
        else:
            following = ways[i + 1] if i + 1 < len(ways) else []
            if following and nodes[0] in (following[0], following[-1]):
                nodes = nodes[::-1]
            runs.append(nodes.copy())
    return [run for run in runs if len(run) > 1]


def meters(a, b):
    return haversine_distance_meters(a[1], a[0], b[1], b[0])


def nearest_on_runs(runs, point):
    """Project a platform onto a mapped way, retaining its position within the run."""
    lon_scale = math.cos(math.radians(point[1]))
    best = None
    for ri, run in enumerate(runs):
        for i, (a, b) in enumerate(zip(run, run[1:])):
            dx, dy = (b[0] - a[0]) * lon_scale, b[1] - a[1]
            length_squared = dx * dx + dy * dy
            if not length_squared:
                continue
            t = ((point[0] - a[0]) * lon_scale * dx + (point[1] - a[1]) * dy) / length_squared
            t = max(0, min(1, t))
            projected = [a[j] + t * (b[j] - a[j]) for j in (0, 1)]
            candidate = (meters(point, projected), ri, i + t, projected)
            if best is None or candidate < best:
                best = candidate
    return best


# Relations whose verified OSM track ways carry role="route" instead of empty role.
# Scoped explicitly so unrelated transport relations keep strict empty-role filtering.
ALLOW_ROUTE_ROLE_RELATIONS = {19421944}  # Yellow Line SB (way/513335365: Silk Board -> Bommasandra)


def compile_catalog(source, network):
    relations = {}
    wanted = {line[i] for line in LINES for i in (1, 3)}
    for rel in osmium.FileProcessor(source, osmium.osm.RELATION).with_filter(osmium.filter.IdFilter(wanted)):
        allowed_way_roles = ("", "route") if rel.id in ALLOW_ROUTE_ROLE_RELATIONS else ("",)
        relations[rel.id] = ([m.ref for m in rel.members if m.type == "w" and m.role in allowed_way_roles],
                             [m.ref for m in rel.members if m.type == "n" and m.role.startswith(("stop", "platform"))])
    way_ids = {w for ways, _ in relations.values() for w in ways}
    ways = {w.id: [n.ref for n in w.nodes] for w in
            osmium.FileProcessor(source, osmium.osm.WAY).with_filter(osmium.filter.IdFilter(way_ids))}
    node_ids = {n for way in ways.values() for n in way} | {n for _, stops in relations.values() for n in stops}
    coords = {n.id: [n.location.lon, n.location.lat] for n in
              osmium.FileProcessor(source, osmium.osm.NODE).with_filter(osmium.filter.IdFilter(node_ids))}
    stops = {s["id"]: [s["lon"], s["lat"]] for s in network["stops"]}
    routes = {r["id"]: r["stops"] for r in network["transit_routes"]}
    catalog = {}
    for forward, fr, reverse, rr, mapping in LINES:
        for direction, (route, relation) in enumerate([(forward, fr), (reverse, rr)]):
            members, platforms = relations.get(relation, ([], []))
            runs = [[coords[n] for n in run] for run in chains([ways.get(w, []) for w in members])
                    if all(n in coords for n in run)]
            anchors = {}
            for stop, pair in mapping.items():
                node = pair[direction]
                if node not in platforms or node not in coords or meters(stops[stop], coords[node]) > 250:
                    continue
                nearest = nearest_on_runs(runs, coords[node])
                if nearest and nearest[0] <= 50:
                    anchors[stop] = (*nearest[1:], platforms.index(node))
            segments = {}
            for a, b in zip(routes[route], routes[route][1:]):
                if a not in anchors or b not in anchors:
                    continue
                run, start, first_point, boarding = anchors[a]
                end_run, end, last_point, alighting = anchors[b]
                if run == end_run and start < end and boarding < alighting:
                    interior = runs[run][math.floor(start) + 1:math.ceil(end)]
                    segments[f"{a}/{b}"] = [first_point, *interior, last_point]
            catalog[route] = {"source": f"https://www.openstreetmap.org/relation/{relation}", "segments": segments}
    return catalog


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("network", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = compile_catalog(args.source, json.loads(args.network.read_text(encoding="utf-8")))
    temp = args.output.with_suffix(".tmp")
    temp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    temp.replace(args.output)
    for route, record in data.items():
        print(route, len(record["segments"]), "directed segments")
