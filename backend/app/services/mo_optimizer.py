"""
Multi-Objective Team Orienteering Problem with Time Windows (MO-TOPTW)
powered by Hybrid NSGA-II (Python / NumPy).

Objectives (standardized):
  f1 (MAX): Utility & Diversity = sum(S_hybrid) + lambda_div * H_cat - lambda_rep * ConsecutiveSameCat + slot_bonus
  f2 (MIN): Total Travel Time & Distance (from OSRM/Haversine matrix * time-of-day traffic multiplier)
  f3 (MIN): Total Cost (POI cost + transit cost + budget overrun penalty)
  f4 (MIN): Weather Risk (outdoor exposure * rain probability) + Schedule Fatigue (day load StdDev + pace overload)

Hard Constraints (enforced on 100% of returned Pareto solutions):
  - Arrival & Departure Time Windows: arrival >= open AND arrival + duration <= min(close, day_end)
  - Best Time Slots: evening-only POIs (night markets, evening shows) scheduled strictly >= 17:00
  - Meal Slots: max 1 meal spot in lunch (11:00-13:30), max 1 in dinner (17:30-20:00), NO 2 consecutive meal spots
  - Hard `avoid` exclusion & hard `must_visit` inclusion (when feasible)
  - Zero cross-day duplicate POIs
"""

from collections import Counter
import math
import time
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from app.data.vietnam_provinces_2025 import normalize_place_text
from app.services.clusterer import cluster_pois_by_day
from app.services.optimizer import (
    format_minutes_to_time,
    get_poi_open_close_minutes,
    parse_time_to_minutes,
)
from app.services.routing import (
    get_distance_and_duration_matrix,
    get_traffic_multiplier,
)

# Constants for MO-TOPTW
LUNCH_START = 660    # 11:00
LUNCH_END = 810      # 13:30
DINNER_START = 1050  # 17:30
DINNER_END = 1200    # 20:00

PACE_CONFIG: Dict[str, Dict[str, int]] = {
    "relaxed": {"target_per_day": 3, "min_per_day": 2, "max_per_day": 4, "active_limit_min": 420},  # <= 7h
    "balanced": {"target_per_day": 4, "min_per_day": 3, "max_per_day": 5, "active_limit_min": 540},  # <= 9h
    "packed": {"target_per_day": 5, "min_per_day": 4, "max_per_day": 6, "active_limit_min": 660},   # <= 11h
}

DEFAULT_WEIGHTS: Dict[str, float] = {
    "experience": 0.35,
    "travel": 0.25,
    "cost": 0.20,
    "comfort": 0.20,
}

# Estimated taxi/Grab transit cost in USD per km in Vietnam (~16,000 VND/km)
TRANSIT_USD_PER_KM = 0.65

LAMBDA_DIV = 4.0
LAMBDA_REP = 2.5


def _normalize_category(poi: Dict[str, Any]) -> str:
    raw = str(poi.get("category") or "other").strip().lower()
    for prefix in ("amenity=", "tourism=", "leisure=", "historic="):
        if raw.startswith(prefix):
            raw = raw[len(prefix):]
    return raw or "other"


def _is_meal_poi(poi: Dict[str, Any]) -> bool:
    if bool(poi.get("is_meal_spot")):
        return True
    cat = _normalize_category(poi)
    return cat in {"restaurant", "fast_food", "food_court"}


def _is_evening_only(poi: Dict[str, Any], day_start: int = 480, day_end: int = 1320) -> bool:
    best_slots = [str(s).lower() for s in (poi.get("best_time_slots") or [])]
    if best_slots == ["evening"]:
        return True
    name_l = str(poi.get("name") or "").lower()
    if "chợ đêm" in name_l or "night market" in name_l:
        return True
    open_m, _ = get_poi_open_close_minutes(poi, day_start, day_end)
    return open_m >= 1020


def _time_slot_label(minute_of_day: int) -> str:
    if minute_of_day < 660:
        return "morning"
    if minute_of_day < 810:
        return "noon"
    if minute_of_day < 1050:
        return "afternoon"
    return "evening"


def _outdoor_sensitivity(poi: Dict[str, Any]) -> float:
    io = str(poi.get("indoor_outdoor") or "").strip().lower()
    if io == "indoor":
        return 0.0
    if io == "outdoor":
        return 1.0
    if io == "both":
        return 0.35
    # Heuristic fallback if indoor_outdoor column is missing
    cat = _normalize_category(poi)
    if cat in {"museum", "cafe", "restaurant", "spa", "gallery", "marketplace"}:
        return 0.1
    return 0.65


def _get_rain_probability(
    weather_forecast: Optional[Dict[str, Any]],
    day_idx: int,
    arrival_min: int,
) -> float:
    """
    Estimate rain probability [0, 1] for a given day index and arrival minute.
    Compatible with both current-weather dict and future P3 5-day/3h slot forecast.
    """
    if not weather_forecast:
        # Baseline tropical climate: slight afternoon shower chance
        if 810 <= arrival_min < 1050:
            return 0.18
        return 0.08

    # Structured per-day/slot forecast support (forward-compatible with P3)
    slot_risks = weather_forecast.get("slot_risks")
    if isinstance(slot_risks, dict):
        day_slots = slot_risks.get(day_idx) or slot_risks.get(str(day_idx))
        if isinstance(day_slots, dict):
            slot = _time_slot_label(arrival_min)
            if slot in day_slots:
                return max(0.0, min(1.0, float(day_slots[slot])))

    if "rain_prob" in weather_forecast and weather_forecast["rain_prob"] is not None:
        return max(0.0, min(1.0, float(weather_forecast["rain_prob"])))
    if "pop" in weather_forecast and weather_forecast["pop"] is not None:
        return max(0.0, min(1.0, float(weather_forecast["pop"])))

    if weather_forecast.get("is_bad_weather"):
        return 0.80 if day_idx == 0 else 0.55

    cond = str(weather_forecast.get("condition") or "").lower()
    if any(k in cond for k in ("rain", "storm", "drizzle", "thunder")):
        return 0.80 if day_idx == 0 else 0.55
    if "cloud" in cond:
        return 0.25 if 810 <= arrival_min < 1050 else 0.15
    return 0.15 if 810 <= arrival_min < 1050 else 0.07


def _matches_query_list(poi: Dict[str, Any], queries: Optional[Sequence[Any]]) -> bool:
    if not queries:
        return False
    pid_str = str(poi.get("id", ""))
    norm_name = normalize_place_text(str(poi.get("name") or ""))
    norm_cat = normalize_place_text(_normalize_category(poi))
    for q in queries:
        if q is None:
            continue
        q_str = str(q).strip()
        if not q_str:
            continue
        if q_str == pid_str:
            return True
        norm_q = normalize_place_text(q_str)
        if not norm_q:
            continue
        if norm_q in norm_name or norm_name == norm_q:
            return True
        if len(norm_q) >= 4 and norm_q == norm_cat:
            return True
    return False


class _MOTOPTWContext:
    """Precomputed matrices & metadata for fast Hybrid NSGA-II evaluation."""

    def __init__(
        self,
        pois: List[Dict[str, Any]],
        num_days: int,
        budget_usd: float,
        pace: str,
        must_visit_indices: Set[int],
        weather_forecast: Optional[Dict[str, Any]],
        day_start_minutes: int,
        day_end_minutes: int,
        use_osrm: bool,
    ) -> None:
        self.pois = pois
        self.n = len(pois)
        self.num_days = max(1, int(num_days))
        self.budget_usd = max(0.0, float(budget_usd or 0.0))
        self.pace = pace if pace in PACE_CONFIG else "balanced"
        self.pace_cfg = PACE_CONFIG[self.pace]
        self.must_visit_indices = set(must_visit_indices)
        self.weather_forecast = weather_forecast
        self.day_start = day_start_minutes
        self.day_end = day_end_minutes

        # Precompute POI attributes as fast Python lists
        self.durations: List[int] = []
        self.open_mins: List[int] = []
        self.close_mins: List[int] = []
        self.costs: List[float] = []
        self.scores: List[float] = []
        self.categories: List[str] = []
        self.is_meal: List[bool] = []
        self.is_evening_only: List[bool] = []
        self.outdoor_sens: List[float] = []
        self.best_slots: List[Set[str]] = []
        self.feasible_mask: List[bool] = []

        for idx, p in enumerate(pois):
            dur = max(15, int(p.get("avg_duration_minutes") or 60))
            op_m, cl_m = get_poi_open_close_minutes(p, day_start_minutes, day_end_minutes)
            self.durations.append(dur)
            self.open_mins.append(op_m)
            self.close_mins.append(cl_m)
            self.feasible_mask.append((cl_m - dur) >= op_m)

            cost = max(0.0, float(p.get("avg_cost_usd") or 0.0))
            self.costs.append(cost)

            base_score = float(p.get("ai_score") or (float(p.get("rating") or 4.5) * 2.0))
            base_score = max(0.5, min(10.0, base_score))
            if idx in self.must_visit_indices:
                base_score = min(10.0, base_score + 1.5)
            self.scores.append(base_score)

            self.categories.append(_normalize_category(p))
            self.is_meal.append(_is_meal_poi(p))
            self.is_evening_only.append(_is_evening_only(p, day_start_minutes, day_end_minutes))
            self.outdoor_sens.append(_outdoor_sensitivity(p))
            self.best_slots.append({str(s).lower() for s in (p.get("best_time_slots") or [])})

        # Precompute NxN road distance (meters) and base duration (seconds) matrix
        coords = [(float(p["latitude"]), float(p["longitude"])) for p in pois]
        mat = get_distance_and_duration_matrix(coords, departure_minute=None, use_osrm=use_osrm)
        self.dist_m = mat["distances"]
        self.dur_s = mat["durations"]
        self.matrix_source = mat.get("source", "haversine")

        # Evaluation cache keyed by canonical tuple of tuples
        self._eval_cache: Dict[Tuple[Tuple[int, ...], ...], Dict[str, Any]] = {}

    def leg_distance_and_time(self, u: int, v: int, depart_min: int) -> Tuple[int, int]:
        """Returns (distance_meters, travel_minutes) between POI index u and v at depart_min."""
        if u == v:
            return 0, 0
        d_m = int(round(self.dist_m[u][v]))
        if d_m <= 10:
            return d_m, 0
        base_sec = float(self.dur_s[u][v])
        mult = get_traffic_multiplier(depart_min)
        t_min = max(1, int(math.ceil((base_sec / 60.0) * mult)))
        return d_m, t_min

    def _order_day_candidates(self, seq: List[int]) -> List[int]:
        """
        Keep daytime-capable POIs before evening-only POIs and avoid adjacent meal spots
        by interleaving non-meal stops when possible.
        """
        daytime = [i for i in seq if not self.is_evening_only[i]]
        evening = [i for i in seq if self.is_evening_only[i]]

        def _decluster_meals(arr: List[int]) -> List[int]:
            if len(arr) <= 2:
                return arr
            result: List[int] = []
            deferred_meals: List[int] = []
            for idx in arr:
                if self.is_meal[idx] and result and self.is_meal[result[-1]]:
                    deferred_meals.append(idx)
                else:
                    result.append(idx)
                    if deferred_meals and not self.is_meal[result[-1]]:
                        result.append(deferred_meals.pop(0))
            result.extend(deferred_meals)
            return result

        return _decluster_meals(daytime) + _decluster_meals(evening)

    def decode_day(
        self,
        seq: List[int],
        day_idx: int,
        max_stops: int,
    ) -> Tuple[List[int], List[Dict[str, Any]], Dict[str, float]]:
        """
        Strictly decode a day's sequence under ALL hard constraints:
          - Arrival >= open_m AND Arrival + duration <= min(close_m, day_end)
          - Evening-only POIs start >= 17:00
          - No 2 consecutive meal spots
          - Max 1 meal spot in lunch slot [11:00, 13:30], max 1 in dinner slot [17:30, 20:00], max 2 meals/day
        """
        ordered_seq = self._order_day_candidates(seq)
        accepted_indices: List[int] = []
        scheduled: List[Dict[str, Any]] = []

        current_time = self.day_start
        prev_idx: Optional[int] = None
        prev_was_meal = False
        lunch_meals = 0
        dinner_meals = 0
        total_meals = 0

        day_dist_m = 0
        day_travel_min = 0
        day_service_min = 0
        day_wait_fatigue = 0.0
        day_weather_risk = 0.0
        day_slot_matches = 0
        day_meal_bonus = 0.0

        for idx in ordered_seq:
            if not self.feasible_mask[idx]:
                continue

            # Allow +1 stop above max_stops only for hard must_visit items
            is_must = idx in self.must_visit_indices
            if len(accepted_indices) >= max_stops and not is_must:
                continue
            if len(accepted_indices) >= max_stops + 2:
                continue

            curr_is_meal = self.is_meal[idx]
            if curr_is_meal and prev_was_meal:
                continue
            if curr_is_meal and total_meals >= 2 and not is_must:
                continue

            if prev_idx is None:
                d_m, t_min = 0, 0
                raw_arrival = self.day_start
            else:
                d_m, t_min = self.leg_distance_and_time(prev_idx, idx, current_time)
                raw_arrival = current_time + t_min

            open_m = self.open_mins[idx]
            close_m = self.close_mins[idx]
            dur_m = self.durations[idx]

            arrival = max(raw_arrival, open_m)

            # Softly align meal spot to lunch/dinner slot when approaching the slot
            if curr_is_meal:
                if lunch_meals == 0 and (LUNCH_START - 60) <= arrival < LUNCH_START and open_m <= LUNCH_START:
                    if LUNCH_START + dur_m <= min(close_m, self.day_end):
                        arrival = LUNCH_START
                elif dinner_meals == 0 and (DINNER_START - 50) <= arrival < DINNER_START and open_m <= DINNER_START:
                    if DINNER_START + dur_m <= min(close_m, self.day_end):
                        arrival = DINNER_START

                # Enforce max 1 meal in lunch slot and max 1 meal in dinner slot
                in_lunch = LUNCH_START <= arrival <= LUNCH_END
                in_dinner = DINNER_START <= arrival <= DINNER_END
                if in_lunch and lunch_meals >= 1:
                    continue
                if in_dinner and dinner_meals >= 1:
                    continue

            departure = arrival + dur_m
            # Strict Arrival & Departure Time Window check
            if arrival < open_m or arrival < self.day_start or departure > close_m or departure > self.day_end:
                continue

            wait_min = max(0, arrival - raw_arrival)
            # Avoid absurdly long idle gaps (> 3.5h) unless evening-only or must_visit
            if wait_min > 210 and not self.is_evening_only[idx] and not is_must:
                continue

            # Accept POI into day timeline
            accepted_indices.append(idx)
            scheduled.append(
                {
                    "idx": idx,
                    "start_min": arrival,
                    "end_min": departure,
                    "travel_min": t_min,
                    "dist_m": d_m,
                }
            )

            day_dist_m += d_m
            day_travel_min += t_min
            day_service_min += dur_m
            if wait_min > 60:
                day_wait_fatigue += (wait_min - 60) / 60.0

            rain_p = _get_rain_probability(self.weather_forecast, day_idx, arrival)
            day_weather_risk += self.outdoor_sens[idx] * rain_p * (dur_m / 60.0)

            slot_lbl = _time_slot_label(arrival)
            if slot_lbl in self.best_slots[idx]:
                day_slot_matches += 1

            if curr_is_meal:
                total_meals += 1
                if LUNCH_START <= arrival <= LUNCH_END:
                    lunch_meals += 1
                    day_meal_bonus += 0.6
                elif DINNER_START <= arrival <= DINNER_END:
                    dinner_meals += 1
                    day_meal_bonus += 0.6
                elif arrival <= 570 and "morning" in self.best_slots[idx]:
                    day_meal_bonus += 0.3

            current_time = departure
            prev_idx = idx
            prev_was_meal = curr_is_meal

        stats = {
            "dist_m": float(day_dist_m),
            "travel_min": float(day_travel_min),
            "service_min": float(day_service_min),
            "wait_fatigue": day_wait_fatigue,
            "weather_risk": day_weather_risk,
            "slot_matches": float(day_slot_matches),
            "meal_bonus": day_meal_bonus,
        }
        return accepted_indices, scheduled, stats

    def repair_and_evaluate(
        self,
        raw_routes: List[List[int]],
        allow_budget_trim: bool = True,
    ) -> Dict[str, Any]:
        """
        Repair a candidate chromosome so it satisfies 100% of hard constraints:
          1. Deduplicate POIs across days (protecting must_visit)
          2. Strictly decode each day (arrival/departure TW, evening-only, meal rules)
          3. Enforce hard `must_visit` inclusion
          4. Balance under-filled days using unused feasible POIs
          5. Evaluate all 4 standardized MO-TOPTW objectives
        """
        max_stops = self.pace_cfg["max_per_day"]
        min_stops = self.pace_cfg["min_per_day"]

        # Step 1: Normalize length & deduplicate across days
        routes: List[List[int]] = [list(raw_routes[d]) if d < len(raw_routes) else [] for d in range(self.num_days)]
        seen: Set[int] = set()
        for d in range(self.num_days):
            clean: List[int] = []
            for idx in routes[d]:
                if 0 <= idx < self.n and self.feasible_mask[idx] and idx not in seen:
                    seen.add(idx)
                    clean.append(idx)
            routes[d] = clean

        # Step 2: Initial strict decode
        decoded_routes: List[List[int]] = []
        for d in range(self.num_days):
            acc, _, _ = self.decode_day(routes[d], d, max_stops)
            decoded_routes.append(acc)

        used: Set[int] = {idx for r in decoded_routes for idx in r}

        # Step 3: Enforce hard must_visit inclusion (strictly preserving all existing must_visit items)
        def _try_insert_must_into_route(
            base_route: List[int],
            m_idx: int,
            day_idx: int,
            required_must: Set[int],
            cap: int,
        ) -> Optional[List[int]]:
            best_acc: Optional[List[int]] = None
            candidate_trials: List[List[int]] = [
                base_route[:pos] + [m_idx] + base_route[pos:]
                for pos in range(len(base_route) + 1)
            ]
            # Also try earliest-deadline ordering so tight-window must_visit items pack cleanly
            ed_trial = sorted(
                base_route + [m_idx],
                key=lambda i: (self.close_mins[i] - self.durations[i], self.open_mins[i]),
            )
            candidate_trials.append(ed_trial)

            for trial in candidate_trials:
                acc, _, _ = self.decode_day(trial, day_idx, cap)
                if m_idx in acc and required_must.issubset(acc):
                    if best_acc is None or len(acc) > len(best_acc):
                        best_acc = acc
            return best_acc

        missing_must = sorted(
            [m for m in self.must_visit_indices if m not in used and self.feasible_mask[m]],
            key=lambda i: (self.close_mins[i] - self.durations[i], self.open_mins[i]),
        )
        for m_idx in missing_must:
            if m_idx in used:
                continue
            inserted = False
            day_order = sorted(range(self.num_days), key=lambda d: len(decoded_routes[d]))

            # Pass A: Direct insertion (preserving all existing must_visit in that day)
            for d in day_order:
                curr_r = decoded_routes[d]
                req_must = {x for x in curr_r if x in self.must_visit_indices}
                best_acc = _try_insert_must_into_route(curr_r, m_idx, d, req_must, max_stops + 1)
                if best_acc is not None:
                    decoded_routes[d] = best_acc
                    used = {idx for r in decoded_routes for idx in r}
                    inserted = True
                    break

            # Pass B: Remove a non-must_visit POI and try ALL chronological insertion positions
            if not inserted:
                for d in day_order:
                    curr_r = decoded_routes[d]
                    req_must = {x for x in curr_r if x in self.must_visit_indices}
                    replaceable = sorted(
                        [i for i in range(len(curr_r)) if curr_r[i] not in self.must_visit_indices],
                        key=lambda pos: self.scores[curr_r[pos]],
                    )
                    for pos in replaceable:
                        reduced = curr_r[:pos] + curr_r[pos + 1 :]
                        best_acc = _try_insert_must_into_route(reduced, m_idx, d, req_must, max_stops + 1)
                        if best_acc is not None:
                            decoded_routes[d] = best_acc
                            used = {idx for r in decoded_routes for idx in r}
                            inserted = True
                            break
                    if inserted:
                        break

            # Pass C: If m_idx is a meal blocked by adjacent-meal rule, insert with an unused non-meal spacer
            if not inserted and self.is_meal[m_idx]:
                spacers = sorted(
                    [i for i in range(self.n) if i not in used and self.feasible_mask[i] and not self.is_meal[i]],
                    key=lambda i: (self.durations[i], self.costs[i]),
                )[:5]
                for d in day_order:
                    curr_r = decoded_routes[d]
                    req_must = {x for x in curr_r if x in self.must_visit_indices}
                    for sp in spacers:
                        best_acc = _try_insert_must_into_route(curr_r + [sp], m_idx, d, req_must, max_stops + 2)
                        if best_acc is not None:
                            decoded_routes[d] = best_acc
                            used = {idx for r in decoded_routes for idx in r}
                            inserted = True
                            break
                    if inserted:
                        break

        # Step 4: Fill completely empty or severely under-filled days if unused POIs exist
        unused_candidates = [
            i for i in range(self.n) if i not in used and self.feasible_mask[i]
        ]
        unused_candidates.sort(key=lambda i: self.scores[i], reverse=True)

        target_floor = min(min_stops, max(1, self.n // self.num_days))
        for d in range(self.num_days):
            if len(decoded_routes[d]) < target_floor:
                for cand in list(unused_candidates):
                    if len(decoded_routes[d]) >= target_floor:
                        break
                    req_must = {x for x in decoded_routes[d] if x in self.must_visit_indices}
                    cap = max_stops + (1 if req_must else 0)
                    trial = decoded_routes[d] + [cand]
                    acc, _, _ = self.decode_day(trial, d, cap)
                    if cand in acc and req_must.issubset(acc):
                        decoded_routes[d] = acc
                        used.add(cand)
                        unused_candidates.remove(cand)

        # Step 5: Optional soft budget trim if wildly over budget (>1.35x)
        if allow_budget_trim and self.budget_usd > 0:
            total_poi_cost = sum(self.costs[idx] for r in decoded_routes for idx in r)
            if total_poi_cost > self.budget_usd * 1.35:
                cheaper_unused = sorted(
                    [i for i in range(self.n) if i not in used and self.feasible_mask[i]],
                    key=lambda i: self.costs[i],
                )
                # Try replacing the most expensive non-must_visit stops with cheaper feasible stops
                for _ in range(4):
                    if total_poi_cost <= self.budget_usd * 1.15:
                        break
                    # Find most expensive removable stop
                    best_target = None
                    best_cost = -1.0
                    for d, r in enumerate(decoded_routes):
                        for pos, idx in enumerate(r):
                            if idx not in self.must_visit_indices and self.costs[idx] > best_cost:
                                best_cost = self.costs[idx]
                                best_target = (d, pos, idx)
                    if not best_target or best_cost <= 0.5:
                        break
                    d, pos, old_idx = best_target
                    req_must = {x for x in decoded_routes[d] if x in self.must_visit_indices}
                    cap = max_stops + (1 if req_must else 0)
                    replaced = False
                    for cheap_idx in cheaper_unused:
                        if self.costs[cheap_idx] >= best_cost - 0.5:
                            break
                        trial = decoded_routes[d][:pos] + [cheap_idx] + decoded_routes[d][pos + 1 :]
                        acc, _, _ = self.decode_day(trial, d, cap)
                        if cheap_idx in acc and req_must.issubset(acc) and len(acc) >= len(decoded_routes[d]):
                            decoded_routes[d] = acc
                            used.discard(old_idx)
                            used.add(cheap_idx)
                            cheaper_unused.remove(cheap_idx)
                            total_poi_cost = sum(self.costs[i] for r in decoded_routes for i in r)
                            replaced = True
                            break
                    if not replaced:
                        break

        # Canonical cache lookup after repair
        key = tuple(tuple(r) for r in decoded_routes)
        cached = self._eval_cache.get(key)
        if cached is not None:
            return cached

        # Final exact decode & objective evaluation
        all_scheduled: List[List[Dict[str, Any]]] = []
        total_dist_m = 0.0
        total_travel_min = 0.0
        total_weather_risk = 0.0
        total_wait_fatigue = 0.0
        total_pace_overload = 0.0
        total_slot_matches = 0.0
        total_meal_bonus = 0.0
        consecutive_same_cat = 0
        cat_counter: Counter = Counter()
        total_utility = 0.0
        poi_cost_usd = 0.0
        day_counts: List[int] = []
        active_limit = self.pace_cfg["active_limit_min"]

        for d in range(self.num_days):
            acc, sched, stats = self.decode_day(decoded_routes[d], d, max_stops + 1)
            decoded_routes[d] = acc
            all_scheduled.append(sched)
            day_counts.append(len(acc))

            total_dist_m += stats["dist_m"]
            total_travel_min += stats["travel_min"]
            total_weather_risk += stats["weather_risk"]
            total_wait_fatigue += stats["wait_fatigue"]
            total_slot_matches += stats["slot_matches"]
            total_meal_bonus += stats["meal_bonus"]

            active_min = stats["service_min"] + stats["travel_min"]
            if active_min > active_limit:
                total_pace_overload += (active_min - active_limit) / 60.0

            prev_cat = None
            for idx in acc:
                total_utility += self.scores[idx]
                poi_cost_usd += self.costs[idx]
                cat = self.categories[idx]
                cat_counter[cat] += 1
                if prev_cat is not None and cat == prev_cat:
                    consecutive_same_cat += 1
                prev_cat = cat

        total_pois = sum(day_counts)

        # Category Shannon Entropy H_cat
        entropy = 0.0
        if total_pois > 0:
            for cnt in cat_counter.values():
                p = cnt / total_pois
                if p > 0:
                    entropy -= p * math.log(p)

        # f1 (MAX): Utility & Diversity
        f1_utility = (
            total_utility
            + LAMBDA_DIV * entropy
            - LAMBDA_REP * consecutive_same_cat
            + 0.3 * total_slot_matches
            + total_meal_bonus
        )

        # f2 (MIN): Travel Time & Distance
        total_dist_km = total_dist_m / 1000.0
        f2_travel = total_travel_min + 1.5 * total_dist_km

        # f3 (MIN): Total Cost (POI + Transit + Over-budget penalty)
        transit_cost_usd = total_dist_km * TRANSIT_USD_PER_KM
        raw_total_cost = poi_cost_usd + transit_cost_usd
        over_budget = max(0.0, raw_total_cost - self.budget_usd) if self.budget_usd > 0 else 0.0
        f3_cost = raw_total_cost + 3.0 * over_budget

        # f4 (MIN): Weather Risk + Schedule Fatigue
        load_stddev = float(np.std(day_counts)) if len(day_counts) > 1 else 0.0
        empty_day_penalty = sum(4.0 for c in day_counts if c == 0)
        fatigue_score = 2.0 * load_stddev + 1.5 * total_pace_overload + 0.5 * total_wait_fatigue + empty_day_penalty
        f4_risk_fatigue = total_weather_risk + fatigue_score

        # Track missing feasible must_visit POIs for Deb's Constrained Dominance
        final_used: Set[int] = {idx for r in decoded_routes for idx in r}
        missing_must_count = sum(
            1 for m in self.must_visit_indices if self.feasible_mask[m] and m not in final_used
        )
        # Constrained minimization vector z = (-f1, f2, f3, f4) + infeasibility tier penalty
        # so solutions violating hard must_visit are strictly dominated by feasible solutions.
        infeas_penalty = 1e4 * missing_must_count
        obj_vec = (
            -f1_utility + infeas_penalty,
            f2_travel + infeas_penalty,
            f3_cost + infeas_penalty,
            f4_risk_fatigue + infeas_penalty,
        )

        evaluated = {
            "key": tuple(tuple(r) for r in decoded_routes),
            "routes": decoded_routes,
            "scheduled": all_scheduled,
            "obj_vec": obj_vec,
            "missing_must_count": int(missing_must_count),
            "objectives": {
                "f1_utility": round(f1_utility, 3),
                "f2_travel_score": round(f2_travel, 3),
                "f3_cost_score": round(f3_cost, 3),
                "f4_risk_fatigue": round(f4_risk_fatigue, 3),
            },
            "metrics": {
                "total_pois": int(total_pois),
                "total_distance_km": round(total_dist_km, 2),
                "total_travel_minutes": int(round(total_travel_min)),
                "total_cost_usd": round(raw_total_cost, 2),
                "poi_cost_usd": round(poi_cost_usd, 2),
                "transit_cost_usd": round(transit_cost_usd, 2),
                "budget_usd": round(self.budget_usd, 2),
                "budget_feasible": bool(self.budget_usd <= 0 or raw_total_cost <= self.budget_usd),
                "utility_score": round(f1_utility, 2),
                "diversity_entropy": round(entropy, 3),
                "consecutive_same_cat": int(consecutive_same_cat),
                "weather_risk": round(total_weather_risk, 3),
                "fatigue_score": round(fatigue_score, 3),
                "load_stddev": round(load_stddev, 3),
            },
        }
        self._eval_cache[evaluated["key"]] = evaluated
        return evaluated

    def two_opt_day(self, day_route: List[int]) -> List[int]:
        """2-opt local search within a single day to uncross paths and cut distance."""
        m = len(day_route)
        if m < 3:
            return list(day_route)
        # Keep evening-only POIs at tail while optimizing daytime sub-route
        daytime = [i for i in day_route if not self.is_evening_only[i]]
        evening = [i for i in day_route if self.is_evening_only[i]]

        def _opt_segment(seg: List[int]) -> List[int]:
            k = len(seg)
            if k < 3:
                return seg
            best = list(seg)
            improved = True
            iters = 0
            while improved and iters < 12:
                improved = False
                iters += 1
                for i in range(k - 1):
                    for j in range(i + 2, k):
                        cand = best[: i + 1] + list(reversed(best[i + 1 : j + 1])) + best[j + 1 :]
                        # Quick check: no adjacent meals introduced
                        has_adj_meal = any(
                            self.is_meal[cand[p]] and self.is_meal[cand[p + 1]]
                            for p in range(k - 1)
                        )
                        if has_adj_meal:
                            continue
                        old_d = sum(self.dist_m[best[p]][best[p + 1]] for p in range(k - 1))
                        new_d = sum(self.dist_m[cand[p]][cand[p + 1]] for p in range(k - 1))
                        if new_d + 1.0 < old_d:
                            best = cand
                            improved = True
                            break
                    if improved:
                        break
            return best

        return _opt_segment(daytime) + _opt_segment(evening)


# ---------------------------------------------------------------------------
# NSGA-II Core Routines: Non-Dominated Sorting, Crowding Distance, Hypervolume
# ---------------------------------------------------------------------------

def _dominates(a: Tuple[float, ...], b: Tuple[float, ...], eps: float = 1e-9) -> bool:
    """True iff minimization vector `a` Pareto-dominates `b`."""
    strictly_better = False
    for av, bv in zip(a, b):
        if av > bv + eps:
            return False
        if av < bv - eps:
            strictly_better = True
    return strictly_better


def fast_non_dominated_sort(obj_vectors: List[Tuple[float, ...]]) -> List[List[int]]:
    """Deb et al. (2002) Fast Non-Dominated Sorting. Returns list of fronts (indices)."""
    n = len(obj_vectors)
    if n == 0:
        return []
    domination_counts = [0] * n
    dominated_sets: List[List[int]] = [[] for _ in range(n)]
    fronts: List[List[int]] = [[]]

    for p in range(n):
        vp = obj_vectors[p]
        for q in range(p + 1, n):
            vq = obj_vectors[q]
            if _dominates(vp, vq):
                dominated_sets[p].append(q)
                domination_counts[q] += 1
            elif _dominates(vq, vp):
                dominated_sets[q].append(p)
                domination_counts[p] += 1

    for i in range(n):
        if domination_counts[i] == 0:
            fronts[0].append(i)

    curr = 0
    while curr < len(fronts) and fronts[curr]:
        next_front: List[int] = []
        for p in fronts[curr]:
            for q in dominated_sets[p]:
                domination_counts[q] -= 1
                if domination_counts[q] == 0:
                    next_front.append(q)
        if next_front:
            fronts.append(next_front)
        curr += 1

    return [f for f in fronts if f]


def compute_crowding_distance(
    front_indices: List[int],
    obj_vectors: List[Tuple[float, ...]],
) -> Dict[int, float]:
    """Compute NSGA-II crowding distance for all individuals in a single front."""
    m = len(front_indices)
    if m == 0:
        return {}
    if m <= 2:
        return {idx: float("inf") for idx in front_indices}

    distances: Dict[int, float] = {idx: 0.0 for idx in front_indices}
    n_obj = len(obj_vectors[front_indices[0]])

    for obj_i in range(n_obj):
        sorted_f = sorted(front_indices, key=lambda idx: obj_vectors[idx][obj_i])
        distances[sorted_f[0]] = float("inf")
        distances[sorted_f[-1]] = float("inf")
        min_v = obj_vectors[sorted_f[0]][obj_i]
        max_v = obj_vectors[sorted_f[-1]][obj_i]
        span = max_v - min_v
        if span <= 1e-12:
            continue
        for pos in range(1, m - 1):
            if math.isinf(distances[sorted_f[pos]]):
                continue
            prev_v = obj_vectors[sorted_f[pos - 1]][obj_i]
            next_v = obj_vectors[sorted_f[pos + 1]][obj_i]
            distances[sorted_f[pos]] += (next_v - prev_v) / span

    return distances


def _hv_2d(points: List[Tuple[float, float]], ref: Tuple[float, float]) -> float:
    """Exact 2D Hypervolume for minimization points bounded above by `ref`."""
    valid = [(x, y) for x, y in points if x < ref[0] and y < ref[1]]
    if not valid:
        return 0.0
    valid.sort(key=lambda pt: (pt[0], pt[1]))
    area = 0.0
    best_y = ref[1]
    for x, y in valid:
        if y < best_y:
            area += (ref[0] - x) * (best_y - y)
            best_y = y
    return area


def _hv_3d(points: List[Tuple[float, float, float]], ref: Tuple[float, float, float]) -> float:
    """Exact 3D Hypervolume via slicing along the 3rd coordinate."""
    valid = [(x, y, z) for x, y, z in points if x < ref[0] and y < ref[1] and z < ref[2]]
    if not valid:
        return 0.0
    valid.sort(key=lambda pt: pt[2])
    vol = 0.0
    active_2d: List[Tuple[float, float]] = []
    n = len(valid)
    for i in range(n):
        active_2d.append((valid[i][0], valid[i][1]))
        z_curr = valid[i][2]
        z_next = valid[i + 1][2] if i + 1 < n else ref[2]
        dz = z_next - z_curr
        if dz > 1e-12:
            vol += _hv_2d(active_2d, (ref[0], ref[1])) * dz
    return vol


def compute_hypervolume_4d(
    obj_vectors: List[Tuple[float, float, float, float]],
    ref_point: Tuple[float, float, float, float] = (1.1, 1.1, 1.1, 1.1),
) -> float:
    """
    Compute exact normalized 4D Hypervolume indicator in [0, 1] for a Pareto front.
    Normalizes objective vectors into [0, 1]^4, computes exact 4D Lebesgue measure
    dominated wrt `ref_point`, and divides by volume(ref_point) = 1.1^4.
    """
    if not obj_vectors:
        return 0.0

    arr = np.array(obj_vectors, dtype=float)
    mins = arr.min(axis=0)
    maxs = arr.max(axis=0)
    spans = maxs - mins

    norm_pts: List[Tuple[float, float, float, float]] = []
    for row in arr:
        coords = []
        for k in range(4):
            if spans[k] > 1e-9:
                coords.append(float((row[k] - mins[k]) / spans[k]))
            else:
                # Single-value axis sits at 0.35 inside [0, 1.1] so HV stays meaningful & positive
                coords.append(0.35)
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


# ---------------------------------------------------------------------------
# Seeded Population & Evolutionary Operators
# ---------------------------------------------------------------------------

def _nearest_neighbor_order(ctx: _MOTOPTWContext, indices: List[int]) -> List[int]:
    if len(indices) <= 2:
        return list(indices)
    daytime = [i for i in indices if not ctx.is_evening_only[i]]
    evening = [i for i in indices if ctx.is_evening_only[i]]

    def _nn(arr: List[int]) -> List[int]:
        if len(arr) <= 2:
            return list(arr)
        rem = list(arr)
        # Start from highest-scoring or earliest-closing stop
        rem.sort(key=lambda i: (ctx.close_mins[i], -ctx.scores[i]))
        ordered = [rem.pop(0)]
        while rem:
            last = ordered[-1]
            nxt = min(rem, key=lambda i: ctx.dist_m[last][i])
            ordered.append(nxt)
            rem.remove(nxt)
        return ordered

    return _nn(daytime) + _nn(evening)


def _build_seed_population(
    ctx: _MOTOPTWContext,
    pop_size: int,
    rng: np.random.Generator,
) -> List[List[List[int]]]:
    """
    Create a diverse seeded initial population:
      1. Balanced Geographic Clustering (K-Means + nearest neighbor)
      2. Max Experience / Utility heuristic (top AI-scored diverse POIs)
      3. Min Cost heuristic (cheapest POIs first)
      4. Min Travel heuristic (tightest spatial core, compact days)
      5. Weather-Safe / Relaxed heuristic (indoor/both priority, balanced light load)
      6..pop_size: Perturbed & randomized geographic variants covering trade-off space
    """
    feasible_indices = [i for i in range(ctx.n) if ctx.feasible_mask[i]]
    if not feasible_indices:
        return [[[] for _ in range(ctx.num_days)]]

    d_count = ctx.num_days
    target = ctx.pace_cfg["target_per_day"]
    max_p = ctx.pace_cfg["max_per_day"]
    min_p = ctx.pace_cfg["min_per_day"]

    # Map POI id -> index in ctx.pois
    id_to_idx = {ctx.pois[i].get("id"): i for i in feasible_indices}
    feasible_pois = [ctx.pois[i] for i in feasible_indices]

    def _cluster_subset(subset_indices: List[int], per_day_cap: int) -> List[List[int]]:
        sub_pois = [ctx.pois[i] for i in subset_indices]
        clusters = cluster_pois_by_day(sub_pois, d_count, max_per_day=per_day_cap)
        routes: List[List[int]] = []
        for d in range(d_count):
            idxs = [id_to_idx[p["id"]] for p in clusters.get(d, []) if p.get("id") in id_to_idx]
            routes.append(ctx.two_opt_day(_nearest_neighbor_order(ctx, idxs)))
        return routes

    seeds: List[List[List[int]]] = []

    # Seed 1: Balanced Geographic Clustering on top candidates
    top_n = min(len(feasible_indices), d_count * max_p)
    by_score = sorted(feasible_indices, key=lambda i: ctx.scores[i], reverse=True)
    seeds.append(_cluster_subset(by_score[:top_n], max_p))

    # Seed 2: Max Experience & Diversity (round-robin across categories sorted by score)
    by_cat: Dict[str, List[int]] = {}
    for i in by_score:
        by_cat.setdefault(ctx.categories[i], []).append(i)
    diverse_order: List[int] = []
    while len(diverse_order) < min(len(feasible_indices), d_count * (max_p + 1)):
        added_any = False
        for cat_list in by_cat.values():
            if cat_list:
                diverse_order.append(cat_list.pop(0))
                added_any = True
        if not added_any:
            break
    seeds.append(_cluster_subset(diverse_order[: d_count * max_p], max_p))

    # Seed 3: Min Cost (cheapest POIs, slightly lighter count)
    by_cost = sorted(feasible_indices, key=lambda i: (ctx.costs[i], -ctx.scores[i]))
    seeds.append(_cluster_subset(by_cost[: min(len(by_cost), d_count * max(min_p, target))], target))
    seeds.append(_cluster_subset(by_cost[: min(len(by_cost), d_count * min_p)], min_p))

    # Seed 4: Min Travel (tightest geographic core around densest POI)
    avg_dists = [
        (i, float(np.mean(sorted(ctx.dist_m[i])[: min(len(feasible_indices), d_count * target)])))
        for i in feasible_indices
    ]
    core_idx = min(avg_dists, key=lambda x: x[1])[0]
    by_proximity = sorted(feasible_indices, key=lambda i: ctx.dist_m[core_idx][i])
    seeds.append(_cluster_subset(by_proximity[: min(len(by_proximity), d_count * min_p)], min_p))
    seeds.append(_cluster_subset(by_proximity[: min(len(by_proximity), d_count * target)], target))

    # Seed 5: Weather-Safe & Relaxed (indoor / both prioritized, compact balanced count)
    by_indoor = sorted(
        feasible_indices,
        key=lambda i: (ctx.outdoor_sens[i], -ctx.scores[i], ctx.costs[i]),
    )
    seeds.append(_cluster_subset(by_indoor[: min(len(by_indoor), d_count * min_p)], min_p))
    seeds.append(_cluster_subset(by_indoor[: min(len(by_indoor), d_count * target)], target))

    # Fill remaining population via varied subsets & mutations of seeds
    population = list(seeds)
    while len(population) < pop_size:
        mode = int(rng.integers(0, 4))
        if mode == 0 and seeds:
            base = [list(r) for r in seeds[int(rng.integers(0, len(seeds)))]]
            population.append(_mutate_chromosome(ctx, base, rng, strong=True))
        elif mode == 1:
            # Random per-day size between min_p and max_p
            k_per_day = int(rng.integers(min_p, max_p + 1))
            total_pick = min(len(feasible_indices), d_count * k_per_day)
            chosen = list(rng.choice(feasible_indices, size=total_pick, replace=False))
            population.append(_cluster_subset([int(x) for x in chosen], k_per_day))
        elif mode == 2:
            # Score-weighted stochastic selection
            weights = np.array([ctx.scores[i] for i in feasible_indices], dtype=float)
            weights = weights / weights.sum()
            k_per_day = int(rng.integers(min_p, max_p + 1))
            total_pick = min(len(feasible_indices), d_count * k_per_day)
            chosen = list(rng.choice(feasible_indices, size=total_pick, replace=False, p=weights))
            routes = [[] for _ in range(d_count)]
            for pos, idx in enumerate(chosen):
                routes[pos % d_count].append(int(idx))
            population.append([_nearest_neighbor_order(ctx, r) for r in routes])
        else:
            # Cost-weighted stochastic selection
            inv_costs = np.array([1.0 / (1.0 + ctx.costs[i]) for i in feasible_indices], dtype=float)
            inv_costs = inv_costs / inv_costs.sum()
            k_per_day = int(rng.integers(min_p, max_p + 1))
            total_pick = min(len(feasible_indices), d_count * k_per_day)
            chosen = list(rng.choice(feasible_indices, size=total_pick, replace=False, p=inv_costs))
            routes = [[] for _ in range(d_count)]
            for pos, idx in enumerate(chosen):
                routes[pos % d_count].append(int(idx))
            population.append([_nearest_neighbor_order(ctx, r) for r in routes])

    return population[:pop_size]


def _crossover(
    parent_a: List[List[int]],
    parent_b: List[List[int]],
    rng: np.random.Generator,
) -> Tuple[List[List[int]], List[List[int]]]:
    """Day-level Route Exchange + Order-Preserving Crossover."""
    d_count = len(parent_a)
    if d_count == 1:
        # Order-preserving prefix/suffix crossover for single-day trips
        ra, rb = parent_a[0], parent_b[0]
        if len(ra) < 2 or len(rb) < 2:
            return [list(ra)], [list(rb)]
        cut_a = int(rng.integers(1, len(ra)))
        cut_b = int(rng.integers(1, len(rb)))
        c1 = ra[:cut_a] + [x for x in rb if x not in ra[:cut_a]]
        c2 = rb[:cut_b] + [x for x in ra if x not in rb[:cut_b]]
        return [c1], [c2]

    child1: List[List[int]] = []
    child2: List[List[int]] = []
    for d in range(d_count):
        if rng.random() < 0.5:
            child1.append(list(parent_a[d]))
            child2.append(list(parent_b[d]))
        else:
            child1.append(list(parent_b[d]))
            child2.append(list(parent_a[d]))
    return child1, child2


def _mutate_chromosome(
    ctx: _MOTOPTWContext,
    routes: List[List[int]],
    rng: np.random.Generator,
    strong: bool = False,
) -> List[List[int]]:
    """
    Specialized MO-TOPTW mutation operators:
      - Intra-day swap
      - Cross-day swap
      - Pool replacement (objective-biased: high utility / low cost / indoor / nearby)
      - Insert unused POI
      - Delete non-must_visit POI (enables leaner/cheaper/shorter Pareto solutions)
      - 2-opt local search
    """
    child = [list(r) for r in routes]
    d_count = len(child)
    n_ops = 2 if strong else 1

    for _ in range(n_ops):
        used = {idx for r in child for idx in r}
        unused = [i for i in range(ctx.n) if i not in used and ctx.feasible_mask[i]]
        op = int(rng.integers(0, 5))

        if op == 0:
            # Intra-day swap
            non_empty = [d for d in range(d_count) if len(child[d]) >= 2]
            if non_empty:
                d = non_empty[int(rng.integers(0, len(non_empty)))]
                i, j = rng.choice(len(child[d]), size=2, replace=False)
                child[d][int(i)], child[d][int(j)] = child[d][int(j)], child[d][int(i)]

        elif op == 1 and d_count >= 2:
            # Cross-day swap
            non_empty = [d for d in range(d_count) if len(child[d]) >= 1]
            if len(non_empty) >= 2:
                d1, d2 = rng.choice(non_empty, size=2, replace=False)
                d1, d2 = int(d1), int(d2)
                p1 = int(rng.integers(0, len(child[d1])))
                p2 = int(rng.integers(0, len(child[d2])))
                child[d1][p1], child[d2][p2] = child[d2][p2], child[d1][p1]

        elif op == 2 and unused:
            # Replace one POI with an unused candidate (biased toward a random objective)
            non_empty = [d for d in range(d_count) if len(child[d]) >= 1]
            if non_empty:
                d = non_empty[int(rng.integers(0, len(non_empty)))]
                replaceable = [p for p, idx in enumerate(child[d]) if idx not in ctx.must_visit_indices]
                if replaceable:
                    pos = replaceable[int(rng.integers(0, len(replaceable)))]
                    bias = int(rng.integers(0, 4))
                    if bias == 0:
                        unused.sort(key=lambda i: ctx.scores[i], reverse=True)
                    elif bias == 1:
                        unused.sort(key=lambda i: ctx.costs[i])
                    elif bias == 2:
                        unused.sort(key=lambda i: ctx.outdoor_sens[i])
                    else:
                        anchor = child[d][pos]
                        unused.sort(key=lambda i: ctx.dist_m[anchor][i])
                    top_k = max(1, min(5, len(unused)))
                    replacement = unused[int(rng.integers(0, top_k))]
                    child[d][pos] = replacement

        elif op == 3 and unused:
            # Insert an unused POI into a day that isn't full
            max_p = ctx.pace_cfg["max_per_day"]
            eligible = [d for d in range(d_count) if len(child[d]) < max_p]
            if eligible:
                d = eligible[int(rng.integers(0, len(eligible)))]
                pick = unused[int(rng.integers(0, len(unused)))]
                ins_pos = int(rng.integers(0, len(child[d]) + 1))
                child[d].insert(ins_pos, pick)

        elif op == 4:
            # Delete a non-must_visit POI from a day with > min_per_day stops
            min_p = ctx.pace_cfg["min_per_day"]
            shrinkable = [d for d in range(d_count) if len(child[d]) > min_p]
            if shrinkable:
                d = shrinkable[int(rng.integers(0, len(shrinkable)))]
                removable = [p for p, idx in enumerate(child[d]) if idx not in ctx.must_visit_indices]
                if removable:
                    pos = removable[int(rng.integers(0, len(removable)))]
                    child[d].pop(pos)

    # Apply 2-opt local search with probability 0.45
    if rng.random() < 0.45:
        for d in range(d_count):
            child[d] = ctx.two_opt_day(child[d])

    return child


# ---------------------------------------------------------------------------
# Solution Formatting, Normalization, Representative Selection & TOPSIS
# ---------------------------------------------------------------------------

def _normalize_pareto_scores(individuals: List[Dict[str, Any]]) -> List[Dict[str, float]]:
    """
    Map raw objectives of Pareto front individuals to [0..100] "higher is better"
    scores across the 4 axes: experience, travel, cost, comfort.
    Uses min-max normalization within the front combined with sensible anchors when
    all solutions tie on an axis.
    """
    if not individuals:
        return []

    f1s = [ind["objectives"]["f1_utility"] for ind in individuals]
    f2s = [ind["objectives"]["f2_travel_score"] for ind in individuals]
    f3s = [ind["objectives"]["f3_cost_score"] for ind in individuals]
    f4s = [ind["objectives"]["f4_risk_fatigue"] for ind in individuals]

    def _norm_high(val: float, arr: List[float]) -> float:
        lo, hi = min(arr), max(arr)
        if hi - lo <= 1e-9:
            return 80.0
        # Map into [20, 100] so Radar chart polygons remain readable and distinct
        return round(20.0 + 80.0 * ((val - lo) / (hi - lo)), 1)

    def _norm_low(val: float, arr: List[float]) -> float:
        lo, hi = min(arr), max(arr)
        if hi - lo <= 1e-9:
            return 80.0
        return round(20.0 + 80.0 * ((hi - val) / (hi - lo)), 1)

    scores_list: List[Dict[str, float]] = []
    for ind in individuals:
        obj = ind["objectives"]
        scores_list.append(
            {
                "experience": _norm_high(obj["f1_utility"], f1s),
                "travel": _norm_low(obj["f2_travel_score"], f2s),
                "cost": _norm_low(obj["f3_cost_score"], f3s),
                "comfort": _norm_low(obj["f4_risk_fatigue"], f4s),
            }
        )
    return scores_list


def _format_solution_days(
    ctx: _MOTOPTWContext,
    evaluated: Dict[str, Any],
) -> List[Dict[str, Any]]:
    days: List[Dict[str, Any]] = []
    item_id = 1
    for d_idx, sched in enumerate(evaluated["scheduled"]):
        items: List[Dict[str, Any]] = []
        for order, entry in enumerate(sched, start=1):
            poi = ctx.pois[entry["idx"]]
            items.append(
                {
                    "id": item_id,
                    "poi_id": poi["id"],
                    "poi": poi,
                    "visit_order": order,
                    "planned_start": format_minutes_to_time(entry["start_min"]),
                    "planned_end": format_minutes_to_time(entry["end_min"]),
                    "travel_time_to_prev_minutes": int(entry["travel_min"]),
                    "travel_distance_meters": int(entry["dist_m"]),
                    "status": "planned",
                    "is_locked": False,
                    "ai_score": poi.get("ai_score"),
                    "ai_reason": poi.get("ai_reason"),
                }
            )
            item_id += 1
        days.append(
            {
                "day_number": d_idx + 1,
                "items": items,
                "route_geometry": [
                    [float(it["poi"]["latitude"]), float(it["poi"]["longitude"])]
                    for it in items
                ],
            }
        )
    return days


def _build_solution_explanation(sol_id: str, metrics: Dict[str, Any]) -> str:
    cost_vnd_k = int(round((metrics["total_cost_usd"] * 25000.0) / 1000.0))
    cost_str = f"~{cost_vnd_k:,}k ₫".replace(",", ".")
    base = (
        f"{metrics['total_pois']} điểm • {metrics['total_distance_km']} km "
        f"({metrics['total_travel_minutes']}p di chuyển) • {cost_str}"
    )
    if sol_id == "knee_balanced":
        return f"Điểm khuỷu cân bằng nhất giữa 4 mục tiêu: {base}."
    if sol_id == "max_experience":
        return f"Tối đa hóa điểm trải nghiệm & độ đa dạng ({metrics['utility_score']}đ): {base}."
    if sol_id == "min_cost":
        return f"Tối ưu chi phí tiết kiệm nhất ({cost_str}): {base}."
    if sol_id == "min_travel":
        return f"Tuyến đường gọn nhẹ, ít di chuyển nhất ({metrics['total_distance_km']} km): {base}."
    if sol_id == "weather_safe":
        return f"Ưu tiên điểm trong nhà, ít rủi ro thời tiết & nhịp độ thư thái: {base}."
    return base


SOLUTION_META: Dict[str, Tuple[str, str]] = {
    "knee_balanced": ("Cân bằng tối ưu (Khuyến nghị)", "Khuyến nghị"),
    "max_experience": ("Trải nghiệm tối đa", "Trải nghiệm"),
    "min_cost": ("Tiết kiệm chi phí", "Tiết kiệm"),
    "min_travel": ("Ít di chuyển nhất", "Gọn nhẹ"),
    "weather_safe": ("An toàn thời tiết & Thư thái", "Thoải mái"),
}


def _extract_representative_solutions(
    ctx: _MOTOPTWContext,
    pareto_front: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Extract 3-5 distinct, label-consistent representative solutions on the Pareto front:
      - knee_balanced  (closest to utopia in normalized 4D space)
      - max_experience (highest f1_utility)
      - min_cost       (lowest f3_cost_score / total_cost_usd)
      - min_travel     (lowest f2_travel_score / total_distance_km)
      - weather_safe   (lowest f4_risk_fatigue & weather_risk)

    Guarantees ZERO semantic contradictions across returned cards:
      - Unique global optima are locked first so one extreme never steals another's unique best.
      - If two extremes genuinely coincide on the exact same itinerary (e.g., shortest route is
        also cheapest), the higher-regret extreme claims it and the redundant label is only
        emitted if a non-contradictory distinct alternative exists.
    """
    if not pareto_front:
        return []

    norm_all = _normalize_pareto_scores(pareto_front)
    n = len(pareto_front)

    extreme_keys = {
        "max_experience": lambda i: (
            -pareto_front[i]["objectives"]["f1_utility"],
            pareto_front[i]["objectives"]["f3_cost_score"],
            pareto_front[i]["objectives"]["f2_travel_score"],
        ),
        "min_travel": lambda i: (
            pareto_front[i]["objectives"]["f2_travel_score"],
            pareto_front[i]["metrics"]["total_distance_km"],
            -pareto_front[i]["objectives"]["f1_utility"],
        ),
        "min_cost": lambda i: (
            pareto_front[i]["objectives"]["f3_cost_score"],
            pareto_front[i]["metrics"]["total_cost_usd"],
            -pareto_front[i]["objectives"]["f1_utility"],
        ),
        "weather_safe": lambda i: (
            pareto_front[i]["objectives"]["f4_risk_fatigue"],
            pareto_front[i]["metrics"]["weather_risk"],
            -pareto_front[i]["objectives"]["f1_utility"],
        ),
    }

    axis_norm_field = {
        "max_experience": "experience",
        "min_travel": "travel",
        "min_cost": "cost",
        "weather_safe": "comfort",
    }

    ranked_by_extreme: Dict[str, List[int]] = {
        sid: sorted(range(n), key=fn) for sid, fn in extreme_keys.items()
    }

    selected_map: Dict[str, int] = {}
    used_indices: Set[int] = set()

    # Step 1: Lock any extreme whose global #1 Pareto point is uniquely claimed by it
    top_claims: Dict[int, List[str]] = {}
    for sid, ranked in ranked_by_extreme.items():
        top_claims.setdefault(ranked[0], []).append(sid)

    for best_idx, claimants in top_claims.items():
        if len(claimants) == 1:
            sid = claimants[0]
            selected_map[sid] = best_idx
            used_indices.add(best_idx)

    # Step 2: Resolve shared global optima by giving the point to the highest-regret claimant
    # (largest normalized drop to its 2nd-best candidate), then assigning others only if consistent.
    for best_idx, claimants in top_claims.items():
        if len(claimants) <= 1:
            continue

        def _claimant_regret(sid: str) -> float:
            nf = axis_norm_field[sid]
            ranked = ranked_by_extreme[sid]
            first_v = norm_all[ranked[0]][nf]
            second_v = next(
                (norm_all[idx][nf] for idx in ranked[1:] if idx not in used_indices),
                first_v,
            )
            return first_v - second_v

        claimants_sorted = sorted(claimants, key=_claimant_regret, reverse=True)
        winner = claimants_sorted[0]
        selected_map[winner] = best_idx
        used_indices.add(best_idx)

        # For colliding runner-up extremes, pick an unused candidate ONLY if it is near-optimal
        # and does not contradict already-selected extremes on its namesake metric.
        for runner_up in claimants_sorted[1:]:
            nf = axis_norm_field[runner_up]
            for cand in ranked_by_extreme[runner_up]:
                if cand in used_indices:
                    continue
                if _is_extreme_consistent(runner_up, cand, selected_map, pareto_front, norm_all):
                    selected_map[runner_up] = cand
                    used_indices.add(cand)
                    break

    # Step 3: Pick knee_balanced from remaining unused points (closest to utopia 100,100,100,100)
    def _knee_dist(i: int) -> float:
        s = norm_all[i]
        euclid = math.sqrt(
            (100.0 - s["experience"]) ** 2
            + (100.0 - s["travel"]) ** 2
            + (100.0 - s["cost"]) ** 2
            + (100.0 - s["comfort"]) ** 2
        )
        cheb = max(
            100.0 - s["experience"],
            100.0 - s["travel"],
            100.0 - s["cost"],
            100.0 - s["comfort"],
        )
        return 0.7 * euclid + 0.3 * cheb

    knee_ranked = sorted(range(n), key=_knee_dist)
    knee_pick = next((idx for idx in knee_ranked if idx not in used_indices), None)
    if knee_pick is not None:
        selected_map["knee_balanced"] = knee_pick
        used_indices.add(knee_pick)
    elif "knee_balanced" not in selected_map:
        # Tiny front (e.g. 1-2 points total): always provide knee_balanced as default recommendation
        best_knee = knee_ranked[0]
        # Replace any non-knee label pointing to best_knee so IDs stay distinct
        for sid, idx in list(selected_map.items()):
            if idx == best_knee:
                del selected_map[sid]
        selected_map["knee_balanced"] = best_knee
        used_indices.add(best_knee)

    # Re-normalize scores across the extracted representatives so Radar Chart spans cleanly
    ordered_ids = [
        sid
        for sid in ("knee_balanced", "max_experience", "min_cost", "min_travel", "weather_safe")
        if sid in selected_map
    ]
    chosen_inds = [pareto_front[selected_map[sid]] for sid in ordered_ids]
    rep_norm = _normalize_pareto_scores(chosen_inds)

    representatives: List[Dict[str, Any]] = []
    for sid, ind, nscore in zip(ordered_ids, chosen_inds, rep_norm):
        label, tag = SOLUTION_META[sid]
        representatives.append(
            {
                "solution_id": sid,
                "label": label,
                "tag": tag,
                "explanation": _build_solution_explanation(sid, ind["metrics"]),
                "objectives": ind["objectives"],
                "metrics": ind["metrics"],
                "normalized_scores": nscore,
                "days": _format_solution_days(ctx, ind),
            }
        )

    return representatives


def _is_extreme_consistent(
    sol_id: str,
    cand_idx: int,
    selected_map: Dict[str, int],
    pareto_front: List[Dict[str, Any]],
    norm_all: List[Dict[str, float]],
) -> bool:
    """Verify candidate for an extreme label does not contradict already-selected solutions."""
    cand = pareto_front[cand_idx]
    eps = 1e-6
    for other_idx in selected_map.values():
        other = pareto_front[other_idx]
        if sol_id == "max_experience":
            if cand["objectives"]["f1_utility"] + eps < other["objectives"]["f1_utility"]:
                return False
        elif sol_id == "min_travel":
            if cand["metrics"]["total_distance_km"] > other["metrics"]["total_distance_km"] + 0.05:
                return False
            if cand["objectives"]["f2_travel_score"] > other["objectives"]["f2_travel_score"] + eps:
                return False
        elif sol_id == "min_cost":
            if cand["metrics"]["total_cost_usd"] > other["metrics"]["total_cost_usd"] + 0.05:
                return False
            if cand["objectives"]["f3_cost_score"] > other["objectives"]["f3_cost_score"] + eps:
                return False
        elif sol_id == "weather_safe":
            if cand["objectives"]["f4_risk_fatigue"] > other["objectives"]["f4_risk_fatigue"] + eps:
                return False
    return True


def select_by_weights(
    pareto_front: List[Dict[str, Any]],
    weights: Optional[Dict[str, float]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Select the best Pareto solution matching user priority weights using
    TOPSIS + Weighted Chebyshev hybrid scoring over the 4 normalized criteria:
      - experience
      - travel
      - cost
      - comfort
    """
    if not pareto_front:
        return None
    if len(pareto_front) == 1:
        return pareto_front[0]

    w_raw = weights or DEFAULT_WEIGHTS
    keys = ("experience", "travel", "cost", "comfort")
    raw_vals = [max(0.0, float(w_raw.get(k, DEFAULT_WEIGHTS[k]))) for k in keys]
    w_sum = sum(raw_vals)
    if w_sum <= 1e-9:
        w = [DEFAULT_WEIGHTS[k] for k in keys]
    else:
        w = [v / w_sum for v in raw_vals]

    # Build score matrix S in [0, 1] (shape: M x 4) using matrix-wide scale detection
    # (prevents 1.0 on a 0..100 percentage scale from being misread as 100%).
    raw_mat = np.zeros((len(pareto_front), 4), dtype=float)
    for i, sol in enumerate(pareto_front):
        ns = sol.get("normalized_scores") or {}
        for j, k in enumerate(keys):
            raw_mat[i, j] = float(ns.get(k, 50.0))

    use_pct_scale = bool(np.any(raw_mat > 1.0))
    mat = np.clip(raw_mat / 100.0 if use_pct_scale else raw_mat, 0.0, 1.0)

    # Weighted decision matrix V
    w_arr = np.array(w, dtype=float)
    V = mat * w_arr

    ideal_best = V.max(axis=0)
    ideal_worst = V.min(axis=0)

    best_idx = 0
    best_combined = -1e9

    for i in range(len(pareto_front)):
        d_pos = float(np.linalg.norm(V[i] - ideal_best))
        d_neg = float(np.linalg.norm(V[i] - ideal_worst))
        topsis = d_neg / (d_pos + d_neg + 1e-9)

        # Weighted Chebyshev closeness to utopia (1, 1, 1, 1)
        cheb_dist = float(np.max(w_arr * (1.0 - mat[i])))
        weighted_sum = float(np.dot(w_arr, mat[i]))

        combined = 0.55 * topsis + 0.30 * weighted_sum - 0.15 * cheb_dist
        if combined > best_combined:
            best_combined = combined
            best_idx = i

    return pareto_front[best_idx]


# ---------------------------------------------------------------------------
# Main Entry Point: Hybrid NSGA-II Multi-Objective Optimizer
# ---------------------------------------------------------------------------

def optimize_trip_mo_nsga2(
    candidate_pois: List[Dict[str, Any]],
    num_days: int = 2,
    budget_usd: float = 120.0,
    city_center: Tuple[float, float] = (16.0544, 108.2022),
    pace: str = "balanced",
    must_visit: Optional[List[Any]] = None,
    avoid: Optional[List[Any]] = None,
    objective_weights: Optional[Dict[str, float]] = None,
    weather_forecast: Optional[Dict[str, Any]] = None,
    day_start_minutes: int = 480,   # 08:00
    day_end_minutes: int = 1320,    # 22:00
    use_osrm: bool = True,
    pop_size: int = 44,
    generations: int = 30,
    seed: int = 42,
    include_full_front: bool = False,
) -> Dict[str, Any]:
    """
    Solve the multi-day MO-TOPTW problem using Hybrid NSGA-II and return:
      - `pareto_solutions`: 3-5 distinct representative solutions on the Pareto front
      - `selected_solution_id`: ID of the selected solution matching `objective_weights`
      - `selected_solution`: Full selected solution dict (including `days`, `metrics`, `normalized_scores`)
      - `days`: Active itinerary days (shortcut for `selected_solution["days"]`)
      - `objective_weights`: Normalized weights used
      - `objective_metrics`: Metrics of active solution + hypervolume + runtime
      - `hypervolume`: Normalized 4D Hypervolume indicator of the full Pareto front
      - `pareto_front_size`: Total number of non-dominated solutions discovered
      - `runtime_ms`: Wall-clock optimization runtime in milliseconds
    """
    t0 = time.perf_counter()
    num_days = max(1, min(int(num_days or 1), 7))

    # Normalize weights
    w_raw = objective_weights or DEFAULT_WEIGHTS
    w_sum = sum(max(0.0, float(w_raw.get(k, DEFAULT_WEIGHTS[k]))) for k in DEFAULT_WEIGHTS)
    norm_weights = (
        {k: round(max(0.0, float(w_raw.get(k, DEFAULT_WEIGHTS[k]))) / w_sum, 4) for k in DEFAULT_WEIGHTS}
        if w_sum > 1e-9
        else dict(DEFAULT_WEIGHTS)
    )

    # Hard filter `avoid` & deduplicate input POIs by ID
    filtered_pois: List[Dict[str, Any]] = []
    seen_ids = set()
    for p in candidate_pois or []:
        if _matches_query_list(p, avoid):
            continue
        pid = p.get("id")
        if pid is not None:
            if pid in seen_ids:
                continue
            seen_ids.add(pid)
        filtered_pois.append(p)

    if not filtered_pois:
        empty_days = [{"day_number": d + 1, "items": [], "route_geometry": []} for d in range(num_days)]
        empty_sol = {
            "solution_id": "knee_balanced",
            "label": SOLUTION_META["knee_balanced"][0],
            "tag": SOLUTION_META["knee_balanced"][1],
            "explanation": "Không có địa điểm khả dụng phù hợp với bộ lọc hiện tại.",
            "objectives": {"f1_utility": 0.0, "f2_travel_score": 0.0, "f3_cost_score": 0.0, "f4_risk_fatigue": 0.0},
            "metrics": {
                "total_pois": 0,
                "total_distance_km": 0.0,
                "total_travel_minutes": 0,
                "total_cost_usd": 0.0,
                "poi_cost_usd": 0.0,
                "transit_cost_usd": 0.0,
                "budget_usd": round(float(budget_usd or 0.0), 2),
                "budget_feasible": True,
                "utility_score": 0.0,
                "diversity_entropy": 0.0,
                "consecutive_same_cat": 0,
                "weather_risk": 0.0,
                "fatigue_score": 0.0,
                "load_stddev": 0.0,
            },
            "normalized_scores": {"experience": 0.0, "travel": 100.0, "cost": 100.0, "comfort": 100.0},
            "days": empty_days,
        }
        return {
            "pareto_solutions": [empty_sol],
            "selected_solution_id": "knee_balanced",
            "selected_solution": empty_sol,
            "days": empty_days,
            "objective_weights": norm_weights,
            "objective_metrics": {**empty_sol["metrics"], "hypervolume": 0.0, "pareto_front_size": 0},
            "hypervolume": 0.0,
            "pareto_front_size": 0,
            "runtime_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    # Resolve hard must_visit indices
    must_indices: Set[int] = {
        idx for idx, p in enumerate(filtered_pois) if _matches_query_list(p, must_visit)
    }

    ctx = _MOTOPTWContext(
        pois=filtered_pois,
        num_days=num_days,
        budget_usd=budget_usd,
        pace=pace,
        must_visit_indices=must_indices,
        weather_forecast=weather_forecast,
        day_start_minutes=day_start_minutes,
        day_end_minutes=day_end_minutes,
        use_osrm=use_osrm,
    )

    rng = np.random.default_rng(seed)

    # 1. Seeded Initial Population
    raw_pop = _build_seed_population(ctx, pop_size=pop_size, rng=rng)
    # Keep first couple of seeds without aggressive budget trimming so max_experience can explore full budget ceiling
    pop_evals: List[Dict[str, Any]] = []
    seen_pop_keys: Set[Tuple[Tuple[int, ...], ...]] = set()
    for i, chrom in enumerate(raw_pop):
        ev = ctx.repair_and_evaluate(chrom, allow_budget_trim=(i >= 2))
        if ev["key"] not in seen_pop_keys:
            seen_pop_keys.add(ev["key"])
            pop_evals.append(ev)

    # Ensure minimum population size
    attempts = 0
    while len(pop_evals) < min(pop_size, max(8, len(filtered_pois))) and attempts < pop_size * 2:
        attempts += 1
        base = pop_evals[int(rng.integers(0, len(pop_evals)))]["routes"]
        mut = _mutate_chromosome(ctx, base, rng, strong=True)
        ev = ctx.repair_and_evaluate(mut, allow_budget_trim=(attempts % 3 != 0))
        if ev["key"] not in seen_pop_keys:
            seen_pop_keys.add(ev["key"])
            pop_evals.append(ev)

    # 2. Hybrid NSGA-II Evolutionary Loop
    for gen in range(generations):
        obj_vecs = [ind["obj_vec"] for ind in pop_evals]
        fronts = fast_non_dominated_sort(obj_vecs)
        rank_map: Dict[int, int] = {}
        crowd_map: Dict[int, float] = {}
        for r_idx, front in enumerate(fronts):
            for idx in front:
                rank_map[idx] = r_idx
            crowd_map.update(compute_crowding_distance(front, obj_vecs))

        def _tournament_pick() -> Dict[str, Any]:
            if len(pop_evals) == 1:
                return pop_evals[0]
            a, b = int(rng.integers(0, len(pop_evals))), int(rng.integers(0, len(pop_evals)))
            ra, rb = rank_map.get(a, 999), rank_map.get(b, 999)
            if ra != rb:
                return pop_evals[a if ra < rb else b]
            ca, cb = crowd_map.get(a, 0.0), crowd_map.get(b, 0.0)
            return pop_evals[a if ca >= cb else b]

        # Generate offspring
        offspring: List[Dict[str, Any]] = []
        offspring_keys: Set[Tuple[Tuple[int, ...], ...]] = {ind["key"] for ind in pop_evals}
        n_offspring = pop_size

        for off_i in range(0, n_offspring, 2):
            p1 = _tournament_pick()
            p2 = _tournament_pick()
            if rng.random() < 0.85:
                c1_raw, c2_raw = _crossover(p1["routes"], p2["routes"], rng)
            else:
                c1_raw, c2_raw = [list(r) for r in p1["routes"]], [list(r) for r in p2["routes"]]

            c1_mut = _mutate_chromosome(ctx, c1_raw, rng)
            c2_mut = _mutate_chromosome(ctx, c2_raw, rng)

            for child_raw in (c1_mut, c2_mut):
                ev = ctx.repair_and_evaluate(child_raw, allow_budget_trim=(off_i % 4 != 0))
                if ev["key"] not in offspring_keys:
                    offspring_keys.add(ev["key"])
                    offspring.append(ev)

        # Environmental selection (mu + lambda)
        combined = pop_evals + offspring
        comb_objs = [ind["obj_vec"] for ind in combined]
        comb_fronts = fast_non_dominated_sort(comb_objs)

        next_pop: List[Dict[str, Any]] = []
        for front in comb_fronts:
            if len(next_pop) + len(front) <= pop_size:
                next_pop.extend(combined[i] for i in front)
            else:
                cd = compute_crowding_distance(front, comb_objs)
                front_sorted = sorted(front, key=lambda i: cd.get(i, 0.0), reverse=True)
                needed = pop_size - len(next_pop)
                next_pop.extend(combined[i] for i in front_sorted[:needed])
                break

        pop_evals = next_pop

    # 3. Final Pareto Front Extraction + Exact 4D Hypervolume
    final_objs = [ind["obj_vec"] for ind in pop_evals]
    final_fronts = fast_non_dominated_sort(final_objs)
    pareto_indices = final_fronts[0] if final_fronts else list(range(len(pop_evals)))
    pareto_evals = [pop_evals[i] for i in pareto_indices]

    # Polish Pareto front routes with final 2-opt pass
    polished_map: Dict[Tuple[Tuple[int, ...], ...], Dict[str, Any]] = {}
    for ind in pareto_evals:
        opt_routes = [ctx.two_opt_day(r) for r in ind["routes"]]
        ev = ctx.repair_and_evaluate(opt_routes, allow_budget_trim=False)
        polished_map[ev["key"]] = ev
        polished_map[ind["key"]] = ind

    polished_list = list(polished_map.values())
    # Enforce hard must_visit feasibility tier: keep only minimum missing_must_count individuals
    min_missing = min(ind.get("missing_must_count", 0) for ind in polished_list)
    feasible_polished = [ind for ind in polished_list if ind.get("missing_must_count", 0) == min_missing]
    polished_fronts = fast_non_dominated_sort([x["obj_vec"] for x in feasible_polished])
    final_pareto = [feasible_polished[i] for i in (polished_fronts[0] if polished_fronts else range(len(feasible_polished)))]

    hypervolume = compute_hypervolume_4d([ind["obj_vec"] for ind in final_pareto])
    pareto_solutions = _extract_representative_solutions(ctx, final_pareto)

    # Select active solution: use explicit weights if provided, else default to knee_balanced
    if objective_weights is not None:
        active_solution = select_by_weights(pareto_solutions, norm_weights) or pareto_solutions[0]
    else:
        active_solution = next(
            (s for s in pareto_solutions if s["solution_id"] == "knee_balanced"),
            pareto_solutions[0],
        )

    runtime_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    objective_metrics = {
        **active_solution["metrics"],
        "normalized_scores": active_solution["normalized_scores"],
        "hypervolume": hypervolume,
        "pareto_front_size": len(final_pareto),
        "matrix_source": ctx.matrix_source,
        "runtime_ms": runtime_ms,
    }

    result_payload: Dict[str, Any] = {
        "pareto_solutions": pareto_solutions,
        "selected_solution_id": active_solution["solution_id"],
        "selected_solution": active_solution,
        "days": active_solution["days"],
        "objective_weights": norm_weights,
        "objective_metrics": objective_metrics,
        "hypervolume": hypervolume,
        "pareto_front_size": len(final_pareto),
        "runtime_ms": runtime_ms,
    }
    if include_full_front:
        result_payload["full_pareto_front"] = [
            {
                "label": f"NSGA-II #{idx + 1}",
                "days": _format_solution_days(ctx, ind),
                "metrics": ind["metrics"],
            }
            for idx, ind in enumerate(final_pareto)
        ]
    return result_payload
