import json
import math
import os
import threading
from types import MappingProxyType
from typing import Dict, List, Mapping, Optional, Tuple, Any


def haversine_distance_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Computes the great-circle distance between two GPS coordinates using the Haversine formula.
    Returns distance in meters.
    """
    R = 6371000.0  # Earth's radius in meters
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return R * c


class TransitNetwork:
    """
    In-memory representation of the multimodal transit network.
    """
    def __init__(self, data_path: str):
        self.data_path = data_path
        self.stops: Dict[str, Dict[str, Any]] = {}
        self.routes: Dict[str, Dict[str, Any]] = {}
        self.transfer_edges: List[Dict[str, Any]] = []
        self.metadata: Dict[str, Any] = {}
        # Immutable snapshot map replaced atomically under _delays_lock so concurrent
        # routing requests never observe partially updated live delays.
        self._delays_lock = threading.RLock()
        self.dynamic_delays: Mapping[Tuple[str, str, str], int] = MappingProxyType({})
        self.load_data()

    def load_data(self):
        if not os.path.exists(self.data_path):
            raise FileNotFoundError(f"Transit network file not found at {self.data_path}")
        
        with open(self.data_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        self.metadata = data.get("metadata", {})
        for stop in data.get("stops", []):
            self.stops[stop["id"]] = stop

        for route in data.get("transit_routes", []):
            self.routes[route["id"]] = route

        self.transfer_edges = data.get("transfer_edges", [])

    def get_stop(self, stop_id: str) -> Optional[Dict[str, Any]]:
        return self.stops.get(stop_id)

    def find_nearest_stops(
        self,
        lat: float,
        lon: float,
        max_distance_meters: float = 2500.0,
        allowed_modes: Optional[List[str]] = None,
        limit: int = 6
    ) -> List[Tuple[Dict[str, Any], float]]:
        """
        Finds the nearest transit stops to a coordinate within max_distance_meters.
        When multiple transit modes are requested (e.g. ['bus', 'metro']), guarantees
        balanced representation of the closest stops for each mode so dense bus networks
        do not crowd out nearby rail/metro stations.
        Returns a list of tuples: (stop_dict, distance_in_meters), sorted ascending by distance.
        """
        results = []
        for stop in self.stops.values():
            if allowed_modes and stop.get("mode") not in allowed_modes:
                continue
            dist = haversine_distance_meters(lat, lon, stop["lat"], stop["lon"])
            results.append((stop, dist))

        results.sort(key=lambda x: x[1])
        filtered = [item for item in results if item[1] <= max_distance_meters]

        if not filtered:
            return []

        # If multiple modes are requested, ensure balanced representation
        if allowed_modes and len(allowed_modes) > 1:
            selected = []
            selected_ids = set()
            quota_per_mode = max(2, limit // len(allowed_modes))

            # Select closest stops per mode within threshold
            for mode in allowed_modes:
                mode_stops = [
                    item for item in filtered if item[0].get("mode") == mode
                ]
                for item in mode_stops[:quota_per_mode]:
                    if item[0]["id"] not in selected_ids:
                        selected.append(item)
                        selected_ids.add(item[0]["id"])

            # Fill remaining slots up to limit with the closest remaining stops
            for item in filtered:
                if item[0]["id"] not in selected_ids and len(selected) < limit:
                    selected.append(item)
                    selected_ids.add(item[0]["id"])

            selected.sort(key=lambda x: x[1])
            return selected

        return filtered[:limit]

    def get_dynamic_delays_snapshot(self) -> Mapping[Tuple[str, str, str], int]:
        with self._delays_lock:
            return self.dynamic_delays

    def replace_dynamic_delays(self, delays: Mapping[Tuple[str, str, str], int]) -> None:
        normalized = {k: max(0, int(v)) for k, v in delays.items() if int(v) > 0}
        snapshot = MappingProxyType(normalized)
        with self._delays_lock:
            self.dynamic_delays = snapshot

    def set_dynamic_delay(self, from_stop_id: str, to_stop_id: str, route_id: str, delay_sec: int):
        with self._delays_lock:
            updated = dict(self.dynamic_delays)
            updated[(from_stop_id, to_stop_id, route_id)] = max(0, int(delay_sec))
            self.dynamic_delays = MappingProxyType(updated)

    def get_dynamic_delay(self, from_stop_id: str, to_stop_id: str, route_id: str) -> int:
        return self.get_dynamic_delays_snapshot().get((from_stop_id, to_stop_id, route_id), 0)

    def clear_dynamic_delays(self):
        empty: Mapping[Tuple[str, str, str], int] = MappingProxyType({})
        with self._delays_lock:
            self.dynamic_delays = empty
