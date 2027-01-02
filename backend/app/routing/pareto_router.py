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


class _LazyCanonicalKey:
    """
    Exact ordering equivalent to ParetoDijkstraRouter._canonical_key(state),
    but only materializes the O(|path|) edge-id/wait tuple when two states tie
    on all four rounded objectives (time, fare, transfers, walk_dist_m).
    """
    __slots__ = ("_obj", "_state", "_path_key")

    def __init__(self, state: SearchState):
        self._obj = (
            state.time_sec,
            round(state.fare_inr, 4),
            state.transfers,
            round(state.walk_dist_m, 4),
        )
        self._state = state
        self._path_key: Optional[Tuple[Tuple[str, int], ...]] = None

    def _get_path_key(self) -> Tuple[Tuple[str, int], ...]:
        pk = self._path_key
        if pk is None:
            pk = tuple((edge.edge_id, wait) for edge, wait in self._state.reconstruct_path())
            self._path_key = pk
        return pk

    def __lt__(self, other: "_LazyCanonicalKey") -> bool:
        a, b = self._obj, other._obj
        if a != b:
            return a < b
        return self._get_path_key() < other._get_path_key()

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, _LazyCanonicalKey):
            return NotImplemented
        if self._obj != other._obj:
            return False
        return self._get_path_key() == other._get_path_key()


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
            "truncations": 0,
            "max_frontier_size": 0,
        }

    @staticmethod
    def _route_context(state: SearchState) -> RouteContext:
        """
        Returns the active transit route context determining whether the next edge
        incurs a transfer penalty/count or headway wait:
        - (mode, route_id) when arriving on a TRANSIT edge with an explicit route_id
        - None when arriving at origin, via WALK/TRANSFER, or on an untagged transit edge
        """
        last_edge = state.last_edge()
        if last_edge is not None and last_edge.edge_type == EdgeType.TRANSIT and last_edge.route_id is not None:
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
            "truncations": 0,
            "max_frontier_size": 0,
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
                    pre_size = len(dest_frontier) + 1
                    if pre_size > self.last_search_stats["max_frontier_size"]:
                        self.last_search_stats["max_frontier_size"] = pre_size
                    if pre_size > 32:
                        self.last_search_stats["truncations"] += 1
                    self._add_to_frontier(final_state, dest_frontier, max_labels=32)
                continue

            self.last_search_stats["expanded"] += 1

            # Cycle prevention: walk persistent parent pointers once per popped state.
            visited_nodes = {current.node_id}
            curr_p: Optional[SearchState] = current
            while curr_p is not None and curr_p._last_step is not None:
                visited_nodes.add(curr_p._last_step[0].from_node)
                curr_p = curr_p._prev_state
            if curr_p is not None and curr_p.path:
                visited_nodes.update(e[0].from_node for e in curr_p.path)

            prev_edge = current.last_edge()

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
                    path=[],
                    non_metro_fare_inr=new_non_metro_fare,
                    metro_dist_m=new_metro_dist,
                    bus_dist_m=new_bus_dist,
                    bus_fare_tier=new_bus_tier,
                    _prev_state=current,
                    _last_step=(edge, wait_time + transfer_penalty),
                )

                # Check Pareto dominance/equivalence within the target (node, route_context) bucket.
                # Destination-frontier pruning runs on pop to avoid expensive per-edge scans.
                target_ctx: RouteContext = (
                    (edge.mode, edge.route_id)
                    if edge.edge_type == EdgeType.TRANSIT and edge.route_id is not None
                    else None
                )
                target_key: LabelBucketKey = (edge.to_node, target_ctx)
                target_labels = node_labels.setdefault(target_key, [])
                if not self._is_dominated_or_equal(new_state, target_labels):
                    # Add new label, purge dominated labels, and enqueue only if retained
                    pre_size = len(target_labels) + 1
                    if pre_size > self.last_search_stats["max_frontier_size"]:
                        self.last_search_stats["max_frontier_size"] = pre_size
                    if pre_size > max_labels_per_node:
                        self.last_search_stats["truncations"] += 1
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
            if other.dominates_or_equal(state):
                return True
        return False

    @staticmethod
    def _canonical_key(state: SearchState):
        return (
            state.time_sec,
            round(state.fare_inr, 4),
            state.transfers,
            round(state.walk_dist_m, 4),
            tuple((edge.edge_id, wait) for edge, wait in state.reconstruct_path()),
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

        # Deterministic baseline ordering: construct lazy canonical keys once;
        # path tuples are materialized only if two states tie on all 4 objectives.
        keyed = [(_LazyCanonicalKey(s), s) for s in frontier]
        keyed.sort(key=lambda item: item[0])
        n = len(keyed)
        ck_list = [item[0] for item in keyed]
        candidates = [item[1] for item in keyed]

        # Extract scalar objective arrays once to avoid generator/tuple churn.
        t_vals = [s.time_sec for s in candidates]
        f_vals = [s.fare_inr for s in candidates]
        tr_vals = [s.transfers for s in candidates]
        w_vals = [s.walk_dist_m for s in candidates]

        # Phase 1: Preserve extreme anchor across each individual objective in a single pass.
        # Ties fall back to lazy canonical keys (exact equivalence with min + tuple key).
        best_t_i = best_f_i = best_tr_i = best_w_i = 0
        best_t_k = (t_vals[0], tr_vals[0], w_vals[0], f_vals[0])
        best_f_k = (f_vals[0], t_vals[0], tr_vals[0], w_vals[0])
        best_tr_k = (tr_vals[0], t_vals[0], w_vals[0], f_vals[0])
        best_w_k = (w_vals[0], t_vals[0], tr_vals[0], f_vals[0])
        for i in range(1, n):
            ti, fi, tri, wi = t_vals[i], f_vals[i], tr_vals[i], w_vals[i]
            cki = ck_list[i]
            kt = (ti, tri, wi, fi)
            if kt < best_t_k or (kt == best_t_k and cki < ck_list[best_t_i]):
                best_t_k = kt
                best_t_i = i
            kf = (fi, ti, tri, wi)
            if kf < best_f_k or (kf == best_f_k and cki < ck_list[best_f_i]):
                best_f_k = kf
                best_f_i = i
            ktr = (tri, ti, wi, fi)
            if ktr < best_tr_k or (ktr == best_tr_k and cki < ck_list[best_tr_i]):
                best_tr_k = ktr
                best_tr_i = i
            kw = (wi, ti, tri, fi)
            if kw < best_w_k or (kw == best_w_k and cki < ck_list[best_w_i]):
                best_w_k = kw
                best_w_i = i

        selected_indices: List[int] = []
        selected_mask = [False] * n
        for anchor_i in (best_t_i, best_f_i, best_tr_i, best_w_i):
            if not selected_mask[anchor_i] and len(selected_indices) < max_labels:
                selected_mask[anchor_i] = True
                selected_indices.append(anchor_i)

        # Phase 2: Incremental O(K^2) farthest-point sampling in normalized [0, 1]^4 space.
        if len(selected_indices) < max_labels:
            min_t, max_t = min(t_vals), max(t_vals)
            min_f, max_f = min(f_vals), max(f_vals)
            min_tr, max_tr = min(tr_vals), max(tr_vals)
            min_w, max_w = min(w_vals), max(w_vals)
            range_t = max_t - min_t
            range_f = max_f - min_f
            range_tr = max_tr - min_tr
            range_w = max_w - min_w

            nt = [(v - min_t) / range_t for v in t_vals] if range_t > 1e-9 else [0.0] * n
            nf = [(v - min_f) / range_f for v in f_vals] if range_f > 1e-9 else [0.0] * n
            ntr = [(v - min_tr) / range_tr for v in tr_vals] if range_tr > 1e-9 else [0.0] * n
            nw = [(v - min_w) / range_w for v in w_vals] if range_w > 1e-9 else [0.0] * n

            remaining = [i for i in range(n) if not selected_mask[i]]

            # Seed min squared distance for each remaining candidate from Phase 1 anchors.
            min_sq_dists = [math.inf] * n
            for sel_i in selected_indices:
                st, sf, str_, sw = nt[sel_i], nf[sel_i], ntr[sel_i], nw[sel_i]
                for ci in remaining:
                    dt = nt[ci] - st
                    df = nf[ci] - sf
                    dtr = ntr[ci] - str_
                    dw = nw[ci] - sw
                    d = dt * dt + df * df + dtr * dtr + dw * dw
                    if d < min_sq_dists[ci]:
                        min_sq_dists[ci] = d

            while remaining and len(selected_indices) < max_labels:
                best_pos = 0
                best_dist = -1.0
                best_key = None
                for pos, ci in enumerate(remaining):
                    d = min_sq_dists[ci]
                    ck = ck_list[ci]
                    if d > best_dist + 1e-12 or (
                        abs(d - best_dist) <= 1e-12 and (best_key is None or ck < best_key)
                    ):
                        best_dist = d
                        best_pos = pos
                        best_key = ck

                chosen_i = remaining.pop(best_pos)
                selected_mask[chosen_i] = True
                selected_indices.append(chosen_i)

                # Incremental update against only the newly selected state.
                if remaining and len(selected_indices) < max_labels:
                    st, sf, str_, sw = nt[chosen_i], nf[chosen_i], ntr[chosen_i], nw[chosen_i]
                    for ci in remaining:
                        dt = nt[ci] - st
                        df = nf[ci] - sf
                        dtr = ntr[ci] - str_
                        dw = nw[ci] - sw
                        d = dt * dt + df * df + dtr * dtr + dw * dw
                        if d < min_sq_dists[ci]:
                            min_sq_dists[ci] = d

        # Indices refer to `candidates` already stably sorted by canonical key.
        selected_indices.sort()
        frontier[:] = [candidates[i] for i in selected_indices]
        return any(candidates[i] is new_state for i in selected_indices)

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
