from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Dict, List, Mapping, Optional, Set, Tuple, Any
import math

from app.routing.graph import haversine_distance_meters


class EdgeType(str, Enum):
    WALK = "walk"
    TRANSIT = "transit"
    TRANSFER = "transfer"
    ROAD = "road"


def _freeze_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({k: _freeze_value(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_value(v) for v in value)
    if isinstance(value, tuple):
        return tuple(_freeze_value(v) for v in value)
    if isinstance(value, set):
        return frozenset(_freeze_value(v) for v in value)
    return value


@dataclass(frozen=True)
class GraphEdge:
    edge_id: str
    from_node: str
    to_node: str
    edge_type: EdgeType
    mode: str                    # 'walk', 'metro', 'bus', 'drive'
    distance_meters: float
    base_duration_sec: int
    base_fare_inr: float = 0.0
    route_id: Optional[str] = None
    route_name: Optional[str] = None
    agency: Optional[str] = None
    headway_sec: int = 0
    intermediate_stops: Tuple[str, ...] = ()
    polyline: Tuple[Tuple[float, float], ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "intermediate_stops", tuple(self.intermediate_stops))
        object.__setattr__(
            self,
            "polyline",
            tuple(tuple(pt) for pt in self.polyline),
        )
        object.__setattr__(self, "metadata", _freeze_value(self.metadata))

    def effective_duration(self, current_time_sec: int, dynamic_delay_sec: int = 0) -> int:
        """
        Calculates time-dependent duration including headway waiting and dynamic delays.
        For scheduled transit, expected wait is calculated from departure time modulo headway.
        """
        wait_time = 0
        if self.edge_type == EdgeType.TRANSIT and self.headway_sec > 0:
            # Expected waiting time based on current arrival time and headway cycle
            wait_time = (self.headway_sec - (current_time_sec % self.headway_sec)) % self.headway_sec
        return wait_time + self.base_duration_sec + max(0, dynamic_delay_sec)


@dataclass(frozen=True)
class GraphNode:
    node_id: str
    name: str
    lat: float
    lon: float
    mode: str                    # 'metro', 'bus', 'location', 'transfer'
    line_name: Optional[str] = None
    is_transfer_hub: bool = False


@dataclass
class SearchState:
    """
    Multi-objective label state at a node during graph search.
    Vector: (total_time_sec, total_fare_inr, transfer_count, walk_distance_m)

    For distance-based continuous fares:
    - non_metro_fare_inr holds all settled fares outside any currently active
      paid metro run or active BMTC bus boarding (including crystallized fares
      of completed earlier metro and bus runs).
    - metro_dist_m holds the cumulative distance of the active continuous metro
      run (kept open across paid-area metro interchanges).
    - bus_dist_m and bus_fare_tier hold the cumulative distance and service tier
      of the active single-route BMTC boarding (closed on exit or bus transfer,
      since BMTC single tickets do not allow free bus-to-bus transfers).
    """
    node_id: str
    time_sec: int
    fare_inr: float
    transfers: int
    walk_dist_m: float
    current_mode: str
    path: List[Tuple[GraphEdge, int]] = field(default_factory=list) # (edge, wait_time)
    non_metro_fare_inr: float = 0.0
    metro_dist_m: float = 0.0
    bus_dist_m: float = 0.0
    bus_fare_tier: Optional[str] = None
    _prev_state: Optional["SearchState"] = field(default=None, repr=False, compare=False)
    _last_step: Optional[Tuple[GraphEdge, int]] = field(default=None, repr=False, compare=False)

    def last_edge(self) -> Optional[GraphEdge]:
        """O(1) access to the most recent edge without reconstructing the full path."""
        if self._last_step is not None:
            return self._last_step[0]
        if self.path:
            return self.path[-1][0]
        return None

    def reconstruct_path(self) -> List[Tuple[GraphEdge, int]]:
        """
        Returns the full ordered (edge, wait_and_transfer_sec) sequence.
        Materializes persistent parent-pointer chains on demand without mutating
        shared state; returns self.path directly when already populated.
        """
        if self._last_step is None:
            return self.path
        steps: List[Tuple[GraphEdge, int]] = []
        curr: Optional[SearchState] = self
        while curr is not None and curr._last_step is not None:
            steps.append(curr._last_step)
            curr = curr._prev_state
        steps.reverse()
        if curr is not None and curr.path:
            return list(curr.path) + steps
        return steps

    def finalized(self) -> "SearchState":
        """
        Returns a copy with any active metro or BMTC bus run closed (for global
        destination comparison where only the final actual journey fare matters)
        and with `path` materialized as a full list.
        """
        if self.metro_dist_m == 0.0 and self.bus_dist_m == 0.0 and self._last_step is None:
            return self
        return SearchState(
            node_id=self.node_id,
            time_sec=self.time_sec,
            fare_inr=self.fare_inr,
            transfers=self.transfers,
            walk_dist_m=self.walk_dist_m,
            current_mode=self.current_mode,
            path=self.reconstruct_path(),
            non_metro_fare_inr=self.fare_inr,
            metro_dist_m=0.0,
            bus_dist_m=0.0,
            bus_fare_tier=None,
        )

    def dominates(self, other: "SearchState", tolerance: float = 1e-4) -> bool:
        """
        Pareto dominance: Self dominates other iff self is <= other in all criteria
        and strictly < in at least one criterion.

        When either state has an active distance-based run (metro_dist_m > 0 or
        bus_dist_m > 0), non_metro_fare_inr and the active run distance are
        compared directly because two states in the same current fare slab can
        cross into the next slab at different future distances. States with
        different active bus_fare_tier values never dominate each other.
        """
        has_active_metro = self.metro_dist_m > 0.0 or other.metro_dist_m > 0.0
        has_active_bus = self.bus_dist_m > 0.0 or other.bus_dist_m > 0.0
        if has_active_bus:
            if self.bus_fare_tier != other.bus_fare_tier:
                return False
            not_worse = (
                self.time_sec <= other.time_sec and
                self.non_metro_fare_inr <= other.non_metro_fare_inr + tolerance and
                self.bus_dist_m <= other.bus_dist_m + tolerance and
                self.metro_dist_m <= other.metro_dist_m + tolerance and
                self.transfers <= other.transfers and
                self.walk_dist_m <= other.walk_dist_m + tolerance
            )
            strictly_better = (
                self.time_sec < other.time_sec or
                self.non_metro_fare_inr < other.non_metro_fare_inr - tolerance or
                self.bus_dist_m < other.bus_dist_m - tolerance or
                self.metro_dist_m < other.metro_dist_m - tolerance or
                self.transfers < other.transfers or
                self.walk_dist_m < other.walk_dist_m - tolerance
            )
            return not_worse and strictly_better

        if has_active_metro:
            not_worse = (
                self.time_sec <= other.time_sec and
                self.non_metro_fare_inr <= other.non_metro_fare_inr + tolerance and
                self.metro_dist_m <= other.metro_dist_m + tolerance and
                self.transfers <= other.transfers and
                self.walk_dist_m <= other.walk_dist_m + tolerance
            )
            strictly_better = (
                self.time_sec < other.time_sec or
                self.non_metro_fare_inr < other.non_metro_fare_inr - tolerance or
                self.metro_dist_m < other.metro_dist_m - tolerance or
                self.transfers < other.transfers or
                self.walk_dist_m < other.walk_dist_m - tolerance
            )
            return not_worse and strictly_better

        not_worse = (
            self.time_sec <= other.time_sec and
            self.fare_inr <= other.fare_inr + tolerance and
            self.transfers <= other.transfers and
            self.walk_dist_m <= other.walk_dist_m + tolerance
        )
        strictly_better = (
            self.time_sec < other.time_sec or
            self.fare_inr < other.fare_inr - tolerance or
            self.transfers < other.transfers or
            self.walk_dist_m < other.walk_dist_m - tolerance
        )
        return not_worse and strictly_better

    def equivalent_to(self, other: "SearchState", tolerance: float = 1e-4) -> bool:
        """
        True iff all objective values (including active metro/bus distance and
        bus fare tier when in a continuous distance-based journey) are equal
        within tolerance.
        """
        has_active_metro = self.metro_dist_m > 0.0 or other.metro_dist_m > 0.0
        has_active_bus = self.bus_dist_m > 0.0 or other.bus_dist_m > 0.0
        if has_active_bus:
            return (
                self.bus_fare_tier == other.bus_fare_tier and
                self.time_sec == other.time_sec and
                abs(self.non_metro_fare_inr - other.non_metro_fare_inr) <= tolerance and
                abs(self.bus_dist_m - other.bus_dist_m) <= tolerance and
                abs(self.metro_dist_m - other.metro_dist_m) <= tolerance and
                self.transfers == other.transfers and
                abs(self.walk_dist_m - other.walk_dist_m) <= tolerance
            )
        if has_active_metro:
            return (
                self.time_sec == other.time_sec and
                abs(self.non_metro_fare_inr - other.non_metro_fare_inr) <= tolerance and
                abs(self.metro_dist_m - other.metro_dist_m) <= tolerance and
                self.transfers == other.transfers and
                abs(self.walk_dist_m - other.walk_dist_m) <= tolerance
            )
        return (
            self.time_sec == other.time_sec and
            abs(self.fare_inr - other.fare_inr) <= tolerance and
            self.transfers == other.transfers and
            abs(self.walk_dist_m - other.walk_dist_m) <= tolerance
        )

    def dominates_or_equal(self, other: "SearchState", tolerance: float = 1e-4) -> bool:
        """
        Bit-exact single-pass equivalent of `self.dominates(other, tol) or self.equivalent_to(other, tol)`.

        Fast-exits on integer time/transfer comparisons and handles the IEEE-754
        1-ULP boundary where `a < b - tol` is False yet `abs(a - b) > tol`.
        """
        st, ot = self.time_sec, other.time_sec
        if st > ot:
            return False
        str_, otr = self.transfers, other.transfers
        if str_ > otr:
            return False
        sw, ow = self.walk_dist_m, other.walk_dist_m
        if sw > ow + tolerance:
            return False

        strict = (st < ot) or (str_ < otr) or (sw < ow - tolerance)
        self_bus = self.bus_dist_m
        other_bus = other.bus_dist_m
        if self_bus > 0.0 or other_bus > 0.0:
            if self.bus_fare_tier != other.bus_fare_tier:
                return False
            snm, onm = self.non_metro_fare_inr, other.non_metro_fare_inr
            if snm > onm + tolerance or self_bus > other_bus + tolerance:
                return False
            smd, omd = self.metro_dist_m, other.metro_dist_m
            if smd > omd + tolerance:
                return False
            if strict or snm < onm - tolerance or self_bus < other_bus - tolerance or smd < omd - tolerance:
                return True
            return abs(sw - ow) <= tolerance and abs(snm - onm) <= tolerance and abs(self_bus - other_bus) <= tolerance and abs(smd - omd) <= tolerance

        self_metro = self.metro_dist_m
        other_metro = other.metro_dist_m
        if self_metro > 0.0 or other_metro > 0.0:
            snm, onm = self.non_metro_fare_inr, other.non_metro_fare_inr
            if snm > onm + tolerance or self_metro > other_metro + tolerance:
                return False
            if strict or snm < onm - tolerance or self_metro < other_metro - tolerance:
                return True
            return abs(sw - ow) <= tolerance and abs(snm - onm) <= tolerance and abs(self_metro - other_metro) <= tolerance

        sf, of = self.fare_inr, other.fare_inr
        if sf > of + tolerance:
            return False
        if strict or sf < of - tolerance:
            return True
        return abs(sw - ow) <= tolerance and abs(sf - of) <= tolerance


class _CombinedNodesView:
    """
    Lightweight read-only view merging immutable base graph nodes with
    per-query virtual nodes without copying the base node dictionary.
    """
    __slots__ = ("_base", "_extra")

    def __init__(self, base: Mapping[str, GraphNode], extra: Mapping[str, GraphNode]):
        self._base = base
        self._extra = extra

    def __contains__(self, node_id: object) -> bool:
        return node_id in self._extra or node_id in self._base

    def __getitem__(self, node_id: str) -> GraphNode:
        if node_id in self._extra:
            return self._extra[node_id]
        return self._base[node_id]

    def get(self, node_id: str, default: Optional[GraphNode] = None) -> Optional[GraphNode]:
        if node_id in self._extra:
            return self._extra[node_id]
        return self._base.get(node_id, default)

    def __iter__(self):
        yield from self._base
        for k in self._extra:
            if k not in self._base:
                yield k

    def __len__(self) -> int:
        return len(self._base) + sum(1 for k in self._extra if k not in self._base)


class MultimodalGraph:
    """
    Directed multimodal graph representing transit lines, road links, transfer corridors,
    and pedestrian access paths. Can be frozen for safe concurrent read-only reuse.
    """
    def __init__(self):
        self._frozen = False
        self.nodes: Dict[str, GraphNode] = {}
        self.adjacency: Dict[str, List[GraphEdge]] = {}
        self.dynamic_delays: Dict[Tuple[str, str, Optional[str]], int] = {} # (u, v, route_id) -> delay_sec

    @property
    def is_frozen(self) -> bool:
        return self._frozen

    def freeze(self) -> "MultimodalGraph":
        """
        Makes this graph immutable in place using MappingProxyType and tuples
        so shared instances cannot be mutated across concurrent requests.
        """
        if self._frozen:
            return self
        self.nodes = MappingProxyType(dict(self.nodes))  # type: ignore[assignment]
        self.adjacency = MappingProxyType(
            {node_id: tuple(edges) for node_id, edges in self.adjacency.items()}
        )  # type: ignore[assignment]
        self.dynamic_delays = MappingProxyType(dict(self.dynamic_delays))  # type: ignore[assignment]
        self._frozen = True
        return self

    def add_node(self, node: GraphNode):
        if self._frozen:
            raise RuntimeError("Cannot mutate a frozen MultimodalGraph.")
        self.nodes[node.node_id] = node
        if node.node_id not in self.adjacency:
            self.adjacency[node.node_id] = []

    def add_edge(self, edge: GraphEdge):
        if self._frozen:
            raise RuntimeError("Cannot mutate a frozen MultimodalGraph.")
        if edge.from_node not in self.nodes or edge.to_node not in self.nodes:
            raise ValueError(f"Edge nodes {edge.from_node} -> {edge.to_node} must exist in graph before adding edge.")
        self.adjacency[edge.from_node].append(edge)

    def get_edges(self, node_id: str) -> Any:
        return self.adjacency.get(node_id, ())

    def set_dynamic_delay(self, from_node: str, to_node: str, route_id: Optional[str], delay_sec: int):
        if self._frozen:
            raise RuntimeError("Cannot mutate a frozen MultimodalGraph.")
        self.dynamic_delays[(from_node, to_node, route_id)] = max(0, delay_sec)

    def get_dynamic_delay(self, from_node: str, to_node: str, route_id: Optional[str]) -> int:
        return self.dynamic_delays.get((from_node, to_node, route_id), 0)

    def clear_dynamic_delays(self):
        if self._frozen:
            raise RuntimeError("Cannot mutate a frozen MultimodalGraph.")
        self.dynamic_delays.clear()


class QueryGraphOverlay:
    """
    Isolated per-request graph overlay backed by a frozen MultimodalGraph.
    Holds virtual origin/destination nodes, access/egress edges, and a frozen
    snapshot of dynamic delays without mutating or copying the base graph.
    """
    def __init__(
        self,
        base_graph: MultimodalGraph,
        dynamic_delays: Optional[Mapping[Tuple[str, str, Optional[str]], int]] = None,
    ):
        self.base_graph = base_graph
        self.extra_nodes: Dict[str, GraphNode] = {}
        self.extra_edges: Dict[str, List[GraphEdge]] = {}
        if isinstance(dynamic_delays, MappingProxyType):
            self.dynamic_delays: Mapping[Tuple[str, str, Optional[str]], int] = dynamic_delays
        else:
            self.dynamic_delays = MappingProxyType(
                dict(dynamic_delays) if dynamic_delays is not None else {}
            )
        self.nodes = _CombinedNodesView(base_graph.nodes, self.extra_nodes)

    def add_node(self, node: GraphNode):
        if node.node_id in self.base_graph.nodes:
            raise ValueError(f"Overlay node {node.node_id} collides with base graph node.")
        self.extra_nodes[node.node_id] = node
        if node.node_id not in self.extra_edges:
            self.extra_edges[node.node_id] = []

    def add_edge(self, edge: GraphEdge):
        if edge.from_node not in self.nodes or edge.to_node not in self.nodes:
            raise ValueError(f"Edge nodes {edge.from_node} -> {edge.to_node} must exist before adding edge.")
        self.extra_edges.setdefault(edge.from_node, []).append(edge)

    def get_edges(self, node_id: str) -> Any:
        base_edges = self.base_graph.get_edges(node_id)
        overlay_edges = self.extra_edges.get(node_id)
        if not overlay_edges:
            return base_edges
        if not base_edges:
            return overlay_edges
        return (*base_edges, *overlay_edges)

    def get_dynamic_delay(self, from_node: str, to_node: str, route_id: Optional[str]) -> int:
        return self.dynamic_delays.get((from_node, to_node, route_id), 0)
