"""
Academic Multi-Objective & Adaptive Replanning Benchmark Engine for ARIA (P5).

Compares 4 algorithms on the exact same province (34 Vietnam provinces 2025),
duration (2-5 days), budget, and 3-hour weather forecast:
  1. Greedy Nearest-Neighbor Utility (`greedy_nn`)
  2. Single-Objective OR-Tools TSPTW (`ortools_tsptw` — open-path + departure TW)
  3. Weighted-Sum OR-Tools (`weighted_sum_ortools` — multi-weight scalarization)
  4. Hybrid NSGA-II (MO-TOPTW) (`hybrid_nsga2` — proposed algorithm)

Measures standard academic multi-objective indicators:
  - Shared-Reference Exact 4D Hypervolume (HV)
  - Pareto Front Size (`pareto_size`)
  - Utility & Category Diversity (`utility_diversity`)
  - Road / OSRM Total Distance (`total_distance_km`) & Travel Minutes
  - Total Cost (`total_cost_usd`) & Budget Feasibility (`budget_feasible`)
  - Time Window Feasibility (`time_window_feasible_pct`)
  - Weather Risk (`weather_risk`)
  - Wall-Clock Runtime (`runtime_ms`)

Plus 3-Scenario Adaptive Replanning Benchmark (Rain Forecast, POI Closed, Traffic Delay 45m):
  - `replan_latency_ms`, `stability_pct` (Jaccard), `risk_reduction_pct`, `delta_distance_km`.
"""

from __future__ import annotations

from collections import Counter
import copy
import math
import time
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from app.data.vietnam_provinces_2025 import resolve_province
from app.services.clusterer import cluster_pois_by_day
from app.services.fallback_store import get_curated_pois_for_city
from app.services.mo_optimizer import (
    LAMBDA_DIV,
    LAMBDA_REP,
    TRANSIT_USD_PER_KM,
    _hv_3d,
    fast_non_dominated_sort,
    optimize_trip_mo_nsga2,
)
from app.services.optimizer import (
    get_poi_open_close_minutes,
    parse_time_to_minutes,
    plan_greedy_day_itinerary,
    schedule_multi_day_trip,
    solve_day_tsptw_ortools,
)
from app.services.recommender import recommend_pois
from app.services.replanner import (
    DAY_END_MINUTES,
    DAY_START_MINUTES,
    ROAD_DETOUR_FACTOR,
    _outdoor_exposure_weight,
    is_outdoor_poi,
    replan_trip_itinerary,
)
from app.services.routing import (
    estimate_travel_time_minutes,
    get_distance_and_duration_matrix,
    get_traffic_multiplier,
    haversine_distance,
)
from app.services.weather import get_slot_weather_risk, get_weather_forecast


# ---------------------------------------------------------------------------
# Fixed Route Metric Calculator (Fixes Day-2 Depot Teleport Bug)
# ---------------------------------------------------------------------------


def compute_total_route_metrics(
    items: List[Dict[str, Any]],
    start_pos: Optional[Tuple[float, float]] = None,
) -> Tuple[float, int]:
    """
    Compute total road-adjusted travel distance (km) and travel time (minutes)
    for a single day's ordered items.
    When `start_pos` is None, computes pure open-path leg-to-leg distance between
    consecutive POIs in the day (no artificial depot teleport on Day 2+).
    """
    if not items:
        return 0.0, 0

    total_dist_km = 0.0
    total_travel_minutes = 0
    curr: Optional[Tuple[float, float]] = start_pos

    for idx, it in enumerate(items):
        poi = it.get("poi") or {}
        p_lat = float(poi["latitude"])
        p_lon = float(poi["longitude"])
        pos = (p_lat, p_lon)

        if curr is not None:
            straight_km = haversine_distance(curr, pos)
            road_km = straight_km * ROAD_DETOUR_FACTOR
            total_dist_km += road_km
            dep_min = parse_time_to_minutes(it.get("planned_start") or "09:00")
            leg_min = it.get("travel_time_to_prev_minutes")
            if idx == 0 and start_pos is None:
                leg_min = 0
            elif straight_km <= 1e-6:
                leg_min = 0
            elif leg_min is None or int(leg_min) <= 0:
                leg_min = max(1, int(round(estimate_travel_time_minutes(straight_km) * get_traffic_multiplier(dep_min))))
            total_travel_minutes += int(leg_min)
        curr = pos

    return round(total_dist_km, 2), int(total_travel_minutes)


def benchmark_greedy_vs_ortools(
    pois: List[Dict[str, Any]],
    num_days: int = 2,
    city_center: Tuple[float, float] = (15.8800, 108.3300),
) -> Dict[str, Any]:
    """
    Backwards-compatible Greedy vs OR-Tools comparison with the Day-2 depot bug fixed:
    each day's distance is evaluated from its actual starting depot (`day_starts[i]`),
    NOT erroneously reset to `city_center` on Day 2+.
    """
    # 1. Greedy Baseline
    start_time_g = time.perf_counter()
    greedy_days: List[List[Dict[str, Any]]] = []
    greedy_starts: List[Tuple[float, float]] = []
    unvisited_g = list(pois)
    curr_pos_g = city_center

    for day in range(1, num_days + 1):
        if not unvisited_g:
            break
        greedy_starts.append(curr_pos_g)
        g_plan = plan_greedy_day_itinerary(
            day_number=day,
            candidate_pois=unvisited_g,
            start_pos=curr_pos_g,
            day_start_minutes=480,
            day_end_minutes=1320,
            max_pois_per_day=5,
        )
        greedy_days.append(g_plan["items"])
        unvisited_g = g_plan["remaining_unvisited"]
        if g_plan["items"]:
            last_p = g_plan["items"][-1]["poi"]
            curr_pos_g = (float(last_p["latitude"]), float(last_p["longitude"]))

    greedy_calc_time_ms = round((time.perf_counter() - start_time_g) * 1000, 2)

    # 2. OR-Tools + Capacity-Balanced Clustering
    start_time_opt = time.perf_counter()
    clusters = cluster_pois_by_day(pois, num_days)
    ortools_days: List[List[Dict[str, Any]]] = []
    ortools_starts: List[Tuple[float, float]] = []
    curr_pos_opt = city_center
    used_opt: Set[int] = set()

    for day_idx in range(num_days):
        day_number = day_idx + 1
        ortools_starts.append(curr_pos_opt)
        day_pois = [p for p in clusters.get(day_idx, []) if p.get("id") not in used_opt][:6]
        items = None
        if len(day_pois) >= 1:
            try:
                items = solve_day_tsptw_ortools(
                    pois=day_pois,
                    start_pos=curr_pos_opt,
                    day_start_minutes=480,
                    day_end_minutes=1320,
                    time_limit_seconds=1,
                )
            except Exception:
                items = None

        if not items:
            fb = plan_greedy_day_itinerary(
                day_number=day_number,
                candidate_pois=day_pois,
                start_pos=curr_pos_opt,
                day_start_minutes=480,
                day_end_minutes=1320,
                max_pois_per_day=5,
            )
            items = fb["items"]

        for it in items or []:
            if it.get("poi_id") is not None:
                used_opt.add(int(it["poi_id"]))
        ortools_days.append(items or [])
        if items:
            last_p = items[-1]["poi"]
            curr_pos_opt = (float(last_p["latitude"]), float(last_p["longitude"]))

    ortools_calc_time_ms = round((time.perf_counter() - start_time_opt) * 1000, 2)

    # 3. Aggregate totals using each day's TRUE starting position
    greedy_total_km = 0.0
    greedy_total_minutes = 0
    greedy_poi_count = sum(len(d) for d in greedy_days)
    for day_items, d_start in zip(greedy_days, greedy_starts):
        d_km, d_min = compute_total_route_metrics(day_items, d_start)
        greedy_total_km += d_km
        greedy_total_minutes += d_min

    ortools_total_km = 0.0
    ortools_total_minutes = 0
    ortools_poi_count = sum(len(d) for d in ortools_days)
    for day_items, d_start in zip(ortools_days, ortools_starts):
        d_km, d_min = compute_total_route_metrics(day_items, d_start)
        ortools_total_km += d_km
        ortools_total_minutes += d_min

    distance_improvement_pct = 0.0
    if greedy_total_km > 0:
        distance_improvement_pct = round(
            ((greedy_total_km - ortools_total_km) / greedy_total_km) * 100, 1
        )

    return {
        "num_days": num_days,
        "input_pois_count": len(pois),
        "greedy_baseline": {
            "total_distance_km": round(greedy_total_km, 2),
            "total_travel_minutes": greedy_total_minutes,
            "pois_visited": greedy_poi_count,
            "runtime_ms": greedy_calc_time_ms,
        },
        "ortools_optimization": {
            "total_distance_km": round(ortools_total_km, 2),
            "total_travel_minutes": ortools_total_minutes,
            "pois_visited": ortools_poi_count,
            "runtime_ms": ortools_calc_time_ms,
        },
        "distance_improvement_percent": distance_improvement_pct,
        "time_saving_minutes": max(0, greedy_total_minutes - ortools_total_minutes),
    }


# ---------------------------------------------------------------------------
# Unified Academic Evaluator & Shared-Reference 4D Hypervolume
# ---------------------------------------------------------------------------


def _normalize_cat(poi: Dict[str, Any]) -> str:
    raw = str(poi.get("category") or "other").strip().lower()
    for prefix in ("amenity=", "tourism=", "leisure=", "historic="):
        if raw.startswith(prefix):
            raw = raw[len(prefix):]
    return raw or "other"


def _evaluate_days_unified(
    days: List[Dict[str, Any]],
    budget_usd: float,
    weather_forecast: Dict[str, Any],
    dist_lookup: Optional[Dict[Tuple[int, int], Tuple[float, float]]] = None,
    day_start_minutes: int = DAY_START_MINUTES,
    day_end_minutes: int = 1320,
    label: str = "",
) -> Dict[str, Any]:
    """
    Evaluate any multi-day itinerary produced by any of the 4 algorithms using the
    EXACT same mathematical formulas (open-path per day, road/OSRM distance, traffic
    multiplier, Shannon diversity entropy, strict arrival/departure TW feasibility,
    3h weather risk, load balance).
    """
    total_pois = 0
    total_dist_km = 0.0
    total_travel_min = 0
    poi_cost_usd = 0.0
    score_sum = 0.0
    weather_risk = 0.0
    tw_feasible_count = 0
    consecutive_same_cat = 0
    cat_counter: Counter[str] = Counter()
    day_counts: List[int] = []

    for d_idx, day in enumerate(days):
        items = list(day.get("items") or [])
        day_counts.append(len(items))
        prev_poi: Optional[Dict[str, Any]] = None
        prev_cat: Optional[str] = None
        prev_end_min = day_start_minutes

        for idx, it in enumerate(items):
            poi = it.get("poi") or {}
            total_pois += 1

            # Open-path intra-day leg-to-leg distance (consistent across all 4 algorithms)
            if prev_poi is not None:
                u_id = int(prev_poi.get("id") or -1)
                v_id = int(poi.get("id") or -1)
                if dist_lookup is not None and (u_id, v_id) in dist_lookup:
                    leg_km, base_min = dist_lookup[(u_id, v_id)]
                else:
                    s_km = haversine_distance(
                        (float(prev_poi["latitude"]), float(prev_poi["longitude"])),
                        (float(poi["latitude"]), float(poi["longitude"])),
                    )
                    leg_km = s_km * ROAD_DETOUR_FACTOR
                    base_min = float(estimate_travel_time_minutes(s_km))
                dep_m = prev_end_min
                leg_min = max(1, int(round(base_min * get_traffic_multiplier(dep_m))))
                total_dist_km += leg_km
                total_travel_min += leg_min

            # Cost & Utility
            poi_cost_usd += float(poi.get("avg_cost_usd") or 0.0)
            sc = it.get("ai_score")
            if sc is None:
                sc = poi.get("ai_score")
            if sc is None:
                sc = min(10.0, float(poi.get("rating") or 4.5) * 2.0)
            score_sum += float(sc)

            # Diversity & consecutive category penalty
            cat = _normalize_cat(poi)
            cat_counter[cat] += 1
            if prev_cat is not None and prev_cat == cat:
                consecutive_same_cat += 1
            prev_cat = cat

            # Strict Arrival + Departure Time Window feasibility check
            st_m = parse_time_to_minutes(it.get("planned_start") or "09:00")
            dur_m = max(15, int(poi.get("avg_duration_minutes") or 60))
            en_m = parse_time_to_minutes(it.get("planned_end") or "")
            if en_m <= st_m:
                en_m = st_m + dur_m
            open_m, close_m = get_poi_open_close_minutes(poi, day_start_minutes, day_end_minutes)
            if st_m >= open_m and en_m <= min(close_m, day_end_minutes) and st_m >= day_start_minutes:
                tw_feasible_count += 1

            # 3-hour Weather Risk
            slot_risk = get_slot_weather_risk(weather_forecast, d_idx, st_m, en_m)["risk_score"]
            exposure = _outdoor_exposure_weight(poi)
            weather_risk += exposure * slot_risk * (dur_m / 60.0)

            prev_poi = poi
            prev_end_min = en_m

    # Shannon entropy of categories
    entropy = 0.0
    if total_pois > 0:
        for cnt in cat_counter.values():
            p = cnt / total_pois
            if p > 0:
                entropy -= p * math.log2(p)

    utility_diversity = round(score_sum + LAMBDA_DIV * entropy - LAMBDA_REP * consecutive_same_cat, 2)
    transit_cost_usd = round(total_dist_km * TRANSIT_USD_PER_KM, 2)
    total_cost_usd = round(poi_cost_usd + transit_cost_usd, 2)
    budget_feasible = bool(budget_usd <= 0 or total_cost_usd <= budget_usd)
    overrun_penalty = max(0.0, total_cost_usd - budget_usd) * 1.5 if budget_usd > 0 else 0.0

    load_stddev = float(np.std(day_counts)) if len(day_counts) > 1 else 0.0
    tw_feasible_pct = round(100.0 * tw_feasible_count / total_pois, 1) if total_pois > 0 else 0.0

    # Standardized 4D minimization objective vector matching MO-TOPTW
    f1_neg = -utility_diversity
    f2_travel = round(total_travel_min + 0.5 * total_dist_km, 3)
    f3_cost = round(total_cost_usd + overrun_penalty, 3)
    f4_risk_fatigue = round(weather_risk * 10.0 + load_stddev * 1.5, 3)

    return {
        "label": label,
        "total_pois": int(total_pois),
        "total_distance_km": round(total_dist_km, 2),
        "total_travel_minutes": int(total_travel_min),
        "total_cost_usd": total_cost_usd,
        "poi_cost_usd": round(poi_cost_usd, 2),
        "transit_cost_usd": transit_cost_usd,
        "budget_feasible": budget_feasible,
        "utility_diversity": utility_diversity,
        "diversity_entropy": round(entropy, 3),
        "time_window_feasible_pct": tw_feasible_pct,
        "weather_risk": round(weather_risk, 3),
        "load_stddev": round(load_stddev, 3),
        "obj_vec": (f1_neg, f2_travel, f3_cost, f4_risk_fatigue),
    }


def compute_shared_hypervolume_4d(
    algo_obj_vectors: List[Tuple[float, float, float, float]],
    global_mins: np.ndarray,
    global_maxs: np.ndarray,
    ref_point: Tuple[float, float, float, float] = (1.1, 1.1, 1.1, 1.1),
) -> float:
    """
    Compute exact 4D Lebesgue Hypervolume of an algorithm's Pareto front normalized
    against the SHARED global utopia (`global_mins`) and nadir (`global_maxs`) across
    all compared algorithms so HV values are strictly apples-to-apples comparable.
    """
    if not algo_obj_vectors:
        return 0.0

    spans = global_maxs - global_mins
    norm_pts: List[Tuple[float, float, float, float]] = []
    for vec in algo_obj_vectors:
        coords: List[float] = []
        for k in range(4):
            if spans[k] > 1e-9:
                c = float((vec[k] - global_mins[k]) / spans[k])
            else:
                c = 0.35
            coords.append(max(0.0, min(1.05, c)))
        norm_pts.append((coords[0], coords[1], coords[2], coords[3]))

    valid = [
        p for p in norm_pts
        if p[0] < ref_point[0] and p[1] < ref_point[1] and p[2] < ref_point[2] and p[3] < ref_point[3]
    ]
    if not valid:
        return 0.0

    valid.sort(key=lambda pt: pt[3])
    hv_raw = 0.0
    active_3d: List[Tuple[float, float, float]] = []
    n = len(valid)
    for i in range(n):
        active_3d.append((valid[i][0], valid[i][1], valid[i][2]))
        w_curr = valid[i][3]
        w_next = valid[i + 1][3] if i + 1 < n else ref_point[3]
        dw = w_next - w_curr
        if dw > 1e-12:
            hv_raw += _hv_3d(active_3d, (ref_point[0], ref_point[1], ref_point[2])) * dw

    ref_vol = ref_point[0] * ref_point[1] * ref_point[2] * ref_point[3]
    return round(max(0.0, min(1.0, hv_raw / ref_vol)), 4)


def _build_benchmark_weather(city: str) -> Dict[str, Any]:
    """
    Fetch city's 5-day/3h forecast; if completely dry across Day 1, inject a realistic
    tropical afternoon shower on Day 1 (pop=0.75) so weather-risk trade-offs and
    rain replanning stability are meaningfully measurable during evaluation.
    """
    fc = copy.deepcopy(get_weather_forecast(city))
    slots = fc.get("slots") or []
    day0_max_pop = max((float(sl.get("pop", 0.0)) for sl in slots if int(sl.get("day_offset", -1)) == 0), default=0.0)
    if day0_max_pop < 0.50:
        for sl in slots:
            d_off = int(sl.get("day_offset", -1))
            hr = int(sl.get("hour", 0))
            if d_off == 0 and 12 <= hr <= 17:
                sl["pop"] = 0.78
                sl["rain_3h_mm"] = 6.4
                sl["condition"] = "Rain"
                sl["description"] = "Mưa rào buổi chiều"
                sl["risk_score"] = 0.78
            elif d_off >= 1 and float(sl.get("risk_score", 0.0)) >= 0.45:
                sl["pop"] = 0.12
                sl["rain_3h_mm"] = 0.0
                sl["condition"] = "Clear"
                sl["description"] = "Trời quang"
                sl["risk_score"] = 0.10
    return fc


# ---------------------------------------------------------------------------
# 4-Algorithm Benchmark + 3-Scenario Replanning Benchmark
# ---------------------------------------------------------------------------


def _run_weighted_sum_ortools(
    pois: List[Dict[str, Any]],
    num_days: int,
    budget_usd: float,
    city_center: Tuple[float, float],
    weather_forecast: Dict[str, Any],
    dist_lookup: Dict[Tuple[int, int], Tuple[float, float]],
    pace: str = "balanced",
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], float]:
    """
    Algorithm 3: Weighted-Sum OR-Tools — approximates multi-objective optimization
    by running 5 distinct scalarized weight vectors over POI selection + OR-Tools TSPTW.
    """
    t0 = time.perf_counter()
    base_cap = {"relaxed": 3, "balanced": 4, "packed": 5}.get(pace, 4)
    profiles = [
        {"name": "WS-Balanced", "w_u": 0.45, "w_c": 0.25, "w_r": 0.30, "per_day": base_cap},
        {"name": "WS-Experience", "w_u": 0.75, "w_c": 0.10, "w_r": 0.15, "per_day": min(6, base_cap + 1)},
        {"name": "WS-LowCost", "w_u": 0.20, "w_c": 0.70, "w_r": 0.10, "per_day": base_cap},
        {"name": "WS-WeatherSafe", "w_u": 0.25, "w_c": 0.15, "w_r": 0.60, "per_day": base_cap},
        {"name": "WS-Compact", "w_u": 0.35, "w_c": 0.35, "w_r": 0.30, "per_day": max(2, base_cap - 1)},
    ]

    max_cost = max((float(p.get("avg_cost_usd") or 0.0) for p in pois), default=10.0) or 10.0
    evaluated_runs: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = []
    seen_sigs: Set[Tuple[int, ...]] = set()

    for prof in profiles:
        ranked = sorted(
            pois,
            key=lambda p: (
                prof["w_u"] * (float(p.get("ai_score") or 7.5) / 10.0)
                - prof["w_c"] * (float(p.get("avg_cost_usd") or 0.0) / max_cost)
                - prof["w_r"] * _outdoor_exposure_weight(p)
            ),
            reverse=True,
        )
        subset_size = min(len(ranked), max(num_days * prof["per_day"] + 2, num_days * 3))
        subset = ranked[:subset_size]
        days = schedule_multi_day_trip(
            candidate_pois=subset,
            num_days=num_days,
            city_center=city_center,
            use_ortools=True,
            day_start_minutes=DAY_START_MINUTES,
            day_end_minutes=1320,
        )
        # Respect profile's per-day cap consistently with pace
        for d in days:
            d["items"] = (d.get("items") or [])[: prof["per_day"]]

        sig = tuple(int(it["poi_id"]) for d in days for it in (d.get("items") or []))
        if sig in seen_sigs or not sig:
            continue
        seen_sigs.add(sig)

        ev = _evaluate_days_unified(
            days=days,
            budget_usd=budget_usd,
            weather_forecast=weather_forecast,
            dist_lookup=dist_lookup,
            label=prof["name"],
        )
        evaluated_runs.append((ev, days))

    runtime_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if not evaluated_runs:
        return [], [], runtime_ms

    # Extract non-dominated front among the scalarized runs
    obj_vecs = [ev["obj_vec"] for ev, _ in evaluated_runs]
    fronts = fast_non_dominated_sort(obj_vecs)
    nd_indices = fronts[0] if fronts else list(range(len(evaluated_runs)))
    nd_evals = [evaluated_runs[i][0] for i in nd_indices]
    rep_days = evaluated_runs[nd_indices[0]][1]
    return nd_evals, rep_days, runtime_ms


def _run_replanning_benchmark(
    base_days: List[Dict[str, Any]],
    candidate_pois: List[Dict[str, Any]],
    city_center: Tuple[float, float],
    weather_forecast: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    Evaluate Adaptive MO-Replanner across 3 standardized real-time disruption scenarios:
      1. Rain Forecast (Heavy rain Day 1 afternoon, dry Day 2 -> tests Cross-Day Swap / Indoor Swap)
      2. POI Closed (Unfrozen stop on Day 1)
      3. Traffic Delay +45 minutes (Midnight-safe shift on Day 1)
    """
    results: List[Dict[str, Any]] = []

    # Prepare a clean forecast where Day 1 has heavy afternoon rain and Day 2+ is dry
    rain_fc = copy.deepcopy(weather_forecast)
    for sl in rain_fc.get("slots") or []:
        if int(sl.get("day_offset", -1)) == 0 and 12 <= int(sl.get("hour", 0)) <= 18:
            sl["pop"] = 0.90
            sl["rain_3h_mm"] = 10.2
            sl["condition"] = "Rain"
            sl["risk_score"] = 0.90
        elif int(sl.get("day_offset", -1)) >= 1:
            sl["pop"] = 0.10
            sl["rain_3h_mm"] = 0.0
            sl["condition"] = "Clear"
            sl["risk_score"] = 0.08

    # Ensure Day 1 has at least one outdoor stop if possible for a meaningful rain test
    rain_base = copy.deepcopy(base_days)
    day1_items = rain_base[0].get("items") or [] if rain_base else []
    if day1_items and not any(is_outdoor_poi(it.get("poi") or {}) for it in day1_items):
        used_ids = {int(it["poi_id"]) for d in rain_base for it in (d.get("items") or [])}
        outdoor_cand = next((p for p in candidate_pois if int(p["id"]) not in used_ids and is_outdoor_poi(p)), None)
        if outdoor_cand:
            day1_items[-1]["poi_id"] = outdoor_cand["id"]
            day1_items[-1]["poi"] = dict(outdoor_cand)

    # Scenario 1: Rain Forecast
    r1 = replan_trip_itinerary(
        current_days=rain_base,
        all_candidate_pois=candidate_pois,
        trigger_type="weather_rain",
        target_day_number=1,
        city_center=city_center,
        weather_forecast=rain_fc,
        simulation_overrides={"rain_slot": "all_day", "rain_prob": 0.90},
        mode="preview",
        compute_osrm_geometry=False,
    )
    d1 = r1["diff_summary"]
    results.append(
        {
            "scenario_id": "rain_forecast",
            "scenario_name": "Dự báo Mưa lớn (Ngày 1)",
            "trigger_type": "weather_rain",
            "replan_latency_ms": r1["replan_latency_ms"],
            "stability_pct": d1["stability_pct"],
            "poi_retention_pct": d1.get("poi_retention_pct", d1["stability_pct"]),
            "risk_reduction_pct": d1.get("risk_reduction_pct", 0.0),
            "delta_distance_km": d1["delta_km"],
            "delta_minutes": d1["delta_minutes"],
            "delta_cost_usd": d1["delta_cost_usd"],
            "swapped_cross_day_count": len(d1.get("swapped_cross_day") or []),
            "added_count": len(d1.get("added_pois") or []),
            "removed_count": len(d1.get("removed_pois") or []),
            "xai_explanation": d1["xai_explanation"],
        }
    )

    # Scenario 2: POI Closed (Day 1 middle/first stop)
    closed_id = None
    if base_days and base_days[0].get("items"):
        closed_id = int(base_days[0]["items"][0]["poi_id"])
    r2 = replan_trip_itinerary(
        current_days=copy.deepcopy(base_days),
        all_candidate_pois=candidate_pois,
        trigger_type="poi_closed",
        target_day_number=1,
        closed_poi_id=closed_id,
        city_center=city_center,
        weather_forecast=weather_forecast,
        mode="preview",
        compute_osrm_geometry=False,
    )
    d2 = r2["diff_summary"]
    results.append(
        {
            "scenario_id": "poi_closed",
            "scenario_name": "Đóng cửa đột xuất 1 điểm (Ngày 1)",
            "trigger_type": "poi_closed",
            "replan_latency_ms": r2["replan_latency_ms"],
            "stability_pct": d2["stability_pct"],
            "poi_retention_pct": d2.get("poi_retention_pct", d2["stability_pct"]),
            "risk_reduction_pct": d2.get("risk_reduction_pct", 0.0),
            "delta_distance_km": d2["delta_km"],
            "delta_minutes": d2["delta_minutes"],
            "delta_cost_usd": d2["delta_cost_usd"],
            "swapped_cross_day_count": 0,
            "added_count": len(d2.get("added_pois") or []),
            "removed_count": len(d2.get("removed_pois") or []),
            "xai_explanation": d2["xai_explanation"],
        }
    )

    # Scenario 3: Traffic Delay 45m
    r3 = replan_trip_itinerary(
        current_days=copy.deepcopy(base_days),
        all_candidate_pois=candidate_pois,
        trigger_type="traffic_delay",
        target_day_number=1,
        delay_minutes=45,
        city_center=city_center,
        weather_forecast=weather_forecast,
        mode="preview",
        compute_osrm_geometry=False,
    )
    d3 = r3["diff_summary"]
    results.append(
        {
            "scenario_id": "traffic_delay_45m",
            "scenario_name": "Kẹt xe / Trễ tiến độ +45 phút (Ngày 1)",
            "trigger_type": "traffic_delay",
            "replan_latency_ms": r3["replan_latency_ms"],
            "stability_pct": d3["stability_pct"],
            "poi_retention_pct": d3.get("poi_retention_pct", d3["stability_pct"]),
            "risk_reduction_pct": d3.get("risk_reduction_pct", 0.0),
            "delta_distance_km": d3["delta_km"],
            "delta_minutes": d3["delta_minutes"],
            "delta_cost_usd": d3["delta_cost_usd"],
            "swapped_cross_day_count": 0,
            "added_count": len(d3.get("added_pois") or []),
            "removed_count": len(d3.get("removed_pois") or []),
            "xai_explanation": d3["xai_explanation"],
        }
    )

    return results


def _build_markdown_report(
    config: Dict[str, Any],
    algorithms: List[Dict[str, Any]],
    replanning: List[Dict[str, Any]],
) -> str:
    lines: List[str] = [
        f"# Báo cáo Thực nghiệm Định lượng ARIA — {config['city']} ({config['num_days']} ngày, Ngân sách ${config['budget_usd']})",
        "",
        "## 1. So sánh 4 Thuật toán Lập lịch trình (MO-TOPTW Benchmark)",
        "",
        "| Thuật toán | Hypervolume (HV) | Pareto Size | Utility + Diversity | Quãng đường (km) | Chi phí (USD) | Đạt ngân sách | TW Feasible (%) | Rủi ro thời tiết | Runtime (ms) |",
        "|---|---:|---:|---:|---:|---:|:---:|---:|---:|---:|",
    ]
    for a in algorithms:
        bf = "Có" if a["budget_feasible"] else "Vượt"
        lines.append(
            f"| {a['name']} | {a['hypervolume']:.4f} | {a['pareto_size']} | "
            f"{a['utility_diversity']:.2f} | {a['total_distance_km']:.2f} | "
            f"${a['total_cost_usd']:.2f} | {bf} | {a['time_window_feasible_pct']:.1f}% | "
            f"{a['weather_risk']:.3f} | {a['runtime_ms']:.1f} |"
        )

    lines.extend(
        [
            "",
            "## 2. Thực nghiệm Tái lập Thích ứng Thời gian thực (Adaptive Replanning Benchmark)",
            "",
            "| Kịch bản sự cố | Độ trễ (ms) | Độ ổn định Jaccard (%) | Giảm rủi ro (%) | Δ Quãng đường (km) | Δ Chi phí (USD) | Hoán đổi chéo ngày |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for r in replanning:
        lines.append(
            f"| {r['scenario_name']} | {r['replan_latency_ms']:.2f} | {r['stability_pct']:.1f}% | "
            f"{r['risk_reduction_pct']:.1f}% | {r['delta_distance_km']:+.2f} | "
            f"{r['delta_cost_usd']:+.2f} | {r['swapped_cross_day_count']} |"
        )
    return "\n".join(lines)


def run_comprehensive_benchmark(
    city: str = "TP. Đà Nẵng",
    num_days: int = 3,
    budget_usd: float = 150.0,
    pace: str = "balanced",
    sub_area: Optional[str] = None,
    use_osrm: bool = False,
    seed: int = 42,
) -> Dict[str, Any]:
    """
    Execute the complete P5 multi-algorithm + replanning benchmark for a province
    in Vietnam's 34-province (2025) dataset.
    """
    resolved = resolve_province(city)
    if not resolved:
        raise ValueError(f"Không tìm thấy tỉnh/thành phố '{city}' trong danh mục 34 tỉnh/thành Việt Nam 2025.")

    canonical_city = resolved["city"]
    eff_sub_area = sub_area or resolved.get("sub_area")
    city_center = (
        float(resolved["province"]["center_lat"]),
        float(resolved["province"]["center_lon"]),
    )
    eff_days = max(2, min(5, int(num_days or 3)))
    eff_budget = max(20.0, float(budget_usd or 150.0))
    eff_pace = pace if pace in ("relaxed", "balanced", "packed") else "balanced"

    raw_pois = get_curated_pois_for_city(canonical_city, sub_area=eff_sub_area)
    if len(raw_pois) < eff_days * 3:
        raw_pois = get_curated_pois_for_city(canonical_city)
    if not raw_pois:
        raise ValueError(f"Chưa có dữ liệu POI cho '{canonical_city}'.")

    weather_forecast = _build_benchmark_weather(canonical_city)

    # Score candidate pool uniformly via Stage 1+2 Hybrid Recommender
    scored_pois = recommend_pois(
        city=canonical_city,
        intent={
            "city": canonical_city,
            "num_days": eff_days,
            "budget_usd": eff_budget,
            "travel_style": ["heritage", "street_food", "nature"],
            "group_type": "couple",
        },
        candidate_pois=raw_pois,
        weather_context=weather_forecast,
        sub_area=eff_sub_area,
        use_llm_rerank=False,
    )

    # Precompute shared OSRM/road distance & duration lookup across all candidate POIs
    coords = [(float(p["latitude"]), float(p["longitude"])) for p in scored_pois]
    mat = get_distance_and_duration_matrix(coords, use_osrm=use_osrm)
    dist_lookup: Dict[Tuple[int, int], Tuple[float, float]] = {}
    for i, pi in enumerate(scored_pois):
        uid = int(pi["id"])
        for j, pj in enumerate(scored_pois):
            vid = int(pj["id"])
            dist_lookup[(uid, vid)] = (
                float(mat["distances"][i][j]) / 1000.0,
                float(mat["durations"][i][j]) / 60.0,
            )

    pace_per_day = {"relaxed": 3, "balanced": 4, "packed": 5}.get(eff_pace, 4)

    # ---- Algorithm 1: Greedy Nearest-Neighbor Utility ----
    t0 = time.perf_counter()
    greedy_days: List[Dict[str, Any]] = []
    unvisited_g = list(scored_pois)
    curr_pos: Optional[Tuple[float, float]] = city_center
    for d in range(1, eff_days + 1):
        if not unvisited_g:
            greedy_days.append({"day_number": d, "items": []})
            continue
        gp = plan_greedy_day_itinerary(
            day_number=d,
            candidate_pois=unvisited_g,
            start_pos=curr_pos,
            day_start_minutes=DAY_START_MINUTES,
            day_end_minutes=1320,
            max_pois_per_day=pace_per_day,
        )
        greedy_days.append({"day_number": d, "items": gp["items"]})
        unvisited_g = gp["remaining_unvisited"]
        if gp["items"]:
            lp = gp["items"][-1]["poi"]
            curr_pos = (float(lp["latitude"]), float(lp["longitude"]))
    greedy_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    greedy_eval = _evaluate_days_unified(
        days=greedy_days,
        budget_usd=eff_budget,
        weather_forecast=weather_forecast,
        dist_lookup=dist_lookup,
        label="Greedy NN",
    )

    # ---- Algorithm 2: Single-Objective OR-Tools TSPTW ----
    t1 = time.perf_counter()
    ortools_days = schedule_multi_day_trip(
        candidate_pois=scored_pois,
        num_days=eff_days,
        city_center=city_center,
        use_ortools=True,
        day_start_minutes=DAY_START_MINUTES,
        day_end_minutes=1320,
    )
    for d in ortools_days:
        d["items"] = (d.get("items") or [])[:pace_per_day]
    ortools_ms = round((time.perf_counter() - t1) * 1000.0, 2)
    ortools_eval = _evaluate_days_unified(
        days=ortools_days,
        budget_usd=eff_budget,
        weather_forecast=weather_forecast,
        dist_lookup=dist_lookup,
        label="OR-Tools TSPTW",
    )

    # ---- Algorithm 3: Weighted-Sum OR-Tools ----
    ws_evals, _, ws_ms = _run_weighted_sum_ortools(
        pois=scored_pois,
        num_days=eff_days,
        budget_usd=eff_budget,
        city_center=city_center,
        weather_forecast=weather_forecast,
        dist_lookup=dist_lookup,
        pace=eff_pace,
    )

    # ---- Algorithm 4: Hybrid NSGA-II (MO-TOPTW — Proposed) ----
    t3 = time.perf_counter()
    nsga_res = optimize_trip_mo_nsga2(
        candidate_pois=scored_pois,
        num_days=eff_days,
        budget_usd=eff_budget,
        city_center=city_center,
        pace=eff_pace,
        weather_forecast=weather_forecast,
        use_osrm=use_osrm,
        pop_size=40,
        generations=28,
        seed=seed,
        include_full_front=True,
    )
    nsga_ms = round((time.perf_counter() - t3) * 1000.0, 2)

    # Evaluate the FULL non-dominated Pareto front of Hybrid NSGA-II under the exact same
    # unified evaluator so Shared-Reference 4D Hypervolume reflects the true front size.
    def _days_sig(days_list: List[Dict[str, Any]]) -> Tuple[Tuple[int, ...], ...]:
        return tuple(
            tuple(int(it["poi_id"]) for it in (d.get("items") or []) if it.get("poi_id") is not None)
            for d in days_list
        )

    rep_label_by_sig: Dict[Tuple[Tuple[int, ...], ...], str] = {}
    knee_eval: Optional[Dict[str, Any]] = None
    nsga_evals: List[Dict[str, Any]] = []
    seen_nsga_sigs: Set[Tuple[Tuple[int, ...], ...]] = set()

    for sol in nsga_res.get("pareto_solutions") or []:
        s_days = sol.get("days") or []
        sig = _days_sig(s_days)
        lbl = sol.get("label") or sol.get("solution_id") or "NSGA-II"
        if sig not in rep_label_by_sig:
            rep_label_by_sig[sig] = lbl
        if sig not in seen_nsga_sigs:
            seen_nsga_sigs.add(sig)
            ev = _evaluate_days_unified(
                days=s_days,
                budget_usd=eff_budget,
                weather_forecast=weather_forecast,
                dist_lookup=dist_lookup,
                label=lbl,
            )
            nsga_evals.append(ev)
            if sol.get("solution_id") == nsga_res.get("selected_solution_id"):
                knee_eval = ev
        elif sol.get("solution_id") == nsga_res.get("selected_solution_id") and knee_eval is None:
            knee_eval = next(
                (e for e in nsga_evals if e["label"] == rep_label_by_sig.get(sig)),
                None,
            )

    for front_sol in nsga_res.get("full_pareto_front") or []:
        f_days = front_sol.get("days") or []
        sig = _days_sig(f_days)
        if sig in seen_nsga_sigs or not any(sig):
            continue
        seen_nsga_sigs.add(sig)
        ev = _evaluate_days_unified(
            days=f_days,
            budget_usd=eff_budget,
            weather_forecast=weather_forecast,
            dist_lookup=dist_lookup,
            label=front_sol.get("label") or "NSGA-II Front",
        )
        nsga_evals.append(ev)

    # Keep only non-dominated evaluations on the unified 4D objective space
    if len(nsga_evals) > 1:
        nd_fronts = fast_non_dominated_sort([e["obj_vec"] for e in nsga_evals])
        if nd_fronts:
            nd_set = set(nd_fronts[0])
            nsga_nd_evals = [nsga_evals[i] for i in sorted(nd_set)]
        else:
            nsga_nd_evals = list(nsga_evals)
    else:
        nsga_nd_evals = list(nsga_evals)

    if knee_eval is None and nsga_nd_evals:
        knee_eval = nsga_nd_evals[0]

    # ---- Compute Shared-Reference Exact 4D Hypervolume across all 4 algorithms ----
    all_vecs: List[Tuple[float, float, float, float]] = [
        greedy_eval["obj_vec"],
        ortools_eval["obj_vec"],
        *[e["obj_vec"] for e in ws_evals],
        *[e["obj_vec"] for e in nsga_nd_evals],
    ]
    arr_all = np.array(all_vecs, dtype=float)
    global_mins = arr_all.min(axis=0)
    global_maxs = arr_all.max(axis=0)

    hv_greedy = compute_shared_hypervolume_4d([greedy_eval["obj_vec"]], global_mins, global_maxs)
    hv_ortools = compute_shared_hypervolume_4d([ortools_eval["obj_vec"]], global_mins, global_maxs)
    hv_ws = compute_shared_hypervolume_4d([e["obj_vec"] for e in ws_evals], global_mins, global_maxs)
    hv_nsga = compute_shared_hypervolume_4d([e["obj_vec"] for e in nsga_nd_evals], global_mins, global_maxs)

    # Select up to 24 well-spaced Pareto points (always keeping labeled representatives) for scatter visualization
    named_labels = set(rep_label_by_sig.values())
    nsga_named = [e for e in nsga_nd_evals if e["label"] in named_labels]
    nsga_extra = [e for e in nsga_nd_evals if e["label"] not in named_labels]
    nsga_extra.sort(key=lambda e: (e["total_distance_km"], -e["utility_diversity"]))
    max_extra = max(0, 24 - len(nsga_named))
    if len(nsga_extra) > max_extra and max_extra > 0:
        step = len(nsga_extra) / max_extra
        nsga_scatter_pts = nsga_named + [nsga_extra[int(i * step)] for i in range(max_extra)]
    else:
        nsga_scatter_pts = nsga_named + nsga_extra[:max_extra]

    def _pick_balanced_eval(evals: List[Dict[str, Any]]) -> Dict[str, Any]:
        if len(evals) == 1:
            return evals[0]
        # Pick feasible point closest to global utopia
        spans = np.where((global_maxs - global_mins) > 1e-9, global_maxs - global_mins, 1.0)
        return min(
            evals,
            key=lambda e: (
                0 if e["budget_feasible"] else 1,
                float(np.linalg.norm((np.array(e["obj_vec"]) - global_mins) / spans)),
            ),
        )

    ws_rep = _pick_balanced_eval(ws_evals) if ws_evals else ortools_eval
    nsga_rep = knee_eval or (_pick_balanced_eval(nsga_nd_evals) if nsga_nd_evals else ortools_eval)

    def _pack_algo_row(
        algo_id: str,
        name: str,
        short_name: str,
        is_proposed: bool,
        hv: float,
        pareto_size: int,
        rep: Dict[str, Any],
        all_pts: List[Dict[str, Any]],
        runtime_ms: float,
    ) -> Dict[str, Any]:
        return {
            "algorithm_id": algo_id,
            "name": name,
            "short_name": short_name,
            "is_proposed": is_proposed,
            "hypervolume": hv,
            "pareto_size": pareto_size,
            "utility_diversity": rep["utility_diversity"],
            "diversity_entropy": rep["diversity_entropy"],
            "total_distance_km": rep["total_distance_km"],
            "total_travel_minutes": rep["total_travel_minutes"],
            "total_cost_usd": rep["total_cost_usd"],
            "budget_feasible": rep["budget_feasible"],
            "time_window_feasible_pct": rep["time_window_feasible_pct"],
            "weather_risk": rep["weather_risk"],
            "total_pois": rep["total_pois"],
            "runtime_ms": runtime_ms,
            "pareto_points": [
                {
                    "algorithm_id": algo_id,
                    "algorithm_name": short_name,
                    "label": pt["label"],
                    "distance_km": pt["total_distance_km"],
                    "cost_usd": pt["total_cost_usd"],
                    "utility_diversity": pt["utility_diversity"],
                    "weather_risk": pt["weather_risk"],
                    "total_pois": pt["total_pois"],
                    "budget_feasible": pt["budget_feasible"],
                }
                for pt in all_pts
            ],
        }

    algorithms: List[Dict[str, Any]] = [
        _pack_algo_row(
            algo_id="greedy_nn",
            name="Greedy Nearest-Neighbor Utility",
            short_name="Greedy NN",
            is_proposed=False,
            hv=hv_greedy,
            pareto_size=1,
            rep=greedy_eval,
            all_pts=[greedy_eval],
            runtime_ms=greedy_ms,
        ),
        _pack_algo_row(
            algo_id="ortools_tsptw",
            name="Single-Objective OR-Tools TSPTW",
            short_name="OR-Tools TSPTW",
            is_proposed=False,
            hv=hv_ortools,
            pareto_size=1,
            rep=ortools_eval,
            all_pts=[ortools_eval],
            runtime_ms=ortools_ms,
        ),
        _pack_algo_row(
            algo_id="weighted_sum_ortools",
            name="Weighted-Sum OR-Tools (Multi-Weight)",
            short_name="Weighted-Sum",
            is_proposed=False,
            hv=hv_ws,
            pareto_size=len(ws_evals),
            rep=ws_rep,
            all_pts=ws_evals,
            runtime_ms=ws_ms,
        ),
        _pack_algo_row(
            algo_id="hybrid_nsga2",
            name="Hybrid NSGA-II (MO-TOPTW — Đề xuất)",
            short_name="Hybrid NSGA-II",
            is_proposed=True,
            hv=hv_nsga,
            pareto_size=len(nsga_nd_evals),
            rep=nsga_rep,
            all_pts=nsga_scatter_pts,
            runtime_ms=nsga_ms,
        ),
    ]

    # ---- 3-Scenario Adaptive Replanning Benchmark ----
    replanning_benchmark = _run_replanning_benchmark(
        base_days=nsga_res["days"],
        candidate_pois=scored_pois,
        city_center=city_center,
        weather_forecast=weather_forecast,
    )

    config_info = {
        "city": canonical_city,
        "sub_area": eff_sub_area,
        "num_days": eff_days,
        "budget_usd": eff_budget,
        "pace": eff_pace,
        "candidate_pois_count": len(scored_pois),
        "matrix_source": mat.get("source", "haversine_road"),
    }

    dist_reduction_vs_greedy_pct = (
        round(
            100.0 * (greedy_eval["total_distance_km"] - nsga_rep["total_distance_km"])
            / greedy_eval["total_distance_km"],
            1,
        )
        if greedy_eval["total_distance_km"] > 0
        else 0.0
    )
    avg_replan_latency = round(
        sum(r["replan_latency_ms"] for r in replanning_benchmark) / max(1, len(replanning_benchmark)),
        2,
    )
    avg_replan_stability = round(
        sum(r["stability_pct"] for r in replanning_benchmark) / max(1, len(replanning_benchmark)),
        1,
    )

    markdown_report = _build_markdown_report(config_info, algorithms, replanning_benchmark)

    return {
        "status": "ok",
        "config": config_info,
        "algorithms": algorithms,
        "pareto_scatter": [pt for a in algorithms for pt in a["pareto_points"]],
        "replanning_benchmark": replanning_benchmark,
        "summary_highlights": {
            "best_hypervolume_algorithm": max(algorithms, key=lambda a: a["hypervolume"])["name"],
            "nsga2_hypervolume": hv_nsga,
            "nsga2_pareto_size": algorithms[3]["pareto_size"],
            "distance_reduction_vs_greedy_pct": dist_reduction_vs_greedy_pct,
            "avg_replan_latency_ms": avg_replan_latency,
            "avg_replan_stability_pct": avg_replan_stability,
        },
        "markdown_report": markdown_report,
    }
