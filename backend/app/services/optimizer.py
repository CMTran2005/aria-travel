import math
from typing import Any, Dict, List, Optional, Tuple

from ortools.constraint_solver import pywrapcp, routing_enums_pb2

from app.services.clusterer import cluster_pois_by_day
from app.services.routing import (
    estimate_travel_time_minutes,
    get_distance_and_duration_matrix,
    haversine_distance,
)


def parse_time_to_minutes(time_str: Optional[str]) -> int:
    """Parse '08:30' or '08:30:00' to minutes from midnight."""
    if not time_str:
        return 0
    try:
        parts = str(time_str).strip().split(":")
        h = int(parts[0])
        m = int(parts[1]) if len(parts) > 1 else 0
        return max(0, h * 60 + m)
    except Exception:
        return 0


def format_minutes_to_time(minutes: int) -> str:
    """Format minutes from midnight back to 'HH:MM'."""
    clamped = max(0, int(minutes))
    h = (clamped // 60) % 24
    m = clamped % 60
    return f"{h:02d}:{m:02d}"


def get_poi_open_close_minutes(
    poi: Dict[str, Any],
    day_start_minutes: int = 480,
    day_end_minutes: int = 1320,
) -> Tuple[int, int]:
    """
    Extract raw (open_min, close_min) for a POI, respecting `opening_hours`
    and `best_time_slots` (evening-only spots like night markets open >= 17:00).
    """
    open_m = day_start_minutes
    close_m = day_end_minutes

    op = poi.get("opening_hours")
    if isinstance(op, dict) and op:
        first_slot = next(iter(op.values()), None)
        if isinstance(first_slot, (list, tuple)) and len(first_slot) == 2:
            parsed_open = parse_time_to_minutes(first_slot[0])
            parsed_close = parse_time_to_minutes(first_slot[1])
            if parsed_close == 0:
                parsed_close = 1440
            if parsed_close > parsed_open:
                open_m = parsed_open
                close_m = parsed_close

    # Enforce evening-only semantics (e.g. night markets / evening shows)
    best_slots = [str(s).lower() for s in (poi.get("best_time_slots") or [])]
    name_l = str(poi.get("name") or "").lower()
    is_evening_only = (best_slots == ["evening"]) or ("chợ đêm" in name_l) or ("night market" in name_l)
    if is_evening_only:
        open_m = max(open_m, 1020)  # >= 17:00

    effective_open = max(day_start_minutes, open_m)
    effective_close = min(day_end_minutes, close_m)
    return effective_open, effective_close


def solve_day_tsptw_ortools(
    pois: List[Dict[str, Any]],
    start_pos: Tuple[float, float],
    day_start_minutes: int = 480,   # 08:00 AM
    day_end_minutes: int = 1320,    # 22:00 PM
    time_limit_seconds: int = 1,
    use_osrm: bool = False,
) -> Optional[List[Dict[str, Any]]]:
    """
    Open-Path TSP with Time Windows (TSPTW) for a single day using Google OR-Tools:
      - Node 0: Start Depot (`start_pos`)
      - Nodes 1..M: Feasible POIs to visit
      - Node M+1: Dummy End Node (0 travel distance & 0 travel time from all nodes -> Open Path!)

    Enforces BOTH arrival and departure Time Windows:
      arrival_i >= max(day_start, open_i)
      arrival_i + duration_i <= min(day_end, close_i)

    Uses AUTOMATIC metaheuristic + solution_limit=50 + time_limit<=1s (never burns 3s on GLS).
    """
    if not pois:
        return []

    # Filter out POIs whose duration cannot possibly fit in their own [open, close] window
    feasible_pois: List[Dict[str, Any]] = []
    poi_windows: List[Tuple[int, int]] = []
    poi_durations: List[int] = []
    seen_ids = set()

    for p in pois:
        pid = p.get("id")
        if pid is not None and pid in seen_ids:
            continue
        if pid is not None:
            seen_ids.add(pid)

        duration_m = max(15, int(p.get("avg_duration_minutes") or 60))
        open_m, close_m = get_poi_open_close_minutes(p, day_start_minutes, day_end_minutes)
        latest_arrival = close_m - duration_m
        if latest_arrival >= open_m:
            feasible_pois.append(p)
            poi_windows.append((open_m, latest_arrival))
            poi_durations.append(duration_m)

    if not feasible_pois:
        return []

    # Single feasible POI shortcut (exact, zero solver overhead)
    if len(feasible_pois) == 1:
        p = feasible_pois[0]
        p_coord = (float(p["latitude"]), float(p["longitude"]))
        dist_km = haversine_distance(start_pos, p_coord)
        travel_m = estimate_travel_time_minutes(dist_km)
        open_m, latest_arrival = poi_windows[0]
        duration_m = poi_durations[0]
        start_m = max(day_start_minutes + travel_m, open_m)
        if start_m > latest_arrival:
            return []
        return [
            {
                "poi_id": p["id"],
                "poi": p,
                "visit_order": 1,
                "planned_start": format_minutes_to_time(start_m),
                "planned_end": format_minutes_to_time(start_m + duration_m),
                "travel_time_to_prev_minutes": travel_m,
                "travel_distance_meters": int(round(dist_km * 1000)),
                "status": "planned",
            }
        ]

    # Node 0 = start depot, Nodes 1..M = feasible POIs, Node M+1 = dummy end node
    m_pois = len(feasible_pois)
    end_node = m_pois + 1
    total_nodes = m_pois + 2

    real_coords: List[Tuple[float, float]] = [start_pos] + [
        (float(p["latitude"]), float(p["longitude"])) for p in feasible_pois
    ]
    mat = get_distance_and_duration_matrix(real_coords, use_osrm=use_osrm)
    raw_dists = mat["distances"]
    raw_durs = mat["durations"]

    # Build (total_nodes x total_nodes) matrices with 0 cost into dummy end_node
    dist_matrix_meters = [[0] * total_nodes for _ in range(total_nodes)]
    transit_matrix_min = [[0] * total_nodes for _ in range(total_nodes)]
    for i in range(m_pois + 1):
        for j in range(m_pois + 1):
            if i != j:
                dist_matrix_meters[i][j] = int(round(raw_dists[i][j]))
                transit_matrix_min[i][j] = max(1, int(math.ceil(raw_durs[i][j] / 60.0)))

    # Service times: Depot=0, POIs=duration_m, Dummy End=0
    service_times = [0] + poi_durations + [0]

    # Time windows: Depot=[day_start, day_end], POIs=[open, close - duration], End=[day_start, day_end]
    time_windows: List[Tuple[int, int]] = (
        [(day_start_minutes, day_end_minutes)]
        + poi_windows
        + [(day_start_minutes, day_end_minutes)]
    )

    # Open-path RoutingIndexManager: vehicle 0 starts at node 0 and ends at dummy `end_node`
    manager = pywrapcp.RoutingIndexManager(total_nodes, 1, [0], [end_node])
    routing = pywrapcp.RoutingModel(manager)

    def distance_callback(from_index: int, to_index: int) -> int:
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        return int(dist_matrix_meters[from_node][to_node])

    dist_cb_idx = routing.RegisterTransitCallback(distance_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(dist_cb_idx)

    def time_callback(from_index: int, to_index: int) -> int:
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        return int(transit_matrix_min[from_node][to_node] + service_times[from_node])

    time_cb_idx = routing.RegisterTransitCallback(time_callback)

    max_horizon = max(1440, day_end_minutes + 60)
    max_slack = max(120, day_end_minutes - day_start_minutes)
    routing.AddDimension(
        time_cb_idx,
        max_slack,    # Allow waiting for evening/later opening windows
        max_horizon,  # Max horizon
        False,        # Don't force start cumul to 0
        "Time",
    )
    time_dimension = routing.GetDimensionOrDie("Time")

    # Apply Time Windows (arrival + departure enforced via latest_arrival = close - duration)
    for node_idx in range(1, m_pois + 1):
        idx = manager.NodeToIndex(node_idx)
        tw_start, tw_end = time_windows[node_idx]
        time_dimension.CumulVar(idx).SetRange(tw_start, tw_end)

    start_index = routing.Start(0)
    end_index = routing.End(0)
    time_dimension.CumulVar(start_index).SetRange(day_start_minutes, day_end_minutes)
    time_dimension.CumulVar(end_index).SetRange(day_start_minutes, day_end_minutes)

    # Allow dropping POIs only if truly impossible to pack within day/TW constraints
    for node_idx in range(1, m_pois + 1):
        p = feasible_pois[node_idx - 1]
        score_weight = int(round(float(p.get("ai_score") or (float(p.get("rating") or 4.5) * 2.0)) * 5000))
        penalty = max(50000, 50000 + score_weight)
        routing.AddDisjunction([manager.NodeToIndex(node_idx)], penalty)

    # Fast search parameters: AUTOMATIC + solution_limit=50 + capped time_limit (<= 1s)
    search_parameters = pywrapcp.DefaultRoutingSearchParameters()
    search_parameters.first_solution_strategy = (
        routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    )
    search_parameters.local_search_metaheuristic = (
        routing_enums_pb2.LocalSearchMetaheuristic.AUTOMATIC
    )
    search_parameters.solution_limit = 50
    search_parameters.time_limit.seconds = max(1, min(int(time_limit_seconds or 1), 2))

    solution = routing.SolveWithParameters(search_parameters)
    if not solution:
        return None

    ordered_items: List[Dict[str, Any]] = []
    index = routing.Start(0)
    prev_node = 0
    visit_order = 1

    while not routing.IsEnd(index):
        node = manager.IndexToNode(index)
        if 1 <= node <= m_pois:
            poi = feasible_pois[node - 1]
            time_var = time_dimension.CumulVar(index)
            start_m = int(solution.Min(time_var))
            duration_m = service_times[node]
            end_m = start_m + duration_m

            travel_m = transit_matrix_min[prev_node][node]
            travel_d = dist_matrix_meters[prev_node][node]

            ordered_items.append(
                {
                    "poi_id": poi["id"],
                    "poi": poi,
                    "visit_order": visit_order,
                    "planned_start": format_minutes_to_time(start_m),
                    "planned_end": format_minutes_to_time(end_m),
                    "travel_time_to_prev_minutes": travel_m,
                    "travel_distance_meters": travel_d,
                    "status": "planned",
                }
            )
            visit_order += 1
            prev_node = node

        index = solution.Value(routing.NextVar(index))

    return ordered_items


def plan_greedy_day_itinerary(
    day_number: int,
    candidate_pois: List[Dict[str, Any]],
    start_pos: Optional[Tuple[float, float]] = None,
    day_start_minutes: int = 480,
    day_end_minutes: int = 1320,
    max_pois_per_day: int = 5,
) -> Dict[str, Any]:
    """
    Greedy Nearest-Neighbor with Utility score & strict Arrival/Departure Time Windows
    (Baseline for comparison & instant fallback).
    """
    unvisited = list(candidate_pois)
    current_time = day_start_minutes
    current_pos = start_pos
    itinerary_items: List[Dict[str, Any]] = []

    order = 1
    while unvisited and order <= max_pois_per_day:
        best_poi = None
        best_score = -1e9
        best_arrival = current_time
        best_departure = current_time
        best_travel_time = 0
        best_dist_m = 0

        for p in unvisited:
            p_pos = (float(p["latitude"]), float(p["longitude"]))
            if current_pos is None:
                dist_km = 0.0
                travel_m = 0
            else:
                dist_km = haversine_distance(current_pos, p_pos)
                travel_m = estimate_travel_time_minutes(dist_km)

            open_m, close_m = get_poi_open_close_minutes(p, day_start_minutes, day_end_minutes)
            duration_m = max(15, int(p.get("avg_duration_minutes") or 60))

            arrival_time = max(current_time + travel_m, open_m)
            departure_time = arrival_time + duration_m

            # Strict arrival & departure time window check
            if arrival_time < open_m or departure_time > close_m or departure_time > day_end_minutes:
                continue

            wait_m = max(0, arrival_time - (current_time + travel_m))
            ai_score = float(p.get("ai_score") or (float(p.get("rating") or 4.0) * 2.0))
            prev_poi = itinerary_items[-1]["poi"] if itinerary_items else None
            variety_bonus = 3.0 if prev_poi and prev_poi.get("category") != p.get("category") else 0.0

            utility = (ai_score * 4.0) - (dist_km * 2.5) - (wait_m * 0.05) + variety_bonus

            if utility > best_score:
                best_score = utility
                best_poi = p
                best_arrival = arrival_time
                best_departure = departure_time
                best_travel_time = travel_m
                best_dist_m = int(round(dist_km * 1000))

        if not best_poi:
            break

        itinerary_items.append(
            {
                "poi_id": best_poi["id"],
                "poi": best_poi,
                "visit_order": order,
                "planned_start": format_minutes_to_time(best_arrival),
                "planned_end": format_minutes_to_time(best_departure),
                "travel_time_to_prev_minutes": best_travel_time,
                "travel_distance_meters": best_dist_m,
                "status": "planned",
            }
        )

        current_time = best_departure
        current_pos = (float(best_poi["latitude"]), float(best_poi["longitude"]))
        unvisited.remove(best_poi)
        order += 1

    return {
        "day_number": day_number,
        "items": itinerary_items,
        "remaining_unvisited": unvisited,
    }


def schedule_multi_day_trip(
    candidate_pois: List[Dict[str, Any]],
    num_days: int = 2,
    city_center: Tuple[float, float] = (15.8800, 108.3300),
    use_ortools: bool = True,
    day_start_minutes: int = 480,
    day_end_minutes: int = 1320,
) -> List[Dict[str, Any]]:
    """
    Multi-Day Itinerary Scheduler (Baseline):
    1. Capacity-Balanced Geographic Clustering by Day.
    2. Open-Path OR-Tools TSPTW per day (strict arrival + departure TW, fast <=1s).
    3. Deduplicated Greedy fallback (strictly prevents cross-day duplicate POIs).
    """
    if num_days <= 0:
        return []

    # Pre-filter individually infeasible POIs (duration > opening window) so they
    # never consume cluster slots or starve a day of valid candidates.
    feasible_candidates: List[Dict[str, Any]] = []
    for p in candidate_pois or []:
        dur_m = max(15, int(p.get("avg_duration_minutes") or 60))
        open_m, close_m = get_poi_open_close_minutes(p, day_start_minutes, day_end_minutes)
        if close_m - dur_m >= open_m:
            feasible_candidates.append(p)

    clusters = cluster_pois_by_day(feasible_candidates, num_days)
    days: List[Dict[str, Any]] = []
    used_poi_ids: set = set()
    current_start_pos = city_center

    for day_idx in range(num_days):
        day_number = day_idx + 1
        # Filter out any POI already assigned to earlier days
        day_pois = [
            p for p in clusters.get(day_idx, []) if p.get("id") not in used_poi_ids
        ][:6]

        # If cluster ended up empty, pull strictly UNUSED feasible candidates (never duplicate!)
        if not day_pois:
            day_pois = [p for p in feasible_candidates if p.get("id") not in used_poi_ids][:5]

        day_items = None
        if use_ortools and len(day_pois) >= 1:
            try:
                day_items = solve_day_tsptw_ortools(
                    pois=day_pois,
                    start_pos=current_start_pos,
                    day_start_minutes=day_start_minutes,
                    day_end_minutes=day_end_minutes,
                    time_limit_seconds=1,
                )
            except Exception:
                day_items = None

        if not day_items:
            unused_pool = [p for p in day_pois if p.get("id") not in used_poi_ids]
            fallback = plan_greedy_day_itinerary(
                day_number=day_number,
                candidate_pois=unused_pool,
                start_pos=current_start_pos,
                day_start_minutes=day_start_minutes,
                day_end_minutes=day_end_minutes,
                max_pois_per_day=5,
            )
            day_items = fallback["items"]

        # If the day's cluster had no mutually feasible schedule, fall back to all unused candidates
        if not day_items:
            global_unused = [p for p in feasible_candidates if p.get("id") not in used_poi_ids]
            if global_unused:
                fallback = plan_greedy_day_itinerary(
                    day_number=day_number,
                    candidate_pois=global_unused,
                    start_pos=current_start_pos,
                    day_start_minutes=day_start_minutes,
                    day_end_minutes=day_end_minutes,
                    max_pois_per_day=5,
                )
                day_items = fallback["items"]

        # Record all scheduled POI IDs to guarantee zero cross-day duplication
        for it in day_items or []:
            if it.get("poi_id") is not None:
                used_poi_ids.add(it["poi_id"])

        days.append(
            {
                "day_number": day_number,
                "items": day_items or [],
            }
        )

        if day_items:
            last_poi = day_items[-1]["poi"]
            current_start_pos = (float(last_poi["latitude"]), float(last_poi["longitude"]))
        else:
            current_start_pos = city_center

    return days
