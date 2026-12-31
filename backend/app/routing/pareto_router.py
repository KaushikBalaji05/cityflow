import heapq
import math
from typing import Any, Dict, List, Optional, Set, Tuple
from app.routing.fares import (
    calculate_bmrcl_fare,
    calculate_bmtc_fare,
    get_bmtc_fare_tier,
    is_internal_metro_transfer,
)
from app.routing.graph import haversine_distance_meters
from app.routing.multimodal_graph import (
    MultimodalGraph,
    GraphNode,
    GraphEdge,
    EdgeType,
    SearchState,
)
from app.schemas.journey import RoutingObjective

RouteContext = Optional[Tuple[str, Optional[str]]]
LabelBucketKey = Tuple[str, RouteContext]


class ParetoDijkstraRouter:
    """
    Time-dependent Multi-Objective Pareto Graph Search (Multi-Criteria Dijkstra / Bicriterion A*).
    Computes Pareto-optimal frontier across (Time, Fare, Transfers, Walk Distance)
    with route-context-aware dominance to preserve valid same-route continuations.
    """
    def __init__(
        self,
        graph: Any,
        transfer_penalty_sec: int = 120,
        walking_speed_mps: float = 1.2
    ):
        self.graph = graph
        self.transfer_penalty_sec = transfer_penalty_sec
        self.walking_speed_mps = walking_speed_mps
        self.last_search_stats: Dict[str, int] = {
            "expanded": 0,
            "stale_skipped": 0,
            "pushed": 0,
            "heuristic_calls": 0,
        }

    @staticmethod
    def _route_context(state: SearchState) -> RouteContext:
        """
        Returns the active transit route context determining whether the next edge
        incurs a transfer penalty/count or headway wait:
        - (mode, route_id) when arriving on a TRANSIT edge with an explicit route_id
        - None when arriving at origin, via WALK/TRANSFER, or on an untagged transit edge
        """
        if not state.path:
            return None
        last_edge = state.path[-1][0]
        if last_edge.edge_type == EdgeType.TRANSIT and last_edge.route_id is not None:
            return (last_edge.mode, last_edge.route_id)
        return None

    def search(
        self,
        origin_id: str,
        destination_id: str,
        departure_time_sec: int = 0,
        allowed_modes: Optional[Set[str]] = None,
        max_labels_per_node: int = 16,
        max_transfers: int = 3
    ) -> List[SearchState]:
        """
        Executes Pareto search from origin_id to destination_id.
        Returns the non-dominated Pareto frontier of SearchState arriving at destination_id.
        """
        self.last_search_stats = {
            "expanded": 0,
            "stale_skipped": 0,
            "pushed": 0,
            "heuristic_calls": 0,
        }

        if origin_id not in self.graph.nodes or destination_id not in self.graph.nodes:
            return []

        if origin_id == destination_id:
            return [
                SearchState(
                    node_id=destination_id,
                    time_sec=departure_time_sec,
                    fare_inr=0.0,
                    transfers=0,
                    walk_dist_m=0.0,
                    current_mode="walk",
                    path=[]
                )
            ]

        # Non-dominated frontiers keyed by (node_id, route_context).
        # Keeping dominance within identical route context prevents a slightly faster
        # arrival on route R2 from pruning an active continuation on route R1.
        node_labels: Dict[LabelBucketKey, List[SearchState]] = {}

        # Per-search local heuristic memo keyed by (node_id, destination_id); never shared.
        heuristic_cache: Dict[Tuple[str, str], float] = {}

        def cached_heuristic(node_id: str) -> float:
            h_key = (node_id, destination_id)
            h_val = heuristic_cache.get(h_key)
            if h_val is None:
                h_val = self._heuristic_time(node_id, destination_id)
                heuristic_cache[h_key] = h_val
                self.last_search_stats["heuristic_calls"] += 1
            return h_val

        # Priority Queue stores: (primary_key, insertion_counter, SearchState)
        pq: List[Tuple[float, int, SearchState]] = []
        counter = 0

        initial_state = SearchState(
            node_id=origin_id,
            time_sec=departure_time_sec,
            fare_inr=0.0,
            transfers=0,
            walk_dist_m=0.0,
            current_mode="origin",
            path=[]
        )
        node_labels[(origin_id, None)] = [initial_state]
        heapq.heappush(pq, (departure_time_sec, counter, initial_state))
        self.last_search_stats["pushed"] += 1

        dest_frontier: List[SearchState] = []

        while pq:
            cost, _, current = heapq.heappop(pq)

            # Skip stale PQ entries evicted from their node/context frontier after enqueue.
            bucket_key = (current.node_id, self._route_context(current))
            if not any(s is current for s in node_labels.get(bucket_key, ())):
                self.last_search_stats["stale_skipped"] += 1
                continue

            # Pruning check against current destination frontier (safe: all costs are non-negative)
            if self._is_dominated(current, dest_frontier):
                continue

            # If reached destination, add finalized state to global destination Pareto frontier
            if current.node_id == destination_id:
                final_state = current.finalized()
                if not self._is_dominated_or_equal(final_state, dest_frontier):
                    self._add_to_frontier(final_state, dest_frontier, max_labels=32)
                continue

            self.last_search_stats["expanded"] += 1

            # Cycle prevention: compute visited nodes once per popped state rather than per outgoing edge.
            visited_nodes = {e[0].from_node for e in current.path}
            visited_nodes.add(current.node_id)

            # Expand outgoing edges
            for edge in self.graph.get_edges(current.node_id):
                # Mode filtering
                if allowed_modes and edge.mode not in allowed_modes and edge.mode != "walk":
                    continue

                if edge.to_node in visited_nodes:
                    continue

                # Transfer penalty & transfer count check
                # A transfer occurs when transitioning between two transit services (e.g., bus -> metro, or metro -> bus, or route1 -> route2)
                # Walking to/from origin/destination or between platforms is an access/egress leg, not an additional vehicle transfer.
                is_transfer = False
                transfer_penalty = 0

                prev_edge = current.path[-1][0] if current.path else None
                if prev_edge and prev_edge.edge_type == EdgeType.TRANSIT:
                    if edge.edge_type == EdgeType.TRANSIT and (
                        prev_edge.route_id is None
                        or edge.route_id is None
                        or edge.mode != prev_edge.mode
                        or edge.route_id != prev_edge.route_id
                    ):
                        is_transfer = True
                        transfer_penalty = self.transfer_penalty_sec
                    elif edge.edge_type == EdgeType.TRANSFER:
                        # Transfer walk between stations
                        is_transfer = True
                        transfer_penalty = self.transfer_penalty_sec

                new_transfers = current.transfers + (1 if is_transfer else 0)
                if new_transfers > max_transfers:
                    continue

                # Edge dynamic delay
                dyn_delay = self.graph.get_dynamic_delay(edge.from_node, edge.to_node, edge.route_id)

                # Headway wait time calculation: only incurred upon initial boarding or transfer to a different route.
                # Continuing on the same vehicle through consecutive stops incurs 0 waiting time.
                is_continuing_same_vehicle = (
                    prev_edge is not None
                    and prev_edge.edge_type == EdgeType.TRANSIT
                    and prev_edge.route_id is not None
                    and prev_edge.mode == edge.mode
                    and prev_edge.route_id == edge.route_id
                )
                current_time = current.time_sec + transfer_penalty
                wait_time = 0
                if not is_continuing_same_vehicle and edge.edge_type == EdgeType.TRANSIT and edge.headway_sec > 0:
                    wait_time = (edge.headway_sec - (current_time % edge.headway_sec)) % edge.headway_sec

                edge_duration = wait_time + edge.base_duration_sec + dyn_delay
                new_time = current_time + edge_duration
                # Continuous distance-based fare accumulation:
                # - TRANSIT(metro) keeps the active paid metro run open across lines (e.g., Majestic interchange).
                # - TRANSFER explicitly tagged internal_metro_transfer=True stays inside the paid concourse.
                # - TRANSIT(bus) with fare_tier in ('bmtc_ordinary', 'bmtc_vajra') accumulates distance across
                #   consecutive segments of the SAME bus boarding; any bus-to-bus transfer or exit closes the
                #   ticket and bills separately (no free BMTC single-ticket transfers).
                # - Exiting metro/bus via WALK, non-internal TRANSFER, or fixed-fare edges crystallizes any
                #   open distance-based run into non_metro_fare_inr.
                bus_tier = get_bmtc_fare_tier(edge)
                if edge.edge_type == EdgeType.TRANSIT and edge.mode == "metro":
                    closed_bus_fare = (
                        calculate_bmtc_fare(current.bus_dist_m, current.bus_fare_tier)
                        if current.bus_dist_m > 0.0 and current.bus_fare_tier
                        else 0.0
                    )
                    new_non_metro_fare = current.non_metro_fare_inr + closed_bus_fare
                    new_metro_dist = current.metro_dist_m + edge.distance_meters
                    new_bus_dist = 0.0
                    new_bus_tier = None
                    new_fare = new_non_metro_fare + calculate_bmrcl_fare(new_metro_dist)
                elif bus_tier is not None:
                    if (
                        is_continuing_same_vehicle
                        and current.bus_dist_m > 0.0
                        and current.bus_fare_tier == bus_tier
                    ):
                        new_non_metro_fare = current.non_metro_fare_inr
                        new_metro_dist = 0.0
                        new_bus_dist = current.bus_dist_m + edge.distance_meters
                        new_bus_tier = bus_tier
                        new_fare = new_non_metro_fare + calculate_bmtc_fare(new_bus_dist, bus_tier)
                    else:
                        closed_metro_fare = (
                            calculate_bmrcl_fare(current.metro_dist_m) if current.metro_dist_m > 0.0 else 0.0
                        )
                        closed_bus_fare = (
                            calculate_bmtc_fare(current.bus_dist_m, current.bus_fare_tier)
                            if current.bus_dist_m > 0.0 and current.bus_fare_tier
                            else 0.0
                        )
                        new_non_metro_fare = current.non_metro_fare_inr + closed_metro_fare + closed_bus_fare
                        new_metro_dist = 0.0
                        new_bus_dist = edge.distance_meters
                        new_bus_tier = bus_tier
                        new_fare = new_non_metro_fare + calculate_bmtc_fare(new_bus_dist, bus_tier)
                elif current.metro_dist_m > 0.0 and is_internal_metro_transfer(edge):
                    new_non_metro_fare = current.non_metro_fare_inr
                    new_metro_dist = current.metro_dist_m
                    new_bus_dist = 0.0
                    new_bus_tier = None
                    new_fare = current.fare_inr
                else:
                    closed_metro_fare = (
                        calculate_bmrcl_fare(current.metro_dist_m) if current.metro_dist_m > 0.0 else 0.0
                    )
                    closed_bus_fare = (
                        calculate_bmtc_fare(current.bus_dist_m, current.bus_fare_tier)
                        if current.bus_dist_m > 0.0 and current.bus_fare_tier
                        else 0.0
                    )
                    new_non_metro_fare = (
                        current.non_metro_fare_inr + closed_metro_fare + closed_bus_fare + edge.base_fare_inr
                    )
                    new_metro_dist = 0.0
                    new_bus_dist = 0.0
                    new_bus_tier = None
                    new_fare = new_non_metro_fare

                new_walk_dist = current.walk_dist_m + (edge.distance_meters if edge.mode == "walk" else 0.0)

                new_state = SearchState(
                    node_id=edge.to_node,
                    time_sec=new_time,
                    fare_inr=new_fare,
                    transfers=new_transfers,
                    walk_dist_m=new_walk_dist,
                    current_mode=edge.mode,
                    path=current.path + [(edge, wait_time + transfer_penalty)],
                    non_metro_fare_inr=new_non_metro_fare,
                    metro_dist_m=new_metro_dist,
                    bus_dist_m=new_bus_dist,
                    bus_fare_tier=new_bus_tier,
                )

                # Check Pareto dominance/equivalence within the target (node, route_context) bucket.
                # Destination-frontier pruning runs on pop to avoid expensive per-edge scans.
                target_key: LabelBucketKey = (edge.to_node, self._route_context(new_state))
                target_labels = node_labels.setdefault(target_key, [])
                if not self._is_dominated_or_equal(new_state, target_labels):
                    # Add new label, purge dominated labels, and enqueue only if retained
                    if self._add_to_frontier(new_state, target_labels, max_labels=max_labels_per_node):
                        counter += 1
                        # A* heuristic: straight-line distance / peak metro speed (16 m/s), memoized per search
                        h_time = cached_heuristic(edge.to_node)
                        priority = (new_time - departure_time_sec) + h_time
                        heapq.heappush(pq, (priority, counter, new_state))
                        self.last_search_stats["pushed"] += 1

        return dest_frontier

    def _heuristic_time(self, u_id: str, dest_id: str) -> float:
        """
        Admissible lower bound on remaining travel time using straight-line Euclidean distance
        at peak metro speed (~16 m/s = 57.6 km/h).
        """
        u = self.graph.nodes.get(u_id)
        d = self.graph.nodes.get(dest_id)
        if not u or not d:
            return 0.0
        dist = haversine_distance_meters(u.lat, u.lon, d.lat, d.lon)
        return dist / 16.0

    @staticmethod
    def _is_dominated(state: SearchState, frontier: List[SearchState]) -> bool:
        """
        Checks if candidate state is strictly dominated by any state already in frontier.
        """
        for other in frontier:
            if other.dominates(state):
                return True
        return False

    @staticmethod
    def _is_dominated_or_equal(state: SearchState, frontier: List[SearchState]) -> bool:
        """
        Checks if candidate state is dominated by or objective-equivalent to any state in frontier.
        """
        for other in frontier:
            if other.dominates(state) or other.equivalent_to(state):
                return True
        return False

    @staticmethod
    def _canonical_key(state: SearchState):
        return (
            state.time_sec,
            round(state.fare_inr, 4),
            state.transfers,
            round(state.walk_dist_m, 4),
            tuple((edge.edge_id, wait) for edge, wait in state.path),
        )

    @staticmethod
    def _add_to_frontier(new_state: SearchState, frontier: List[SearchState], max_labels: int = 16) -> bool:
        """
        Maintains a non-dominated Pareto frontier with deterministic diversity retention:
        1. Purges existing states dominated by new_state and appends new_state.
        2. When len(frontier) > max_labels, retains extreme optima across all four
           objectives (time, fare, transfers, walking distance) and fills remaining
           slots using deterministic max-min Euclidean diversity in normalized [0, 1]^4
           objective space (farthest-point sampling).

        Returns True if new_state remains in frontier after any truncation.
        """
        if max_labels <= 0:
            frontier.clear()
            return False

        frontier[:] = [s for s in frontier if not new_state.dominates(s)]
        frontier.append(new_state)

        if len(frontier) <= max_labels:
            return True

        # Deterministic baseline ordering before selection
        candidates = sorted(frontier, key=ParetoDijkstraRouter._canonical_key)

        selected: List[SearchState] = []
        selected_ids: Set[int] = set()

        def try_select(state: SearchState) -> None:
            sid = id(state)
            if sid not in selected_ids and len(selected) < max_labels:
                selected.append(state)
                selected_ids.add(sid)

        # Phase 1: Preserve extreme anchor across each individual objective
        objective_keys = (
            lambda s: (s.time_sec, s.transfers, s.walk_dist_m, s.fare_inr, ParetoDijkstraRouter._canonical_key(s)),
            lambda s: (s.fare_inr, s.time_sec, s.transfers, s.walk_dist_m, ParetoDijkstraRouter._canonical_key(s)),
            lambda s: (s.transfers, s.time_sec, s.walk_dist_m, s.fare_inr, ParetoDijkstraRouter._canonical_key(s)),
            lambda s: (s.walk_dist_m, s.time_sec, s.transfers, s.fare_inr, ParetoDijkstraRouter._canonical_key(s)),
        )
        for key_fn in objective_keys:
            try_select(min(candidates, key=key_fn))

        # Phase 2: Farthest-point sampling in normalized [0, 1]^4 objective space
        if len(selected) < max_labels:
            mins = (
                min(s.time_sec for s in candidates),
                min(s.fare_inr for s in candidates),
                min(s.transfers for s in candidates),
                min(s.walk_dist_m for s in candidates),
            )
            maxs = (
                max(s.time_sec for s in candidates),
                max(s.fare_inr for s in candidates),
                max(s.transfers for s in candidates),
                max(s.walk_dist_m for s in candidates),
            )
            ranges = tuple(maxs[i] - mins[i] for i in range(4))

            def norm(s: SearchState) -> Tuple[float, float, float, float]:
                vals = (s.time_sec, s.fare_inr, s.transfers, s.walk_dist_m)
                return tuple((vals[i] - mins[i]) / ranges[i] if ranges[i] > 1e-9 else 0.0 for i in range(4))  # type: ignore[return-value]

            norm_vecs = {id(s): norm(s) for s in candidates}
            remaining = [s for s in candidates if id(s) not in selected_ids]

            while remaining and len(selected) < max_labels:
                best_idx = 0
                best_dist = -1.0
                best_key = None
                for idx, cand in enumerate(remaining):
                    cv = norm_vecs[id(cand)]
                    min_sq_dist = min(
                        sum((cv[d] - norm_vecs[id(sel)][d]) ** 2 for d in range(4))
                        for sel in selected
                    )
                    ck = ParetoDijkstraRouter._canonical_key(cand)
                    if min_sq_dist > best_dist + 1e-12 or (
                        abs(min_sq_dist - best_dist) <= 1e-12 and (best_key is None or ck < best_key)
                    ):
                        best_dist = min_sq_dist
                        best_idx = idx
                        best_key = ck
                chosen = remaining.pop(best_idx)
                selected.append(chosen)
                selected_ids.add(id(chosen))

        selected.sort(key=ParetoDijkstraRouter._canonical_key)
        frontier[:] = selected
        return id(new_state) in selected_ids

    def rank_frontier(
        self,
        frontier: List[SearchState],
        objective: RoutingObjective
    ) -> List[SearchState]:
        """
        Ranks the Pareto frontier based on user preference objective.
        """
        if not frontier:
            return []

        def sort_key(s: SearchState):
            if objective == RoutingObjective.FASTEST:
                return (s.time_sec, s.transfers, s.walk_dist_m, s.fare_inr)
            elif objective == RoutingObjective.LOWEST_COST:
                return (s.fare_inr, s.time_sec, s.transfers, s.walk_dist_m)
            elif objective == RoutingObjective.LEAST_WALKING:
                return (s.walk_dist_m, s.time_sec, s.fare_inr, s.transfers)
            elif objective == RoutingObjective.FEWEST_TRANSFERS:
                return (s.transfers, s.time_sec, s.fare_inr, s.walk_dist_m)
            elif objective == RoutingObjective.BALANCED:
                # Composite balanced score
                time_min = s.time_sec / 60.0
                fare_factor = s.fare_inr * 0.5
                transfer_factor = s.transfers * 8.0
                walk_km_factor = (s.walk_dist_m / 1000.0) * 12.0
                score = time_min + fare_factor + transfer_factor + walk_km_factor
                return (score, s.time_sec)
            return (s.time_sec,)

        return sorted(frontier, key=sort_key)
