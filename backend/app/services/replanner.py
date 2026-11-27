"""
Real-time Adaptive Multi-Objective Re-planning Engine for ARIA (P3).

Features:
- Accurate `is_outdoor_poi()` using standardized `indoor_outdoor` + `tags` + keyword fallback
- Live State Aware: strictly freezes `visited` and `is_locked` items, re-optimizes remaining
  unfrozen itinerary from `current_time_minutes` and `current_gps`
- Zero cross-day duplicate POIs across the entire trip
- Midnight-safe `traffic_delay` scheduling (absolute minutes from 00:00, respects closing hours & 22:30 cutoff)
- Stability objective (Jaccard / Minimal Perturbation) + Cross-Day Swap for weather rain
- Preserves `itinerary_days.id`, item metadata, and `ai_score`/`ai_reason`
- Supports `preview` (non-destructive proposal with quantitative `diff_summary` + XAI) and `apply` modes
"""

from __future__ import annotations

import copy
import time
import uuid
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from app.services.optimizer import (
    format_minutes_to_time,
    get_poi_open_close_minutes,
    parse_time_to_minutes,
    solve_day_tsptw_ortools,
)
from app.services.routing import (
    estimate_travel_time_minutes,
    get_route_geometry,
    get_traffic_multiplier,
    haversine_distance,
)
from app.services.weather import get_slot_weather_risk

DAY_START_MINUTES = 480    # 08:00
DAY_END_MINUTES = 1350     # 22:30
ROAD_DETOUR_FACTOR = 1.35
TRANSIT_USD_PER_KM = 0.65

OUTDOOR_CATEGORIES = {
    "beach",
    "park",
    "nature",
    "natural",
    "nature_reserve",
    "viewpoint",
    "theme_park",
    "island",
    "waterfall",
    "mountain",
}
INDOOR_CATEGORIES = {
    "museum",
    "gallery",
    "cafe",
    "restaurant",
    "spa",
    "mall",
    "cinema",
    "theater",
    "craft_village",
}
OUTDOOR_TAGS = {
    "outdoor",
    "beach",
    "sea",
    "island",
    "mountain",
    "waterfall",
    "hiking",
    "trekking",
    "park",
    "garden",
    "boat",
    "river",
    "open_air",
    "viewpoint",
    "camping",
    "snorkeling",
    "swimming",
    "forest",
    "lake",
    "valley",
}
INDOOR_TAGS = {
    "indoor",
    "museum",
    "gallery",
    "cafe",
    "coffee",
    "restaurant",
    "dining",
    "spa",
    "wellness",
    "mall",
    "shopping_mall",
    "art",
    "exhibition",
}
OUTDOOR_KEYWORDS_VI = (
    "bãi biển",
    "biển",
    "rừng dừa",
    "đồi",
    "thác",
    "công viên",
    "đảo",
    "núi",
    "vịnh",
    "bán đảo",
    "vườn quốc gia",
    "suối",
    "đèo",
    "cánh đồng",
    "bãi đá",
)


def is_outdoor_poi(poi: Dict[str, Any]) -> bool:
    """
    Determine whether a POI is rain-exposed outdoor.
    Priority:
      1. Standardized `indoor_outdoor` field (`outdoor` -> True, `indoor`/`both` -> False)
      2. Standardized `tags`
      3. Category & Vietnamese name keyword fallback
    """
    if not isinstance(poi, dict):
        return False

    io = str(poi.get("indoor_outdoor") or "").strip().lower()
    if io == "outdoor":
        return True
    if io in ("indoor", "both"):
        return False

    tags = {str(t).strip().lower() for t in (poi.get("tags") or []) if t}
    if "outdoor" in tags and "indoor" not in tags:
        return True
    if "indoor" in tags and "outdoor" not in tags:
        return False
    if tags & OUTDOOR_TAGS and not (tags & INDOOR_TAGS):
        return True
    if tags & INDOOR_TAGS and not (tags & OUTDOOR_TAGS):
        return False

    cat = (
        str(poi.get("category") or "")
        .replace("amenity=", "")
        .replace("tourism=", "")
        .replace("leisure=", "")
        .strip()
        .lower()
    )
    if cat in OUTDOOR_CATEGORIES:
        return True
    if cat in INDOOR_CATEGORIES:
        return False

    name = str(poi.get("name") or "").lower()
    if any(k in name for k in OUTDOOR_KEYWORDS_VI):
        return True

    return False


def is_strictly_indoor_poi(poi: Dict[str, Any]) -> bool:
    """True when POI is explicitly indoor (preferred over 'both' for rain swaps)."""
    io = str(poi.get("indoor_outdoor") or "").strip().lower()
    if io == "indoor":
        return True
    if io == "outdoor":
        return False
    if is_outdoor_poi(poi):
        return False
    cat = str(poi.get("category") or "").replace("amenity=", "").lower()
    tags = {str(t).strip().lower() for t in (poi.get("tags") or []) if t}
    return cat in INDOOR_CATEGORIES or bool(tags & INDOOR_TAGS)


def _poi_coords(poi: Dict[str, Any], fallback: Tuple[float, float]) -> Tuple[float, float]:
    try:
        lat = poi.get("latitude")
        lon = poi.get("longitude")
        if lat is not None and lon is not None:
            return (float(lat), float(lon))
    except (TypeError, ValueError):
        pass
    return fallback


def _outdoor_exposure_weight(poi: Dict[str, Any]) -> float:
    io = str(poi.get("indoor_outdoor") or "").strip().lower()
    if io == "outdoor":
        return 1.0
    if io == "indoor":
        return 0.0
    if io == "both":
        return 0.25
    return 1.0 if is_outdoor_poi(poi) else 0.1


def _is_item_frozen(
    item: Dict[str, Any],
    visited_ids: Set[int],
    locked_ids: Set[int],
) -> bool:
    status = str(item.get("status") or "planned").strip().lower()
    if status == "visited" or bool(item.get("is_locked")):
        return True
    item_id = item.get("id")
    if item_id is not None:
        try:
            iid = int(item_id)
            return iid in visited_ids or iid in locked_ids
        except (TypeError, ValueError):
            pass
    # Only fall back to poi_id when the itinerary item lacks an explicit `id`
    poi_id = item.get("poi_id")
    if poi_id is not None:
        try:
            pid = int(poi_id)
            return pid in visited_ids or pid in locked_ids
        except (TypeError, ValueError):
            pass
    return False


def _is_item_skipped(item: Dict[str, Any]) -> bool:
    return str(item.get("status") or "planned").strip().lower() == "skipped"


def _travel_minutes_between(
    pos_a: Tuple[float, float],
    pos_b: Tuple[float, float],
    departure_minute: int,
) -> int:
    straight_km = haversine_distance(pos_a, pos_b)
    raw = estimate_travel_time_minutes(straight_km)
    return max(5, int(round(raw * get_traffic_multiplier(departure_minute))))


def _extract_poi_with_item_meta(item: Dict[str, Any]) -> Dict[str, Any]:
    """Copy a POI dict while preserving any item-level ai_score/ai_reason/id."""
    poi = dict(item.get("poi") or {})
    if item.get("ai_score") is not None:
        poi["ai_score"] = item["ai_score"]
    if item.get("ai_reason"):
        poi["ai_reason"] = item["ai_reason"]
    if item.get("id") is not None:
        poi["_orig_item_id"] = item["id"]
    return poi


def _compute_free_windows(
    frozen_sorted: List[Dict[str, Any]],
    start_pos: Tuple[float, float],
    eff_start: int,
    day_end_minutes: int = DAY_END_MINUTES,
) -> List[Tuple[int, int, Tuple[float, float], Optional[Tuple[float, float]]]]:
    """
    Build available free windows as `(win_start, win_end, prev_anchor, next_frozen_coord)`.
    When `next_frozen_coord` is present, any movable stop scheduled inside that window must
    finish early enough to travel to the subsequent frozen stop before `win_end`.
    """
    free_windows: List[Tuple[int, int, Tuple[float, float], Optional[Tuple[float, float]]]] = []
    cursor = max(DAY_START_MINUTES, int(eff_start))
    anchor = start_pos
    for f_item in frozen_sorted:
        f_st = _safe_parse_minutes(f_item.get("planned_start"), 510)
        f_en = max(f_st + 15, _safe_parse_minutes(f_item.get("planned_end"), f_st + 60))
        f_coord = _poi_coords(f_item.get("poi") or {}, anchor)
        if f_st > cursor + 20:
            free_windows.append((cursor, f_st, anchor, f_coord))
        if f_en > cursor:
            cursor = f_en
        anchor = f_coord
    if day_end_minutes > cursor + 20:
        free_windows.append((cursor, day_end_minutes, anchor, None))
    return free_windows


def _poi_fits_in_windows(
    poi: Dict[str, Any],
    free_windows: List[Tuple[int, int, Tuple[float, float], Optional[Tuple[float, float]]]],
    day_end_minutes: int = DAY_END_MINUTES,
    has_frozen_prefix: bool = False,
    rain_window: Optional[Tuple[int, int]] = None,
) -> bool:
    """Return True if `poi` can feasibly be scheduled in at least one free window."""
    if not free_windows:
        return False
    dur_min = max(30, int(poi.get("avg_duration_minutes") or 60))
    open_m, close_m = get_poi_open_close_minutes(poi, DAY_START_MINUTES, day_end_minutes)
    poi_is_out = is_outdoor_poi(poi)

    for idx, (w_start, w_end, w_anchor, next_coord) in enumerate(free_windows):
        p_coord = _poi_coords(poi, w_anchor)
        travel_in = _travel_minutes_between(w_anchor, p_coord, w_start) if (has_frozen_prefix or idx > 0) else 0
        arrival = max(w_start + travel_in, open_m)
        depart = arrival + dur_min
        travel_out = _travel_minutes_between(p_coord, next_coord, depart) if next_coord is not None else 0
        if depart <= min(close_m, day_end_minutes) and (depart + travel_out) <= w_end:
            if rain_window and poi_is_out:
                r_lo, r_hi = rain_window
                if arrival < r_hi and depart > r_lo:
                    continue
            return True
    return False


def _slot_label_range(slot_name: Optional[str]) -> Tuple[int, int]:
    s = (slot_name or "all_day").strip().lower()
    if s == "morning":
        return (480, 690)
    if s == "noon":
        return (660, 840)
    if s == "afternoon":
        return (780, 1080)
    if s == "evening":
        return (1020, 1350)
    return (0, 1440)


def _safe_parse_minutes(t_str: Optional[str], default: int = 540) -> int:
    if not t_str:
        return default
    try:
        return int(parse_time_to_minutes(str(t_str)))
    except Exception:
        return default


def _item_exposed_to_rain_slot(item: Dict[str, Any], rain_slot: Optional[str]) -> bool:
    if not rain_slot or rain_slot.strip().lower() in ("all", "all_day", "full_day"):
        return True
    s_lo, s_hi = _slot_label_range(rain_slot)
    st = _safe_parse_minutes(item.get("planned_start"), 540)
    en = _safe_parse_minutes(item.get("planned_end"), st + 60)
    return st < s_hi and en > s_lo


def _build_effective_forecast(
    weather_forecast: Optional[Dict[str, Any]],
    trigger_type: str,
    target_day_number: int,
    simulation_overrides: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Merge base weather forecast with simulation overrides / weather_rain trigger so
    both Cross-Day Swap decisions and before/after risk metrics are consistent.
    """
    base = copy.deepcopy(weather_forecast) if isinstance(weather_forecast, dict) else {}
    sim = simulation_overrides or {}

    slot_risks: Dict[int, Dict[str, float]] = {}
    raw_sr = base.get("slot_risks")
    if isinstance(raw_sr, dict):
        for k, v in raw_sr.items():
            try:
                slot_risks[int(k)] = {str(sk): float(sv) for sk, sv in v.items()} if isinstance(v, dict) else {}
            except (TypeError, ValueError):
                pass

    # Fill defaults for days 0..6 if absent
    for d_off in range(7):
        slot_risks.setdefault(d_off, {"morning": 0.10, "noon": 0.14, "afternoon": 0.18, "evening": 0.12})

    # Apply explicit simulated slot_risks overrides if provided
    sim_sr = sim.get("slot_risks")
    if isinstance(sim_sr, dict):
        for k, v in sim_sr.items():
            try:
                d_key = int(k)
                slot_risks.setdefault(d_key, {})
                if isinstance(v, dict):
                    for sk, sv in v.items():
                        slot_risks[d_key][str(sk)] = max(0.0, min(1.0, float(sv)))
            except (TypeError, ValueError):
                pass

    # If trigger is weather_rain, ensure target_day has high rain risk in the affected slot(s)
    if trigger_type == "weather_rain":
        t_off = max(0, int(target_day_number) - 1)
        rain_slot = str(sim.get("rain_slot") or "all_day").strip().lower()
        rain_prob = float(sim.get("rain_prob") or 0.90)
        rain_prob = max(0.65, min(1.0, rain_prob))
        if rain_slot in ("morning", "noon", "afternoon", "evening"):
            slot_risks[t_off][rain_slot] = rain_prob
        else:
            for lbl in ("morning", "noon", "afternoon", "evening"):
                slot_risks[t_off][lbl] = rain_prob

        # Also update slots list if present so get_slot_weather_risk reflects the simulated rain
        if isinstance(base.get("slots"), list):
            r_lo, r_hi = _slot_label_range(rain_slot)
            for sl in base["slots"]:
                if int(sl.get("day_offset", -1)) == t_off:
                    if int(sl.get("start_minute", 0)) < r_hi and int(sl.get("end_minute", 1440)) > r_lo:
                        sl["pop"] = max(float(sl.get("pop", 0.0)), rain_prob)
                        sl["rain_3h_mm"] = max(float(sl.get("rain_3h_mm", 0.0)), 8.5)
                        sl["risk_score"] = max(float(sl.get("risk_score", 0.0)), rain_prob)
                        sl["condition"] = "Rain"
                        sl["description"] = "Mưa lớn (Mô phỏng)"

    base["slot_risks"] = slot_risks
    return base


def _day_avg_weather_risk(forecast: Dict[str, Any], day_number: int) -> float:
    d_off = max(0, int(day_number) - 1)
    # Check morning, noon, afternoon
    risks = [
        get_slot_weather_risk(forecast, d_off, 540, 660)["risk_score"],
        get_slot_weather_risk(forecast, d_off, 720, 810)["risk_score"],
        get_slot_weather_risk(forecast, d_off, 840, 1020)["risk_score"],
    ]
    return sum(risks) / len(risks)


def _schedule_day_preserving_frozen(
    day_number: int,
    frozen_items: List[Dict[str, Any]],
    movable_pois: List[Dict[str, Any]],
    start_pos: Tuple[float, float],
    start_time_minutes: int,
    day_end_minutes: int = DAY_END_MINUTES,
    use_ortools_when_clean: bool = True,
    rain_window: Optional[Tuple[int, int]] = None,
    skipped_items: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """
    Schedule `movable_pois` around `frozen_items` on a single day while:
    - Keeping every frozen item at its exact original `planned_start` / `planned_end` and metadata
    - Never overlapping frozen intervals (including travel buffers before AND after locked stops)
    - Respecting arrival & departure time windows, `day_end_minutes`, and optional `rain_window`
    - Preserving `skipped_items` untouched without resurrecting them as `planned`
    - Never exceeding midnight (no % 24 wraparound)
    - Re-indexing `visit_order` 1..N and updating travel time/distance cleanly
    """
    frozen_sorted = sorted(
        [copy.deepcopy(f) for f in frozen_items],
        key=lambda x: _safe_parse_minutes(x.get("planned_start"), 510),
    )
    skipped_copy = [copy.deepcopy(s) for s in (skipped_items or [])]

    def _merge_and_finalize(active_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        combined_all = active_items + skipped_copy
        combined_all.sort(key=lambda x: _safe_parse_minutes(x.get("planned_start"), 510))
        return _finalize_day_items(combined_all, start_pos)

    if not movable_pois:
        return _merge_and_finalize(frozen_sorted)

    eff_start = max(DAY_START_MINUTES, int(start_time_minutes))
    free_windows = _compute_free_windows(frozen_sorted, start_pos, eff_start, day_end_minutes)
    has_outdoor_movable = any(is_outdoor_poi(p) for p in movable_pois)
    # Skip weather-blind OR-Tools when a specific rain_window applies to remaining outdoor POIs
    allow_ortools = use_ortools_when_clean and not (rain_window is not None and has_outdoor_movable)

    # Clean fast path when there is a single trailing free window (no subsequent locked stop)
    if (
        allow_ortools
        and len(free_windows) == 1
        and free_windows[0][3] is None
        and len(movable_pois) >= 2
    ):
        w_start, w_end, w_anchor, _ = free_windows[0]
        opt = solve_day_tsptw_ortools(
            pois=movable_pois,
            start_pos=w_anchor,
            day_start_minutes=w_start,
            day_end_minutes=w_end,
            time_limit_seconds=1,
            use_osrm=False,
        )
        if opt and len(opt) == len(movable_pois):
            for it in opt:
                p_ref = it.get("poi") or {}
                if p_ref.get("_orig_item_id") is not None:
                    it["id"] = p_ref.pop("_orig_item_id")
            return _merge_and_finalize(frozen_sorted + opt)

    # General multi-window greedy time-window + proximity + weather-safe packer
    remaining = [dict(p) for p in movable_pois]
    placed_movable: List[Dict[str, Any]] = []

    for w_start, w_end, w_anchor, next_frozen_coord in free_windows:
        cur_t = w_start
        cur_pos = w_anchor
        while remaining:
            best_idx: Optional[int] = None
            best_cost = float("inf")
            best_timing: Optional[Tuple[int, int, int, int]] = None

            for idx, poi in enumerate(remaining):
                p_coord = _poi_coords(poi, cur_pos)
                dist_km = haversine_distance(cur_pos, p_coord) * ROAD_DETOUR_FACTOR
                raw_travel = estimate_travel_time_minutes(dist_km / ROAD_DETOUR_FACTOR)
                travel_min = (
                    max(5, int(round(raw_travel * get_traffic_multiplier(cur_t))))
                    if (placed_movable or frozen_sorted)
                    else 0
                )
                dur_min = max(30, int(poi.get("avg_duration_minutes") or 60))
                open_m, close_m = get_poi_open_close_minutes(poi, DAY_START_MINUTES, day_end_minutes)

                arrival = max(cur_t + travel_min, open_m)
                depart = arrival + dur_min

                # Respect travel buffer into a subsequent locked/frozen stop
                travel_to_next_frozen = (
                    _travel_minutes_between(p_coord, next_frozen_coord, depart)
                    if next_frozen_coord is not None
                    else 0
                )
                if depart > min(close_m, day_end_minutes) or (depart + travel_to_next_frozen) > w_end:
                    continue

                wait_min = max(0, open_m - (cur_t + travel_min))
                score_bonus = float(poi.get("ai_score") or float(poi.get("rating") or 4.5) * 2.0) * 1.5

                # Weather-aware slot preference: keep outdoor POIs out of rain_window & place indoor POIs inside it
                rain_penalty = 0.0
                if rain_window is not None:
                    r_lo, r_hi = rain_window
                    overlaps_rain = arrival < r_hi and depart > r_lo
                    if is_outdoor_poi(poi):
                        if overlaps_rain:
                            rain_penalty += 500.0
                        elif depart <= r_lo:
                            # Strongly prefer scheduling outdoor POI BEFORE the rainy slot!
                            rain_penalty -= 80.0
                    else:
                        if overlaps_rain:
                            rain_penalty -= 25.0

                cost = dist_km * 3.0 + wait_min * 0.4 - score_bonus + rain_penalty
                if cost < best_cost:
                    best_cost = cost
                    best_idx = idx
                    best_timing = (arrival, depart, travel_min, int(round(dist_km * 1000)))

            if best_idx is None or best_timing is None:
                break

            chosen = remaining.pop(best_idx)
            orig_item_id = chosen.pop("_orig_item_id", None)
            arr, dep, t_min, d_meters = best_timing
            placed_item: Dict[str, Any] = {
                "poi_id": int(chosen["id"]),
                "poi": chosen,
                "visit_order": 0,
                "planned_start": format_minutes_to_time(arr),
                "planned_end": format_minutes_to_time(dep),
                "travel_time_to_prev_minutes": t_min,
                "travel_distance_meters": d_meters,
                "status": "planned",
                "is_locked": False,
                "ai_score": chosen.get("ai_score"),
                "ai_reason": chosen.get("ai_reason"),
            }
            if orig_item_id is not None:
                placed_item["id"] = orig_item_id
            placed_movable.append(placed_item)
            cur_t = dep
            cur_pos = _poi_coords(chosen, cur_pos)

    return _merge_and_finalize(frozen_sorted + placed_movable)


def _finalize_day_items(
    items: List[Dict[str, Any]],
    fallback_pos: Tuple[float, float],
) -> List[Dict[str, Any]]:
    """Re-index visit_order 1..N and compute consistent inter-stop travel time & distance."""
    finalized: List[Dict[str, Any]] = []
    prev_coord: Optional[Tuple[float, float]] = None

    for idx, raw in enumerate(items, start=1):
        it = copy.deepcopy(raw)
        poi = it.get("poi") or {}
        coord = _poi_coords(poi, fallback_pos)
        if idx == 1 or prev_coord is None:
            it["travel_time_to_prev_minutes"] = 0
            it["travel_distance_meters"] = 0
        else:
            straight_km = haversine_distance(prev_coord, coord)
            road_km = straight_km * ROAD_DETOUR_FACTOR
            st_min = _safe_parse_minutes(it.get("planned_start"), 540)
            t_min = max(5, int(round(estimate_travel_time_minutes(straight_km) * get_traffic_multiplier(st_min))))
            it["travel_time_to_prev_minutes"] = t_min
            it["travel_distance_meters"] = int(round(road_km * 1000))

        it["visit_order"] = idx
        it.setdefault("status", "planned")
        it.setdefault("is_locked", False)
        if it.get("ai_score") is None and poi.get("ai_score") is not None:
            it["ai_score"] = poi["ai_score"]
        if not it.get("ai_reason") and poi.get("ai_reason"):
            it["ai_reason"] = poi["ai_reason"]
        finalized.append(it)
        prev_coord = coord

    return finalized


def _compute_itinerary_metrics(
    days: List[Dict[str, Any]],
    forecast: Dict[str, Any],
    fallback_center: Tuple[float, float],
) -> Dict[str, float]:
    total_km = 0.0
    total_travel_min = 0
    total_poi_cost = 0.0
    total_utility = 0.0
    total_weather_risk = 0.0
    total_pois = 0

    for day in days:
        day_num = int(day.get("day_number") or 1)
        d_off = max(0, day_num - 1)
        prev_coord: Optional[Tuple[float, float]] = None
        for idx, it in enumerate(day.get("items") or []):
            poi = it.get("poi") or {}
            coord = _poi_coords(poi, fallback_center)
            total_pois += 1

            if idx > 0 and prev_coord is not None:
                straight_km = haversine_distance(prev_coord, coord)
                road_km = straight_km * ROAD_DETOUR_FACTOR
                total_km += road_km
                st_min = _safe_parse_minutes(it.get("planned_start"), 540)
                total_travel_min += max(5, int(round(estimate_travel_time_minutes(straight_km) * get_traffic_multiplier(st_min))))
            prev_coord = coord

            total_poi_cost += float(poi.get("avg_cost_usd") or 0.0)
            score = it.get("ai_score")
            if score is None:
                score = poi.get("ai_score")
            if score is None:
                score = min(10.0, float(poi.get("rating") or 4.5) * 2.0)
            total_utility += float(score)

            st_m = _safe_parse_minutes(it.get("planned_start"), 540)
            en_m = _safe_parse_minutes(it.get("planned_end"), st_m + 60)
            slot_risk = get_slot_weather_risk(forecast, d_off, st_m, en_m)["risk_score"]
            exposure = _outdoor_exposure_weight(poi)
            total_weather_risk += exposure * slot_risk

    total_cost = total_poi_cost + total_km * TRANSIT_USD_PER_KM
    return {
        "total_pois": total_pois,
        "total_km": round(total_km, 2),
        "total_travel_minutes": int(total_travel_min),
        "total_cost_usd": round(total_cost, 2),
        "total_utility": round(total_utility, 2),
        "weather_risk": round(total_weather_risk, 3),
    }


def _compute_diff_summary(
    old_days: List[Dict[str, Any]],
    new_days: List[Dict[str, Any]],
    forecast: Dict[str, Any],
    fallback_center: Tuple[float, float],
    swapped_cross_day: List[Dict[str, Any]],
    frozen_count: int,
    trigger_type: str,
    target_day_number: int,
    delay_minutes: int,
) -> Dict[str, Any]:
    old_m = _compute_itinerary_metrics(old_days, forecast, fallback_center)
    new_m = _compute_itinerary_metrics(new_days, forecast, fallback_center)

    old_poi_map: Dict[int, Tuple[int, str]] = {}
    new_poi_map: Dict[int, Tuple[int, str]] = {}
    old_pairs: Set[Tuple[int, int]] = set()
    new_pairs: Set[Tuple[int, int]] = set()

    for d in old_days:
        dn = int(d.get("day_number") or 1)
        for it in d.get("items") or []:
            pid = int(it["poi_id"])
            old_poi_map[pid] = (dn, str((it.get("poi") or {}).get("name") or f"POI #{pid}"))
            old_pairs.add((dn, pid))

    for d in new_days:
        dn = int(d.get("day_number") or 1)
        for it in d.get("items") or []:
            pid = int(it["poi_id"])
            new_poi_map[pid] = (dn, str((it.get("poi") or {}).get("name") or f"POI #{pid}"))
            new_pairs.add((dn, pid))

    old_ids = set(old_poi_map.keys())
    new_ids = set(new_poi_map.keys())

    added_pois = [
        {"id": pid, "name": new_poi_map[pid][1], "day_number": new_poi_map[pid][0]}
        for pid in sorted(new_ids - old_ids)
    ]
    removed_pois = [
        {"id": pid, "name": old_poi_map[pid][1], "day_number": old_poi_map[pid][0]}
        for pid in sorted(old_ids - new_ids)
    ]

    # Jaccard Stability (Minimal Perturbation)
    union_pois = old_ids | new_ids
    jaccard_pois = (len(old_ids & new_ids) / len(union_pois)) if union_pois else 1.0
    union_pairs = old_pairs | new_pairs
    jaccard_slots = (len(old_pairs & new_pairs) / len(union_pairs)) if union_pairs else 1.0

    # Weighted Jaccard rewards preserving user's chosen destinations (e.g. Cross-Day Swap)
    stability_pct = round(100.0 * (0.70 * jaccard_pois + 0.30 * jaccard_slots), 1)
    poi_retention_pct = round(100.0 * jaccard_pois, 1)

    delta_km = round(new_m["total_km"] - old_m["total_km"], 2)
    delta_minutes = int(new_m["total_travel_minutes"] - old_m["total_travel_minutes"])
    delta_cost_usd = round(new_m["total_cost_usd"] - old_m["total_cost_usd"], 2)
    delta_utility = round(new_m["total_utility"] - old_m["total_utility"], 2)

    risk_before = old_m["weather_risk"]
    risk_after = new_m["weather_risk"]
    risk_reduction_pct = (
        round(100.0 * max(0.0, risk_before - risk_after) / risk_before, 1)
        if risk_before > 1e-6
        else 0.0
    )

    # Quantitative Vietnamese XAI Explanation
    km_sign = "+" if delta_km > 0 else ""
    min_sign = "+" if delta_minutes > 0 else ""
    cost_sign = "+" if delta_cost_usd > 0 else ""

    parts: List[str] = []
    if trigger_type == "weather_rain":
        parts.append(f"Phát hiện nguy cơ mưa cao tại Ngày {target_day_number}.")
        if swapped_cross_day:
            swap_names = ", ".join(
                f"{sw['outdoor_poi']['name']} (N{sw['from_day']}) ⇄ {sw['indoor_poi']['name']} (N{sw['to_day']})"
                for sw in swapped_cross_day[:2]
            )
            parts.append(
                f"Hệ thống ưu tiên hoán đổi chéo ngày ({len(swapped_cross_day)} cặp: {swap_names}) "
                f"để giữ tối đa điểm bạn đã chọn."
            )
        if added_pois:
            parts.append(
                f"Thay thế {len(added_pois)} điểm ngoài trời bằng điểm trong nhà an toàn hơn."
            )
        if risk_reduction_pct > 0:
            parts.append(f"Giảm {risk_reduction_pct:.1f}% rủi ro thời tiết ngoài trời.")
    elif trigger_type == "poi_closed":
        if removed_pois and added_pois:
            parts.append(
                f"Đã thay '{removed_pois[0]['name']}' (đóng cửa) bằng '{added_pois[0]['name']}' "
                f"cùng khu vực tại Ngày {target_day_number}."
            )
        elif removed_pois:
            parts.append(f"Đã loại bỏ điểm đóng cửa '{removed_pois[0]['name']}' tại Ngày {target_day_number}.")
        else:
            parts.append(f"Đã kiểm tra và giữ nguyên các điểm đã khóa/đã đi tại Ngày {target_day_number}.")
    elif trigger_type == "traffic_delay":
        parts.append(
            f"Đã tịnh tiến lịch trình Ngày {target_day_number} theo độ trễ +{delay_minutes} phút "
            f"(đảm bảo không vượt giờ đóng cửa và mốc 22:30)."
        )
        if removed_pois:
            parts.append(f"Cắt gọn {len(removed_pois)} điểm cuối ngày bị trễ khung giờ.")
    else:
        parts.append(f"Đã tái tối ưu lộ trình Ngày {target_day_number} theo trạng thái hiện tại.")

    if frozen_count > 0:
        parts.append(f"Giữ nguyên tuyệt đối {frozen_count} điểm đã đi/đã ghim.")

    parts.append(
        f"Biến động: Δquãng đường {km_sign}{delta_km:.1f} km, Δdi chuyển {min_sign}{delta_minutes} phút, "
        f"Δchi phí {cost_sign}${delta_cost_usd:.1f}, độ ổn định lịch trình {stability_pct:.1f}%."
    )
    xai_explanation = " ".join(parts)

    return {
        "delta_km": delta_km,
        "delta_minutes": delta_minutes,
        "delta_cost_usd": delta_cost_usd,
        "delta_utility": delta_utility,
        "stability_pct": stability_pct,
        "poi_retention_pct": poi_retention_pct,
        "weather_risk_before": risk_before,
        "weather_risk_after": risk_after,
        "risk_reduction_pct": risk_reduction_pct,
        "metrics_before": old_m,
        "metrics_after": new_m,
        "added_pois": added_pois,
        "removed_pois": removed_pois,
        "swapped_cross_day": swapped_cross_day,
        "frozen_count": frozen_count,
        "xai_explanation": xai_explanation,
    }


def replan_trip_itinerary(
    current_days: List[Dict[str, Any]],
    all_candidate_pois: List[Dict[str, Any]],
    trigger_type: str,  # "weather_rain" | "poi_closed" | "traffic_delay" | "manual"
    target_day_number: int = 1,
    closed_poi_id: Optional[int] = None,
    delay_minutes: int = 45,
    city_center: Tuple[float, float] = (16.0544, 108.2022),
    current_time_minutes: Optional[int] = None,
    current_gps: Optional[Tuple[float, float]] = None,
    visited_item_ids: Optional[Sequence[int]] = None,
    locked_item_ids: Optional[Sequence[int]] = None,
    weather_forecast: Optional[Dict[str, Any]] = None,
    simulation_overrides: Optional[Dict[str, Any]] = None,
    mode: str = "apply",  # "preview" | "apply"
    compute_osrm_geometry: bool = True,
) -> Dict[str, Any]:
    """
    Adaptive Multi-Objective Real-time Re-planning Engine (P3).
    """
    t0 = time.perf_counter()

    old_itinerary = copy.deepcopy(current_days)
    working_days = copy.deepcopy(current_days)

    visited_set = {int(x) for x in (visited_item_ids or []) if x is not None}
    locked_set = {int(x) for x in (locked_item_ids or []) if x is not None}
    sim = simulation_overrides or {}

    effective_forecast = _build_effective_forecast(
        weather_forecast=weather_forecast,
        trigger_type=trigger_type,
        target_day_number=target_day_number,
        simulation_overrides=sim,
    )

    # Preserve day IDs & build trip-wide used POI set (prevents ANY cross-day duplicates)
    used_trip_poi_ids: Set[int] = set()
    frozen_total_count = 0
    for d in working_days:
        for it in d.get("items") or []:
            if it.get("poi_id") is not None:
                used_trip_poi_ids.add(int(it["poi_id"]))
            if _is_item_frozen(it, visited_set, locked_set):
                frozen_total_count += 1

    # Enrich candidate pool scores
    cand_map: Dict[int, Dict[str, Any]] = {}
    for c in all_candidate_pois or []:
        if c.get("id") is not None:
            cand_copy = dict(c)
            if cand_copy.get("ai_score") is None:
                cand_copy["ai_score"] = round(min(10.0, float(cand_copy.get("rating") or 4.5) * 2.0), 2)
            cand_map[int(cand_copy["id"])] = cand_copy

    affected_pois: List[str] = []
    swapped_cross_day: List[Dict[str, Any]] = []
    modified_day_numbers: Set[int] = set()

    target_idx = next(
        (i for i, d in enumerate(working_days) if int(d.get("day_number") or 0) == int(target_day_number)),
        None,
    )

    eff_start_pos = current_gps if (current_gps and len(current_gps) == 2) else city_center
    eff_start_min = int(current_time_minutes) if current_time_minutes is not None else DAY_START_MINUTES

    if target_idx is not None:
        target_day = working_days[target_idx]
        target_items = list(target_day.get("items") or [])

        if target_items:
            frozen_target = [it for it in target_items if _is_item_frozen(it, visited_set, locked_set)]
            skipped_target = [
                it for it in target_items if not _is_item_frozen(it, visited_set, locked_set) and _is_item_skipped(it)
            ]
            unfrozen_target = [
                it for it in target_items if not _is_item_frozen(it, visited_set, locked_set) and not _is_item_skipped(it)
            ]

            frozen_target_sorted = sorted(
                frozen_target, key=lambda x: _safe_parse_minutes(x.get("planned_start"), 510)
            )
            target_free_windows = _compute_free_windows(frozen_target_sorted, eff_start_pos, eff_start_min)

            if trigger_type == "weather_rain":
                rain_slot = str(sim.get("rain_slot") or "all_day").strip().lower()
                specific_rain_window: Optional[Tuple[int, int]] = (
                    _slot_label_range(rain_slot)
                    if rain_slot in ("morning", "noon", "afternoon", "evening")
                    else None
                )

                # Identify drier alternative days for Cross-Day Swap
                drier_day_indices: List[int] = []
                for idx_other, d_other in enumerate(working_days):
                    if idx_other == target_idx:
                        continue
                    other_dn = int(d_other.get("day_number") or (idx_other + 1))
                    if _day_avg_weather_risk(effective_forecast, other_dn) < 0.45:
                        drier_day_indices.append(idx_other)
                drier_day_indices.sort(
                    key=lambda ix: _day_avg_weather_risk(effective_forecast, int(working_days[ix].get("day_number") or (ix + 1)))
                )

                # Track per-other-day frozen/skipped/unfrozen items and free windows for feasible swaps
                other_day_state: Dict[int, Dict[str, Any]] = {}
                for ix in drier_day_indices:
                    o_items = list(working_days[ix].get("items") or [])
                    o_frozen = [it for it in o_items if _is_item_frozen(it, visited_set, locked_set)]
                    o_skipped = [
                        it for it in o_items if not _is_item_frozen(it, visited_set, locked_set) and _is_item_skipped(it)
                    ]
                    o_unfrozen = [
                        it for it in o_items if not _is_item_frozen(it, visited_set, locked_set) and not _is_item_skipped(it)
                    ]
                    o_frozen_sorted = sorted(
                        o_frozen, key=lambda x: _safe_parse_minutes(x.get("planned_start"), 510)
                    )
                    other_day_state[ix] = {
                        "frozen": o_frozen,
                        "skipped": o_skipped,
                        "unfrozen": o_unfrozen,
                        "free_windows": _compute_free_windows(o_frozen_sorted, city_center, DAY_START_MINUTES),
                    }

                new_unfrozen_target_pois: List[Dict[str, Any]] = []
                swapped_other_indices: Set[int] = set()

                for it in unfrozen_target:
                    poi = _extract_poi_with_item_meta(it)
                    if is_outdoor_poi(poi) and _item_exposed_to_rain_slot(it, rain_slot):
                        # Priority 1: Cross-Day Swap with an unfrozen indoor POI on a drier day
                        # ONLY commit swap when BOTH POIs can feasibly fit in their destination day windows!
                        did_cross_swap = False
                        for ix in drier_day_indices:
                            o_unfrozen = other_day_state[ix]["unfrozen"]
                            o_windows = other_day_state[ix]["free_windows"]
                            if not _poi_fits_in_windows(
                                poi,
                                o_windows,
                                has_frozen_prefix=bool(other_day_state[ix]["frozen"]),
                            ):
                                continue

                            # Prefer strictly indoor that fits target_day's remaining windows, then non-outdoor ('both')
                            indoor_slot_idx = next(
                                (
                                    j
                                    for j, oit in enumerate(o_unfrozen)
                                    if is_strictly_indoor_poi(oit["poi"])
                                    and _poi_fits_in_windows(
                                        oit["poi"],
                                        target_free_windows,
                                        has_frozen_prefix=bool(frozen_target),
                                    )
                                ),
                                None,
                            )
                            if indoor_slot_idx is None:
                                indoor_slot_idx = next(
                                    (
                                        j
                                        for j, oit in enumerate(o_unfrozen)
                                        if not is_outdoor_poi(oit["poi"])
                                        and _poi_fits_in_windows(
                                            oit["poi"],
                                            target_free_windows,
                                            has_frozen_prefix=bool(frozen_target),
                                        )
                                    ),
                                    None,
                                )
                            if indoor_slot_idx is not None:
                                indoor_item = o_unfrozen.pop(indoor_slot_idx)
                                indoor_poi = _extract_poi_with_item_meta(indoor_item)
                                # Move outdoor POI to the drier day
                                o_unfrozen.append(copy.deepcopy(it))
                                new_unfrozen_target_pois.append(indoor_poi)

                                other_dn = int(working_days[ix].get("day_number") or (ix + 1))
                                swapped_cross_day.append(
                                    {
                                        "from_day": int(target_day_number),
                                        "to_day": other_dn,
                                        "outdoor_poi": {"id": int(poi["id"]), "name": poi.get("name")},
                                        "indoor_poi": {"id": int(indoor_poi["id"]), "name": indoor_poi.get("name")},
                                    }
                                )
                                affected_pois.append(
                                    f"Hoán đổi chéo ngày: {poi.get('name')} (Ngày {target_day_number}) ⇄ {indoor_poi.get('name')} (Ngày {other_dn})"
                                )
                                swapped_other_indices.add(ix)
                                did_cross_swap = True
                                break

                        if did_cross_swap:
                            continue

                        # Priority 2: External indoor replacement (strictly non-duplicate & time-window feasible)
                        curr_coord = _poi_coords(poi, eff_start_pos)
                        indoor_candidates = [
                            cand
                            for cid, cand in cand_map.items()
                            if cid not in used_trip_poi_ids and not is_outdoor_poi(cand)
                        ]
                        feasible_indoor = [
                            cand
                            for cand in indoor_candidates
                            if _poi_fits_in_windows(
                                cand,
                                target_free_windows,
                                has_frozen_prefix=bool(frozen_target),
                            )
                        ]
                        pool_to_rank = feasible_indoor or indoor_candidates
                        if pool_to_rank:
                            # Prefer strictly indoor, then nearby & high ai_score
                            pool_to_rank.sort(
                                key=lambda c: (
                                    0 if is_strictly_indoor_poi(c) else 1,
                                    haversine_distance(curr_coord, _poi_coords(c, curr_coord))
                                    - float(c.get("ai_score") or 7.0) * 0.45,
                                )
                            )
                            replacement = dict(pool_to_rank[0])
                            used_trip_poi_ids.discard(int(poi["id"]))
                            used_trip_poi_ids.add(int(replacement["id"]))
                            new_unfrozen_target_pois.append(replacement)
                            affected_pois.append(f"{poi.get('name')} ➔ {replacement.get('name')} (Trong nhà)")
                        else:
                            new_unfrozen_target_pois.append(poi)
                    else:
                        new_unfrozen_target_pois.append(poi)

                # Re-schedule target day preserving frozen & skipped items (and keeping outdoor POIs out of rain_window)
                target_day["items"] = _schedule_day_preserving_frozen(
                    day_number=int(target_day_number),
                    frozen_items=frozen_target,
                    movable_pois=new_unfrozen_target_pois,
                    start_pos=eff_start_pos,
                    start_time_minutes=eff_start_min,
                    rain_window=specific_rain_window,
                    skipped_items=skipped_target,
                )
                modified_day_numbers.add(int(target_day_number))

                # Re-schedule any drier days that participated in Cross-Day Swap
                for ix in swapped_other_indices:
                    o_day = working_days[ix]
                    o_dn = int(o_day.get("day_number") or (ix + 1))
                    o_frozen = other_day_state[ix]["frozen"]
                    o_skipped = other_day_state[ix]["skipped"]
                    o_movable_pois = [_extract_poi_with_item_meta(oit) for oit in other_day_state[ix]["unfrozen"]]
                    o_day["items"] = _schedule_day_preserving_frozen(
                        day_number=o_dn,
                        frozen_items=o_frozen,
                        movable_pois=o_movable_pois,
                        start_pos=city_center,
                        start_time_minutes=DAY_START_MINUTES,
                        skipped_items=o_skipped,
                    )
                    modified_day_numbers.add(o_dn)

                # Reconcile swapped_cross_day so it only reports swaps where BOTH POIs were actually scheduled
                if swapped_cross_day:
                    day_poi_sets = {
                        int(d.get("day_number") or 0): {int(it["poi_id"]) for it in (d.get("items") or [])}
                        for d in working_days
                    }
                    swapped_cross_day = [
                        sw
                        for sw in swapped_cross_day
                        if int(sw["outdoor_poi"]["id"]) in day_poi_sets.get(int(sw["to_day"]), set())
                        and int(sw["indoor_poi"]["id"]) in day_poi_sets.get(int(sw["from_day"]), set())
                    ]

            elif trigger_type == "poi_closed":
                # Frozen items (visited / is_locked) are strictly protected
                target_closed_id: Optional[int] = int(closed_poi_id) if closed_poi_id is not None else None
                if target_closed_id is None and unfrozen_target:
                    target_closed_id = int(unfrozen_target[0]["poi_id"])

                new_unfrozen_pois: List[Dict[str, Any]] = []
                for it in unfrozen_target:
                    if target_closed_id is not None and int(it["poi_id"]) == target_closed_id:
                        closed_p = it["poi"]
                        closed_cat = str(closed_p.get("category") or "").lower()
                        affected_pois.append(f"Đóng cửa: {closed_p.get('name')}")
                        used_trip_poi_ids.discard(target_closed_id)

                        candidates = [
                            cand
                            for cid, cand in cand_map.items()
                            if cid not in used_trip_poi_ids and cid != target_closed_id
                        ]
                        feasible_cands = [
                            cand
                            for cand in candidates
                            if _poi_fits_in_windows(
                                cand,
                                target_free_windows,
                                has_frozen_prefix=bool(frozen_target),
                            )
                        ]
                        rank_pool = feasible_cands or candidates
                        if rank_pool:
                            closed_coord = _poi_coords(closed_p, eff_start_pos)
                            rank_pool.sort(
                                key=lambda c: (
                                    0 if str(c.get("category") or "").lower() == closed_cat else 1,
                                    haversine_distance(closed_coord, _poi_coords(c, closed_coord))
                                    - float(c.get("ai_score") or 7.0) * 0.35,
                                )
                            )
                            replacement = dict(rank_pool[0])
                            used_trip_poi_ids.add(int(replacement["id"]))
                            new_unfrozen_pois.append(replacement)
                            affected_pois.append(f"Thay thế: {replacement.get('name')}")
                    else:
                        new_unfrozen_pois.append(_extract_poi_with_item_meta(it))

                target_day["items"] = _schedule_day_preserving_frozen(
                    day_number=int(target_day_number),
                    frozen_items=frozen_target,
                    movable_pois=new_unfrozen_pois,
                    start_pos=eff_start_pos,
                    start_time_minutes=eff_start_min,
                    skipped_items=skipped_target,
                )
                modified_day_numbers.add(int(target_day_number))

            elif trigger_type == "traffic_delay":
                # Midnight-safe sequential shift for unfrozen items, preserving frozen & skipped items
                # Respects current_time_minutes (never schedules upcoming stops in the past)
                # and enforces realistic travel-time buffers both BEFORE and AFTER locked stops.
                shift = max(0, int(delay_minutes))
                frozen_intervals = sorted(
                    [
                        (
                            _safe_parse_minutes(f.get("planned_start"), 510),
                            max(
                                _safe_parse_minutes(f.get("planned_start"), 510) + 15,
                                _safe_parse_minutes(f.get("planned_end"), 600),
                            ),
                            _poi_coords(f.get("poi") or {}, eff_start_pos),
                        )
                        for f in frozen_target
                    ],
                    key=lambda x: x[0],
                )

                shifted_unfrozen: List[Dict[str, Any]] = []
                live_floor_m = int(current_time_minutes) if current_time_minutes is not None else 0
                prev_end_m = live_floor_m
                prev_coord = eff_start_pos
                has_upcoming_prev = False

                for it in unfrozen_target:
                    poi = it.get("poi") or {}
                    poi_coord = _poi_coords(poi, prev_coord)
                    orig_start_m = _safe_parse_minutes(it.get("planned_start"), 510)
                    orig_end_m = _safe_parse_minutes(it.get("planned_end"), orig_start_m + 60)
                    dur_m = max(15, orig_end_m - orig_start_m)
                    poi_open_m, poi_close_m = get_poi_open_close_minutes(poi, DAY_START_MINUTES, DAY_END_MINUTES)

                    # Items already finished before current_time stay untouched without pulling live_floor backwards
                    if current_time_minutes is not None and orig_end_m <= current_time_minutes:
                        new_start_m = orig_start_m
                        new_end_m = orig_end_m
                        shifted_item = copy.deepcopy(it)
                        shifted_item["planned_start"] = format_minutes_to_time(new_start_m)
                        shifted_item["planned_end"] = format_minutes_to_time(new_end_m)
                        shifted_unfrozen.append(shifted_item)
                        prev_end_m = max(prev_end_m, new_end_m)
                        if not (current_gps and len(current_gps) == 2):
                            prev_coord = poi_coord
                        continue

                    # Upcoming unfrozen stop: compute realistic travel time from previous stop / live GPS
                    if has_upcoming_prev or (current_gps and len(current_gps) == 2):
                        travel_buf = _travel_minutes_between(prev_coord, poi_coord, max(prev_end_m, live_floor_m))
                    else:
                        travel_buf = 0

                    new_start_m = max(orig_start_m + shift, prev_end_m + travel_buf, live_floor_m, poi_open_m)

                    # Iteratively resolve conflicts with ANY frozen interval (including travel INTO & OUT OF frozen stop)
                    for _ in range(len(frozen_intervals) + 1):
                        pushed = False
                        for f_st, f_en, f_coord in frozen_intervals:
                            t_to_frozen = _travel_minutes_between(poi_coord, f_coord, new_start_m + dur_m)
                            t_from_frozen = _travel_minutes_between(f_coord, poi_coord, f_en)
                            # Conflict if stop overlaps [f_st - t_to_frozen, f_en + t_from_frozen]
                            if new_start_m < (f_en + t_from_frozen) and (new_start_m + dur_m + t_to_frozen) > f_st:
                                new_start_m = max(new_start_m, f_en + t_from_frozen, poi_open_m)
                                pushed = True
                        if not pushed:
                            break

                    new_end_m = new_start_m + dur_m

                    # Strict midnight-safe & closing-time check (NEVER % 24 before comparison!)
                    if new_start_m >= 1440 or new_end_m > DAY_END_MINUTES or new_end_m > min(poi_close_m, DAY_END_MINUTES):
                        affected_pois.append(
                            f"Cắt bớt do quá muộn (>{format_minutes_to_time(min(poi_close_m, DAY_END_MINUTES))}): {poi.get('name')}"
                        )
                        continue

                    shifted_item = copy.deepcopy(it)
                    shifted_item["planned_start"] = format_minutes_to_time(new_start_m)
                    shifted_item["planned_end"] = format_minutes_to_time(new_end_m)
                    shifted_unfrozen.append(shifted_item)
                    prev_end_m = new_end_m
                    prev_coord = poi_coord
                    has_upcoming_prev = True

                combined = copy.deepcopy(frozen_target) + shifted_unfrozen + copy.deepcopy(skipped_target)
                combined.sort(key=lambda x: _safe_parse_minutes(x.get("planned_start"), 510))
                target_day["items"] = _finalize_day_items(combined, eff_start_pos)
                modified_day_numbers.add(int(target_day_number))

            else:
                # Manual / live re-optimization preserving frozen & skipped items
                unfrozen_pois = [_extract_poi_with_item_meta(it) for it in unfrozen_target]
                target_day["items"] = _schedule_day_preserving_frozen(
                    day_number=int(target_day_number),
                    frozen_items=frozen_target,
                    movable_pois=unfrozen_pois,
                    start_pos=eff_start_pos,
                    start_time_minutes=eff_start_min,
                    skipped_items=skipped_target,
                )
                modified_day_numbers.add(int(target_day_number))

    # Recompute OSRM/fallback route geometry for modified days (preserve original day `id`)
    for day in working_days:
        dn = int(day.get("day_number") or 1)
        if dn in modified_day_numbers or not day.get("route_geometry"):
            coords = [
                _poi_coords(it.get("poi") or {}, city_center)
                for it in (day.get("items") or [])
            ]
            if len(coords) >= 2 and compute_osrm_geometry:
                day["route_geometry"] = get_route_geometry(coords)
            else:
                day["route_geometry"] = [[lat, lon] for lat, lon in coords]

    diff_summary = _compute_diff_summary(
        old_days=old_itinerary,
        new_days=working_days,
        forecast=effective_forecast,
        fallback_center=city_center,
        swapped_cross_day=swapped_cross_day,
        frozen_count=frozen_total_count,
        trigger_type=trigger_type,
        target_day_number=int(target_day_number),
        delay_minutes=int(delay_minutes),
    )

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    proposal_id = str(uuid.uuid4())

    return {
        "proposal_id": proposal_id,
        "mode": mode,
        "trigger_type": trigger_type,
        "target_day_number": int(target_day_number),
        "days": working_days,
        "old_itinerary": old_itinerary,
        "new_itinerary": working_days,
        "diff_summary": diff_summary,
        "explanation": diff_summary["xai_explanation"],
        "affected_pois": affected_pois,
        "replan_latency_ms": latency_ms,
    }
