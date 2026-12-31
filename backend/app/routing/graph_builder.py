import math
from collections import defaultdict
from typing import Dict, Any, List, Tuple
from app.routing.graph import TransitNetwork, haversine_distance_meters
from app.routing.multimodal_graph import (
    MultimodalGraph,
    GraphNode,
    GraphEdge,
    EdgeType,
)

AUTO_TRANSFER_MAX_METERS = 350.0


def find_auto_transfer_pairs(
    stop_items: List[Dict[str, Any]],
    threshold_m: float = AUTO_TRANSFER_MAX_METERS,
) -> List[Tuple[Dict[str, Any], Dict[str, Any], float]]:
    """
    Finds all unordered stop pairs eligible for automatic interchange generation
    within threshold_m using a conservative spatial grid index.

    Cell widths are strictly >= threshold_m in both latitude and longitude across
    the input stops' latitude envelope, so checking the 3x3 neighborhood is exact
    with respect to brute-force O(N^2) Haversine scanning while remaining O(N) on
    typical urban stop distributions. Results are returned deterministically in
    (i, j) index order with i < j.
    """
    if len(stop_items) < 2 or threshold_m <= 0.0:
        return []

    max_abs_lat = min(85.0, max(abs(float(s["lat"])) for s in stop_items))
    # Conservative meters-per-degree bounds (slightly below true local values so
    # cell spans are always >= threshold_m even at floating-point boundaries).
    lat_step = threshold_m / 110500.0
    lon_step = threshold_m / (111000.0 * math.cos(math.radians(max_abs_lat)))

    buckets: Dict[Tuple[int, int], List[int]] = defaultdict(list)
    cell_coords: List[Tuple[int, int]] = []
    for idx, stop in enumerate(stop_items):
        cy = math.floor(float(stop["lat"]) / lat_step)
        cx = math.floor(float(stop["lon"]) / lon_step)
        cell_coords.append((cy, cx))
        buckets[(cy, cx)].append(idx)

    pairs: List[Tuple[Dict[str, Any], Dict[str, Any], float]] = []
    for i, s1 in enumerate(stop_items):
        cy, cx = cell_coords[i]
        h1 = bool(s1.get("transfer_hub"))
        candidate_indices: List[int] = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for j in buckets.get((cy + dy, cx + dx), ()):
                    if j > i:
                        candidate_indices.append(j)
        candidate_indices.sort()
        for j in candidate_indices:
            s2 = stop_items[j]
            if s1["mode"] != s2["mode"] or h1 or s2.get("transfer_hub"):
                dist_m = haversine_distance_meters(s1["lat"], s1["lon"], s2["lat"], s2["lon"])
                if dist_m <= threshold_m:
                    pairs.append((s1, s2, dist_m))
    return pairs


def build_multimodal_graph_from_network(network: TransitNetwork) -> MultimodalGraph:
    """
    Builds a complete MultimodalGraph from a loaded TransitNetwork.
    Translates stops, transit segments, and transfer edges into graph nodes and directed edges.
    """
    graph = MultimodalGraph()

    # 1. Add all stops as graph nodes
    for stop_id, stop in network.stops.items():
        node = GraphNode(
            node_id=stop_id,
            name=stop["name"],
            lat=stop["lat"],
            lon=stop["lon"],
            mode=stop.get("mode", "transit"),
            line_name=stop.get("line"),
            is_transfer_hub=stop.get("transfer_hub", False),
        )
        graph.add_node(node)

    # 2. Add transit segment edges from routes
    for route_id, route in network.routes.items():
        stops = route["stops"]
        seg_times = route["segment_travel_times"]
        mode = route["mode"]
        agency = route.get("agency", "Transit")
        fare_tier = route.get("fare_tier", "ordinary")
        headway = route.get("headway_seconds", 360)

        for i in range(len(stops) - 1):
            from_stop_id = stops[i]
            to_stop_id = stops[i + 1]
            dur_sec = seg_times[i] if i < len(seg_times) else 180

            from_stop = network.get_stop(from_stop_id)
            to_stop = network.get_stop(to_stop_id)
            if not from_stop or not to_stop:
                continue

            dist_m = haversine_distance_meters(
                from_stop["lat"], from_stop["lon"],
                to_stop["lat"], to_stop["lon"]
            ) * 1.15

            # Calculate base leg fare.
            # Metro (BMRCL) and BMTC (ordinary / vajra) use cumulative distance-based
            # slab fares in Pareto search (app.routing.fares), so individual segment
            # edges carry 0.0 base fare and expose fare_tier via edge metadata.
            edge_metadata: Dict[str, Any] = {}
            if fare_tier == "metro_standard":
                leg_fare = 0.0
            elif fare_tier in ("bmtc_ordinary", "bmtc_vajra"):
                leg_fare = 0.0
                edge_metadata["fare_tier"] = fare_tier
            else:
                leg_fare = 2.5

            edge = GraphEdge(
                edge_id=f"{route_id}_{i}_{from_stop_id}_{to_stop_id}",
                from_node=from_stop_id,
                to_node=to_stop_id,
                edge_type=EdgeType.TRANSIT,
                mode=mode,
                distance_meters=dist_m,
                base_duration_sec=dur_sec,
                base_fare_inr=leg_fare,
                route_id=route_id,
                route_name=route["name"],
                agency=agency,
                headway_sec=headway,
                metadata=edge_metadata,
            )
            graph.add_edge(edge)

    # 3. Add transfer edges between nearby stops
    existing_transfers = set()
    for edge_data in network.transfer_edges:
        from_id = edge_data["from_stop"]
        to_id = edge_data["to_stop"]
        existing_transfers.add((from_id, to_id))
        if from_id in network.stops and to_id in network.stops:
            from_stop = network.stops[from_id]
            to_stop = network.stops[to_id]
            raw_metadata = dict(edge_data.get("metadata") or {})
            flag_top = edge_data.get("internal_metro_transfer")
            flag_meta = raw_metadata.get("internal_metro_transfer")
            if flag_top is not None and not isinstance(flag_top, bool):
                raise ValueError(
                    f"Transfer {from_id} -> {to_id} internal_metro_transfer must be boolean"
                )
            if flag_meta is not None and not isinstance(flag_meta, bool):
                raise ValueError(
                    f"Transfer {from_id} -> {to_id} metadata.internal_metro_transfer must be boolean"
                )
            is_internal_metro = bool(flag_top is True or flag_meta is True)
            if flag_top is False and flag_meta is True:
                raise ValueError(
                    f"Conflicting internal_metro_transfer flags on transfer {from_id} -> {to_id}"
                )
            if is_internal_metro:
                if from_stop.get("mode") != "metro" or to_stop.get("mode") != "metro":
                    raise ValueError(
                        f"internal_metro_transfer=True is only allowed between metro stops "
                        f"({from_id}:{from_stop.get('mode')} -> {to_id}:{to_stop.get('mode')})"
                    )
                raw_metadata["internal_metro_transfer"] = True
            elif "internal_metro_transfer" in raw_metadata:
                raw_metadata["internal_metro_transfer"] = False

            edge = GraphEdge(
                edge_id=f"transfer_{from_id}_{to_id}",
                from_node=from_id,
                to_node=to_id,
                edge_type=EdgeType.TRANSFER,
                mode="walk",
                distance_meters=edge_data["distance_meters"],
                base_duration_sec=edge_data["walking_duration_sec"],
                base_fare_inr=0.0,
                route_name="Transfer Walk",
                headway_sec=0,
                metadata=raw_metadata,
            )
            graph.add_edge(edge)

    # 4. Automatic pedestrian interchange generation between close cross-modal/hub stops (<= 350m)
    # Uses an exact spatial grid index; auto-generated edges are never internal paid-area metro transfers.
    stop_items = list(network.stops.values())
    for s1, s2, dist_m in find_auto_transfer_pairs(stop_items, threshold_m=AUTO_TRANSFER_MAX_METERS):
        for u, v in [(s1, s2), (s2, s1)]:
            if (u["id"], v["id"]) not in existing_transfers:
                existing_transfers.add((u["id"], v["id"]))
                actual_walk = round(dist_m * 1.20, 1)
                walk_sec = max(30, int(actual_walk / 1.2))
                graph.add_edge(GraphEdge(
                    edge_id=f"auto_transfer_{u['id']}_{v['id']}",
                    from_node=u["id"],
                    to_node=v["id"],
                    edge_type=EdgeType.TRANSFER,
                    mode="walk",
                    distance_meters=actual_walk,
                    base_duration_sec=walk_sec,
                    base_fare_inr=0.0,
                    route_name="Interchange Walk",
                    headway_sec=0,
                ))

    # 5. Copy any existing dynamic delays
    for (u, v, route_id), delay in network.dynamic_delays.items():
        graph.set_dynamic_delay(u, v, route_id, delay)

    return graph
