import hashlib
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from app.core.config import settings

# Disk cache directory for OSRM Table & Route geometries
CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "osrm_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

_MATRIX_MEM_CACHE: Dict[str, Dict[str, Any]] = {}
_ROUTE_MEM_CACHE: Dict[str, List[List[float]]] = {}

# Average urban road circuity factor (road distance / straight-line Haversine)
ROAD_CIRCUITY_FACTOR = 1.28


def haversine_distance(coord1: Tuple[float, float], coord2: Tuple[float, float]) -> float:
    """
    Calculate the great-circle distance between two (latitude, longitude) coordinates.
    Returns distance in kilometers.
    """
    lat1, lon1 = coord1
    lat2, lon2 = coord2

    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)

    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2.0) ** 2
    )
    a = min(1.0, max(0.0, a))
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c


def get_traffic_multiplier(minute_of_day: Optional[int]) -> float:
    """
    Time-dependent urban traffic congestion multiplier for Vietnam cities:
      - Morning peak (07:30–09:00 / 450–540):  x1.35
      - Lunch peak   (11:30–13:00 / 690–780):  x1.20
      - Evening peak (17:00–19:00 / 1020–1140): x1.45
      - Off-peak:                               x1.00
    """
    if minute_of_day is None:
        return 1.0
    m = int(minute_of_day) % 1440
    if 450 <= m <= 540:
        return 1.35
    if 690 <= m <= 780:
        return 1.20
    if 1020 <= m <= 1140:
        return 1.45
    return 1.0


def estimate_travel_time_minutes(
    distance_km: float,
    avg_speed_kmh: float = 25.0,
    minute_of_day: Optional[int] = None,
) -> int:
    """
    Estimate city travel time (including road circuity, parking buffers & traffic multiplier).
    Minimum 5 minutes buffer for non-zero distances.
    """
    if distance_km <= 0.01:
        return 0
    road_km = distance_km * ROAD_CIRCUITY_FACTOR
    base_minutes = (road_km / max(avg_speed_kmh, 5.0)) * 60.0
    mult = get_traffic_multiplier(minute_of_day)
    minutes = int(math.ceil(base_minutes * mult)) + 3  # +3 mins parking/walking buffer
    return max(5, minutes)


def _coords_cache_key(prefix: str, coords: List[Tuple[float, float]]) -> str:
    canonical = ";".join(f"{round(float(lat), 5):.5f},{round(float(lon), 5):.5f}" for lat, lon in coords)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
    return f"{prefix}_{len(coords)}_{digest}"


def _build_haversine_matrix(coords: List[Tuple[float, float]]) -> Dict[str, Any]:
    n = len(coords)
    distances = [[0.0] * n for _ in range(n)]
    durations = [[0.0] * n for _ in range(n)]

    for i in range(n):
        for j in range(n):
            if i != j:
                straight_km = haversine_distance(coords[i], coords[j])
                road_km = straight_km * ROAD_CIRCUITY_FACTOR
                distances[i][j] = round(road_km * 1000.0, 1)  # meters
                durations[i][j] = float(estimate_travel_time_minutes(straight_km) * 60.0)  # seconds

    return {"distances": distances, "durations": durations, "source": "haversine"}


def _apply_traffic_multiplier(base: Dict[str, Any], departure_minute: Optional[int]) -> Dict[str, Any]:
    mult = get_traffic_multiplier(departure_minute)
    distances_copy = [list(row) for row in base["distances"]]
    if mult == 1.0:
        return {
            "distances": distances_copy,
            "durations": [list(row) for row in base["durations"]],
            "source": base.get("source", "haversine"),
            "traffic_multiplier": 1.0,
        }
    scaled_durations = [
        [round(float(val) * mult, 1) for val in row]
        for row in base["durations"]
    ]
    return {
        "distances": distances_copy,
        "durations": scaled_durations,
        "source": base.get("source", "haversine"),
        "traffic_multiplier": mult,
    }


def get_distance_and_duration_matrix(
    coords: List[Tuple[float, float]],
    departure_minute: Optional[int] = None,
    use_osrm: bool = True,
) -> Dict[str, Any]:
    """
    Computes NxN distance (meters) and duration (seconds) matrices for [(lat, lon), ...].
    Uses in-memory + disk cache -> OSRM Table API -> Haversine road-speed fallback.
    Optionally applies time-of-day traffic multiplier via `departure_minute`.
    """
    n = len(coords)
    if n == 0:
        return {"distances": [], "durations": [], "source": "empty", "traffic_multiplier": 1.0}
    if n == 1:
        return {"distances": [[0.0]], "durations": [[0.0]], "source": "trivial", "traffic_multiplier": 1.0}

    if not use_osrm:
        return _apply_traffic_multiplier(_build_haversine_matrix(coords), departure_minute)

    cache_key = _coords_cache_key("matrix", coords)

    # 1. In-memory cache hit (OSRM results only; never poisoned by fallback/offline calls)
    if cache_key in _MATRIX_MEM_CACHE:
        return _apply_traffic_multiplier(_MATRIX_MEM_CACHE[cache_key], departure_minute)

    # 2. Disk cache hit
    cache_file = CACHE_DIR / f"{cache_key}.json"
    if cache_file.exists():
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if (
                isinstance(cached, dict)
                and cached.get("source") == "osrm"
                and len(cached.get("distances", [])) == n
                and len(cached.get("durations", [])) == n
            ):
                _MATRIX_MEM_CACHE[cache_key] = cached
                return _apply_traffic_multiplier(cached, departure_minute)
        except Exception:
            pass

    # 3. Query OSRM Table API
    base_result: Optional[Dict[str, Any]] = None
    if n <= 100:
        base_url = (settings.OSRM_BASE_URL or "http://router.project-osrm.org").rstrip("/")
        coordinates_str = ";".join(f"{float(lon):.6f},{float(lat):.6f}" for lat, lon in coords)
        osrm_url = f"{base_url}/table/v1/driving/{coordinates_str}?annotations=distance,duration"
        try:
            with httpx.Client(timeout=4.5) as client:
                response = client.get(osrm_url)
                if response.status_code == 200:
                    data = response.json()
                    if data.get("code") == "Ok" and data.get("distances") and data.get("durations"):
                        raw_dist = data["distances"]
                        raw_dur = data["durations"]
                        # Sanitize any None entries returned by OSRM for unroutable islands
                        clean_dist = [[0.0] * n for _ in range(n)]
                        clean_dur = [[0.0] * n for _ in range(n)]
                        for i in range(n):
                            for j in range(n):
                                if i == j:
                                    continue
                                d_val = raw_dist[i][j]
                                t_val = raw_dur[i][j]
                                if d_val is None or t_val is None:
                                    straight_km = haversine_distance(coords[i], coords[j])
                                    clean_dist[i][j] = round(straight_km * ROAD_CIRCUITY_FACTOR * 1000.0, 1)
                                    clean_dur[i][j] = float(estimate_travel_time_minutes(straight_km) * 60.0)
                                else:
                                    clean_dist[i][j] = round(float(d_val), 1)
                                    clean_dur[i][j] = round(float(t_val), 1)
                        base_result = {
                            "distances": clean_dist,
                            "durations": clean_dur,
                            "source": "osrm",
                        }
        except Exception as e:
            print(f"[Routing] OSRM table request failed ({e}), falling back to Haversine matrix.")

    # 4. Haversine fallback (do not poison memory or disk cache on transient OSRM outage)
    if base_result is None:
        return _apply_traffic_multiplier(_build_haversine_matrix(coords), departure_minute)

    # Persist successful OSRM matrix to both memory and disk cache
    _MATRIX_MEM_CACHE[cache_key] = base_result
    try:
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(base_result, f)
    except Exception:
        pass

    return _apply_traffic_multiplier(base_result, departure_minute)


def get_route_geometry(coords: List[Tuple[float, float]]) -> List[List[float]]:
    """
    Fetch road-following polyline coordinates between a sequence of waypoints via OSRM
    with in-memory + disk cache and direct-waypoint fallback.
    Returns list of [latitude, longitude] points for Leaflet polyline.
    """
    if len(coords) < 2:
        return [[float(lat), float(lon)] for lat, lon in coords]

    cache_key = _coords_cache_key("route", coords)
    if cache_key in _ROUTE_MEM_CACHE:
        return _ROUTE_MEM_CACHE[cache_key]

    cache_file = CACHE_DIR / f"{cache_key}.json"
    if cache_file.exists():
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                cached_geom = json.load(f)
            if isinstance(cached_geom, list) and len(cached_geom) >= 2:
                _ROUTE_MEM_CACHE[cache_key] = cached_geom
                return cached_geom
        except Exception:
            pass

    base_url = (settings.OSRM_BASE_URL or "http://router.project-osrm.org").rstrip("/")
    coordinates_str = ";".join(f"{float(lon):.6f},{float(lat):.6f}" for lat, lon in coords)
    osrm_url = f"{base_url}/route/v1/driving/{coordinates_str}?overview=full&geometries=geojson"

    try:
        with httpx.Client(timeout=5.0) as client:
            response = client.get(osrm_url)
            if response.status_code == 200:
                data = response.json()
                if data.get("code") == "Ok" and data.get("routes"):
                    geojson_coords = data["routes"][0]["geometry"]["coordinates"]
                    geom = [[float(lat), float(lon)] for lon, lat in geojson_coords]
                    _ROUTE_MEM_CACHE[cache_key] = geom
                    try:
                        with open(cache_file, "w", encoding="utf-8") as f:
                            json.dump(geom, f)
                    except Exception:
                        pass
                    return geom
    except Exception as e:
        print(f"[Routing] OSRM route request failed ({e}), using direct waypoints.")

    return [[float(lat), float(lon)] for lat, lon in coords]
