from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.geo import parse_wkb_point
from app.core.supabase import get_supabase_client
from app.data.vietnam_provinces_2025 import (
    get_city_query_variants,
    normalize_place_text,
    resolve_province,
)
from app.services.ai_agent import extract_user_intent
from app.services.benchmark import benchmark_greedy_vs_ortools
from app.services.fallback_store import (
    append_local_replan_event,
    delete_replan_proposal,
    enrich_poi_with_v2_metadata,
    get_curated_pois_for_city,
    get_fallback_trip,
    get_local_poi_by_id,
    get_local_replan_events,
    get_replan_proposal,
    pop_latest_undoable_replan_event,
    save_fallback_trip,
    save_replan_proposal,
)
from app.services.mo_optimizer import (
    DEFAULT_WEIGHTS,
    optimize_trip_mo_nsga2,
    select_by_weights,
)
from app.services.optimizer import schedule_multi_day_trip
from app.services.recommender import recommend_pois
from app.services.replanner import replan_trip_itinerary
from app.services.routing import get_route_geometry
from app.services.weather import get_current_weather, get_weather_forecast

router = APIRouter(prefix="/trips", tags=["Trips"])


class ObjectiveWeights(BaseModel):
    experience: float = Field(0.35, ge=0.0, le=1.0)
    travel: float = Field(0.25, ge=0.0, le=1.0)
    cost: float = Field(0.20, ge=0.0, le=1.0)
    comfort: float = Field(0.20, ge=0.0, le=1.0)


class PlanTripRequest(BaseModel):
    # Supports both structured builder payload AND optional free-text prompt
    user_prompt: Optional[str] = None
    city: Optional[str] = None
    sub_area: Optional[str] = None
    num_days: Optional[int] = Field(None, ge=1, le=7)
    budget_usd: Optional[float] = Field(None, ge=0)
    budget_vnd: Optional[int] = Field(None, ge=0)
    group_type: Optional[str] = None
    travel_style: Optional[List[str]] = None
    pace: Optional[str] = "balanced"  # relaxed | balanced | packed
    must_visit: Optional[List[str]] = None
    avoid: Optional[List[str]] = None
    objective_weights: Optional[ObjectiveWeights] = None
    user_id: Optional[str] = None
    use_llm_rerank: Optional[bool] = True


class ReplanTripRequest(BaseModel):
    trigger_type: str  # "weather_rain" | "poi_closed" | "traffic_delay" | "manual"
    day_number: Optional[int] = 1
    closed_poi_id: Optional[int] = None
    delay_minutes: Optional[int] = 45
    mode: str = "apply"  # "preview" | "apply"
    current_time_minutes: Optional[int] = None
    current_gps: Optional[List[float]] = None  # [lat, lon]
    visited_item_ids: Optional[List[int]] = None
    locked_item_ids: Optional[List[int]] = None
    simulation_overrides: Optional[Dict[str, Any]] = None


class ApplyReplanRequest(BaseModel):
    proposal_id: str = Field(..., min_length=1)


class UndoReplanRequest(BaseModel):
    event_id: Optional[str] = None


class UpdateItemInput(BaseModel):
    id: Optional[int] = None
    poi_id: int
    poi: Optional[Dict[str, Any]] = None
    visit_order: int = Field(..., ge=1)
    planned_start: str = "08:30"
    planned_end: str = "10:00"
    travel_time_to_prev_minutes: int = 0
    travel_distance_meters: int = 0
    status: str = "planned"  # planned | visited | skipped
    is_locked: bool = False
    actual_start: Optional[str] = None
    actual_end: Optional[str] = None
    ai_score: Optional[float] = None
    ai_reason: Optional[str] = None


class UpdateDayInput(BaseModel):
    id: Optional[int] = None
    day_number: int = Field(..., ge=1, le=7)
    date: Optional[str] = None
    items: List[UpdateItemInput] = []
    route_geometry: Optional[List[List[float]]] = None


class UpdateTripDaysRequest(BaseModel):
    days: List[UpdateDayInput]


class PatchItineraryItemRequest(BaseModel):
    status: Optional[str] = None  # planned | visited | skipped
    is_locked: Optional[bool] = None
    actual_start: Optional[str] = None
    actual_end: Optional[str] = None
    planned_start: Optional[str] = None
    planned_end: Optional[str] = None
    visit_order: Optional[int] = Field(None, ge=1)


class ItineraryItemResponse(BaseModel):
    id: Optional[int] = None
    poi_id: int
    poi: Dict[str, Any]
    visit_order: int
    planned_start: str
    planned_end: str
    travel_time_to_prev_minutes: int
    travel_distance_meters: Optional[int] = 0
    status: str = "planned"
    is_locked: bool = False
    actual_start: Optional[str] = None
    actual_end: Optional[str] = None
    ai_score: Optional[float] = None
    ai_reason: Optional[str] = None


class ItineraryDayResponse(BaseModel):
    id: Optional[int] = None
    day_number: int
    items: List[ItineraryItemResponse]
    route_geometry: Optional[List[List[float]]] = None


class SelectParetoRequest(BaseModel):
    solution_id: Optional[str] = None
    weights: Optional[ObjectiveWeights] = None


class PlanTripResponse(BaseModel):
    trip_id: Optional[str] = None
    city: str
    sub_area: Optional[str] = None
    num_days: int
    intent: Dict[str, Any]
    days: List[ItineraryDayResponse]
    recommended_pois: List[Dict[str, Any]]
    pareto_solutions: List[Dict[str, Any]] = []
    selected_solution_id: Optional[str] = None
    objective_weights: Dict[str, float] = Field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    objective_metrics: Dict[str, Any] = Field(default_factory=dict)
    hypervolume: float = 0.0


_TRIP_V2_ONLY_COLUMNS = (
    "pareto_solutions",
    "selected_solution_id",
    "objective_weights",
    "objective_metrics",
)
_ITEM_V1_COLUMNS = (
    "status",
    "planned_start",
    "planned_end",
    "visit_order",
    "travel_time_to_prev_minutes",
)


def _merge_v2_item_fields_from_cache(days: List[Dict[str, Any]], fb_cache: Dict[str, Any]) -> None:
    """
    Merge v2-only itinerary_item fields (`is_locked`, `actual_start`, `actual_end`,
    `travel_distance_meters`, `ai_score`, `ai_reason`) from local fallback cache
    when reading a trip persisted on Supabase v1 schema.
    """
    fb_by_id: Dict[int, Dict[str, Any]] = {}
    fb_by_day_poi: Dict[tuple, Dict[str, Any]] = {}
    for fday in fb_cache.get("days", []):
        for fit in fday.get("items", []):
            if fit.get("id") is not None:
                try:
                    fb_by_id[int(fit["id"])] = fit
                except (TypeError, ValueError):
                    pass
            fb_by_day_poi[(fday.get("day_number"), fit.get("poi_id"))] = fit

    for day in days:
        for it in day.get("items", []):
            fb_match = None
            if it.get("id") is not None:
                try:
                    fb_match = fb_by_id.get(int(it["id"]))
                except (TypeError, ValueError):
                    fb_match = None
            if fb_match is None:
                fb_match = fb_by_day_poi.get((day.get("day_number"), it.get("poi_id")))
            if not fb_match:
                continue
            if not it.get("is_locked") and fb_match.get("is_locked"):
                it["is_locked"] = True
            if not it.get("actual_start") and fb_match.get("actual_start"):
                it["actual_start"] = fb_match["actual_start"]
            if not it.get("actual_end") and fb_match.get("actual_end"):
                it["actual_end"] = fb_match["actual_end"]
            if not it.get("travel_distance_meters") and fb_match.get("travel_distance_meters"):
                it["travel_distance_meters"] = fb_match["travel_distance_meters"]
            if it.get("ai_score") is None and fb_match.get("ai_score") is not None:
                it["ai_score"] = fb_match["ai_score"]
            if not it.get("ai_reason") and fb_match.get("ai_reason"):
                it["ai_reason"] = fb_match["ai_reason"]


def _is_valid_uuid(val: Optional[str]) -> bool:
    if not val:
        return False
    try:
        uuid.UUID(str(val))
        return True
    except (ValueError, TypeError):
        return False


def _is_missing_column_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        "42703" in msg
        or "pgrst204" in msg
        or ("column" in msg and ("does not exist" in msg or "schema cache" in msg))
    )


def _is_fk_or_profile_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "23503" in msg or "foreign key" in msg or "profiles" in msg


def _all_itinerary_pois_from_supabase(days: List[Dict[str, Any]]) -> bool:
    """
    Return True only when there is at least one scheduled item AND every item's POI
    originates from Supabase (`_data_source == 'supabase'`), preventing `poi_id`
    drift or empty trips when running on local fallback POIs.
    """
    has_items = False
    for day in days:
        for it in day.get("items", []):
            has_items = True
            poi = it.get("poi")
            if not isinstance(poi, dict) or poi.get("_data_source") != "supabase":
                return False
    return has_items


def _has_local_only_pois(days: List[Dict[str, Any]]) -> bool:
    for day in days:
        for it in day.get("items", []):
            poi = it.get("poi")
            if isinstance(poi, dict) and poi.get("_data_source") == "local":
                return True
    return False


def _resolve_safe_db_user_id(client: Any, user_id: Optional[str]) -> Optional[str]:
    """
    Validate UUID syntax and verify existence in `profiles` before assigning
    `trips.user_id` so v1/v2 Supabase instances without a matching profile row
    never fail with a foreign-key violation.
    """
    if not _is_valid_uuid(user_id):
        return None
    uid_str = str(user_id).strip()
    if client is None:
        return None
    try:
        prof = client.table("profiles").select("id").eq("id", uid_str).limit(1).execute()
        if prof.data:
            return uid_str
    except Exception as exc:
        print(f"[Trips] Could not verify profiles row for user_id '{uid_str}': {exc}")
    return None


def _insert_trip_compat(client: Any, full_record: Dict[str, Any]) -> tuple[Optional[str], bool]:
    """
    Insert a trip into Supabase supporting both v2 and v1 `trips` schemas.
    Returns `(trip_id, used_v1_schema)`.
    """
    try:
        created = client.table("trips").insert(full_record).execute()
        if created.data:
            return str(created.data[0]["id"]), False
        return None, False
    except Exception as exc:
        if _is_missing_column_error(exc):
            v1_record = {k: v for k, v in full_record.items() if k not in _TRIP_V2_ONLY_COLUMNS}
            try:
                created = client.table("trips").insert(v1_record).execute()
                if created.data:
                    return str(created.data[0]["id"]), True
                return None, True
            except Exception as exc_v1:
                if _is_fk_or_profile_error(exc_v1) and "user_id" in v1_record:
                    v1_anon = {k: v for k, v in v1_record.items() if k != "user_id"}
                    created = client.table("trips").insert(v1_anon).execute()
                    if created.data:
                        return str(created.data[0]["id"]), True
                raise
        if _is_fk_or_profile_error(exc) and "user_id" in full_record:
            anon_record = {k: v for k, v in full_record.items() if k != "user_id"}
            return _insert_trip_compat(client, anon_record)
        raise


def _update_trip_compat(client: Any, trip_id: str, updates: Dict[str, Any]) -> bool:
    """Update `trips` with automatic fallback to v1 core columns on missing v2 column errors."""
    try:
        client.table("trips").update(updates).eq("id", trip_id).execute()
        return False
    except Exception as exc:
        if _is_missing_column_error(exc):
            v1_updates = {k: v for k, v in updates.items() if k not in _TRIP_V2_ONLY_COLUMNS}
            if v1_updates:
                client.table("trips").update(v1_updates).eq("id", trip_id).execute()
            return True
        raise


def _insert_itinerary_items_compat(client: Any, day_id: Any, items: List[Dict[str, Any]]) -> Any:
    """Insert `itinerary_items` using v2 columns with seamless fallback to v1 schema."""
    if not items:
        return None
    v2_records = [
        {
            "day_id": day_id,
            "poi_id": it["poi_id"],
            "visit_order": it["visit_order"],
            "planned_start": it["planned_start"],
            "planned_end": it["planned_end"],
            "travel_time_to_prev_minutes": it.get("travel_time_to_prev_minutes", 0),
            "travel_distance_meters": it.get("travel_distance_meters", 0),
            "status": it.get("status", "planned"),
            "is_locked": bool(it.get("is_locked", False)),
            "actual_start": it.get("actual_start") or None,
            "actual_end": it.get("actual_end") or None,
            "ai_score": it.get("ai_score") or (it.get("poi") or {}).get("ai_score"),
            "ai_reason": it.get("ai_reason") or (it.get("poi") or {}).get("ai_reason"),
        }
        for it in items
    ]
    try:
        return client.table("itinerary_items").insert(v2_records).execute()
    except Exception as exc:
        if _is_missing_column_error(exc):
            v1_records = [
                {
                    "day_id": day_id,
                    "poi_id": it["poi_id"],
                    "visit_order": it["visit_order"],
                    "planned_start": it["planned_start"],
                    "planned_end": it["planned_end"],
                    "travel_time_to_prev_minutes": it.get("travel_time_to_prev_minutes", 0),
                    "status": it.get("status", "planned"),
                }
                for it in items
            ]
            return client.table("itinerary_items").insert(v1_records).execute()
        raise


def _fetch_city_pois(
    canonical_city: str,
    sub_area: Optional[str],
    default_center: tuple[float, float],
) -> List[Dict[str, Any]]:
    """
    Fetch candidate POIs strictly for `canonical_city` (NO cross-city fallback!).
    Queries Supabase first using both canonical ('TP. X') and legacy short ('X')
    city variants; falls back to the 1,020-POI Vietnam dataset if DB is offline
    or doesn't yet have rows for this province.
    """
    client = get_supabase_client()
    pois: List[Dict[str, Any]] = []
    city_variants = get_city_query_variants(canonical_city)

    if client is not None and city_variants:
        try:
            query = client.table("pois").select("*")
            query = (
                query.in_("city", city_variants)
                if len(city_variants) > 1
                else query.eq("city", city_variants[0])
            )
            db_res = query.execute()
            raw_pois = db_res.data or []
            for row in raw_pois:
                lat_lon = parse_wkb_point(row.get("location"))
                lat, lon = lat_lon if lat_lon else default_center
                enriched = enrich_poi_with_v2_metadata({**row, "latitude": lat, "longitude": lon})
                enriched["_data_source"] = "supabase"
                pois.append(enriched)
        except Exception as e:
            print(f"[Trips] Supabase POI query failed for '{canonical_city}': {e}")

    if not pois:
        pois = get_curated_pois_for_city(canonical_city, sub_area=sub_area)
    elif sub_area:
        norm_sub = normalize_place_text(sub_area)
        sub_first = [p for p in pois if norm_sub in normalize_place_text(p.get("sub_area") or "")]
        others = [p for p in pois if norm_sub not in normalize_place_text(p.get("sub_area") or "")]
        pois = sub_first + others

    return pois


def _touch_trip_updated_at(client: Any, trip_id: str) -> str:
    now_iso = datetime.now(timezone.utc).isoformat()
    if client is not None:
        try:
            client.table("trips").update({"updated_at": now_iso}).eq("id", trip_id).execute()
        except Exception:
            pass
    return now_iso


def _recompute_route_geometry(items: List[Dict[str, Any]]) -> List[List[float]]:
    coords = []
    for it in items:
        poi = it.get("poi") or {}
        lat = poi.get("latitude")
        lon = poi.get("longitude")
        if lat is not None and lon is not None:
            coords.append((float(lat), float(lon)))
    if len(coords) >= 2:
        return get_route_geometry(coords)
    return [[lat, lon] for lat, lon in coords]


@router.post("/plan", response_model=PlanTripResponse)
def plan_trip_with_ai_and_optimizer(payload: PlanTripRequest):
    """
    End-to-End Trip Planning Pipeline supporting both Structured Builder payloads
    and Free-Text prompts across all 34 Vietnam provinces (2025).
    """
    has_structured = bool(payload.city or payload.num_days or payload.travel_style)
    has_prompt = bool(payload.user_prompt and payload.user_prompt.strip())

    if not has_structured and not has_prompt:
        raise HTTPException(
            status_code=400,
            detail="Vui lòng chọn điểm đến/tiêu chí hoặc nhập mô tả yêu cầu chuyến đi.",
        )

    # Step 1: Build intent cleanly from structured payload, only calling LLM extraction when needed
    intent: Dict[str, Any] = {}
    if has_prompt and not (payload.city and payload.num_days is not None and payload.travel_style is not None):
        try:
            intent = extract_user_intent(payload.user_prompt or "")
        except Exception as e:
            print(f"[Trips] Intent extraction fallback: {e}")
            intent = {}

    # Resolve destination across 34 provinces + tourist aliases
    resolved = None
    if payload.city:
        resolved = resolve_province(payload.city)
    else:
        for candidate_text in (intent.get("city"), payload.user_prompt):
            if candidate_text:
                resolved = resolve_province(candidate_text)
                if resolved:
                    break

    if resolved:
        target_city = resolved["city"]
        target_sub_area = payload.sub_area or resolved.get("sub_area") or intent.get("sub_area")
        province_center = (
            float(resolved["province"]["center_lat"]),
            float(resolved["province"]["center_lon"]),
        )
    else:
        target_city = (payload.city or intent.get("city") or "").strip()
        target_sub_area = payload.sub_area
        province_center = (16.0544, 108.2022)

    if not target_city:
        raise HTTPException(
            status_code=400,
            detail="Không xác định được tỉnh/thành phố điểm đến. Vui lòng chọn một trong 34 tỉnh/thành Việt Nam.",
        )

    raw_days = payload.num_days if payload.num_days is not None else intent.get("num_days", 2)
    num_days = max(1, min(int(raw_days or 2), 7))

    budget_usd = payload.budget_usd
    if budget_usd is None and payload.budget_vnd is not None:
        budget_usd = round(payload.budget_vnd / 25000.0, 2)
    if budget_usd is None:
        budget_usd = float(intent.get("budget_usd", 120.0) or 120.0)

    weights_dict = (
        payload.objective_weights.model_dump()
        if payload.objective_weights
        else {"experience": 0.35, "travel": 0.25, "cost": 0.20, "comfort": 0.20}
    )

    merged_intent: Dict[str, Any] = {
        "city": target_city,
        "sub_area": target_sub_area,
        "num_days": num_days,
        "budget_usd": budget_usd,
        "travel_style": payload.travel_style if payload.travel_style is not None else intent.get("travel_style", ["heritage", "street_food"]),
        "group_type": payload.group_type or intent.get("group_type", "couple"),
        "pace": payload.pace or intent.get("pace", "balanced"),
        "must_visit": payload.must_visit if payload.must_visit is not None else intent.get("must_visit", []),
        "avoid": payload.avoid if payload.avoid is not None else intent.get("avoid", []),
        "objective_weights": weights_dict,
        "summary": (payload.user_prompt or intent.get("summary") or f"Lịch trình {num_days} ngày khám phá {target_city}")[:240],
    }

    # Step 2: Fetch POIs strictly for target_city (NO cross-city fallback!)
    pois = _fetch_city_pois(target_city, target_sub_area, province_center)
    if not pois:
        raise HTTPException(
            status_code=404,
            detail=f"Hiện chưa có dữ liệu địa điểm cho '{target_city}'. Vui lòng chọn một trong 34 tỉnh/thành phố Việt Nam.",
        )

    # Step 2.5: Fetch 5-day / 3-hour weather forecast for Stage 2 context scoring & MO-TOPTW
    weather_ctx: Optional[Dict[str, Any]] = None
    try:
        weather_ctx = get_weather_forecast(target_city)
    except Exception:
        try:
            weather_ctx = get_current_weather(target_city)
        except Exception:
            weather_ctx = None

    # Step 3: 3-Stage Hybrid Intelligent Recommender (pgvector/FastEmbed -> 5-factor -> Top-K LLM Rerank)
    merged_intent["user_prompt"] = payload.user_prompt or merged_intent.get("summary") or ""
    try:
        scored_pois = recommend_pois(
            city=target_city,
            intent=merged_intent,
            candidate_pois=pois,
            user_id=payload.user_id,
            weather_context=weather_ctx,
            sub_area=target_sub_area,
            top_k_rerank=25,
            use_llm_rerank=bool(payload.use_llm_rerank if payload.use_llm_rerank is not None else True),
        )
    except Exception as rec_err:
        print(f"[Trips] Hybrid recommender fallback: {rec_err}")
        scored_pois = []

    if not scored_pois:
        scored_pois = [
            {
                **p,
                "ai_score": round(min(10.0, float(p.get("rating") or 4.5) * 2.0), 1),
                "ai_reason": p.get("description_vi") or "Địa điểm nổi bật",
            }
            for p in sorted(pois, key=lambda x: float(x.get("rating") or 0), reverse=True)
        ]

    # Step 4: Multi-Objective Optimization (MO-TOPTW via Hybrid NSGA-II)
    city_center = (float(pois[0]["latitude"]), float(pois[0]["longitude"])) if pois else province_center
    candidate_pool_size = min(len(scored_pois), max(30, num_days * 8))
    candidate_pool = list(scored_pois[:candidate_pool_size])
    # Ensure any explicitly requested must_visit POIs beyond pool cutoff are included
    must_visit_list = merged_intent.get("must_visit") or []
    if must_visit_list and len(scored_pois) > candidate_pool_size:
        pool_ids = {p.get("id") for p in candidate_pool}
        must_norms = [normalize_place_text(str(m)) for m in must_visit_list if m]
        for extra_p in scored_pois[candidate_pool_size:]:
            if extra_p.get("id") in pool_ids:
                continue
            p_norm = normalize_place_text(str(extra_p.get("name", "")))
            if any(mn and mn in p_norm for mn in must_norms) or str(extra_p.get("id")) in {str(m) for m in must_visit_list}:
                candidate_pool.append(extra_p)
                pool_ids.add(extra_p.get("id"))

    mo_result = optimize_trip_mo_nsga2(
        candidate_pois=candidate_pool,
        num_days=num_days,
        budget_usd=budget_usd,
        city_center=city_center,
        pace=merged_intent.get("pace", "balanced"),
        must_visit=must_visit_list,
        avoid=merged_intent.get("avoid") or [],
        objective_weights=payload.objective_weights.model_dump() if payload.objective_weights else None,
        weather_forecast=weather_ctx,
        use_osrm=True,
    )

    pareto_solutions: List[Dict[str, Any]] = mo_result["pareto_solutions"]
    selected_solution_id: str = mo_result["selected_solution_id"]
    final_weights: Dict[str, float] = mo_result["objective_weights"]
    objective_metrics: Dict[str, Any] = mo_result["objective_metrics"]
    hypervolume: float = float(mo_result["hypervolume"])
    scheduled_days: List[Dict[str, Any]] = mo_result["days"]

    # Step 5: Compute OSRM route geometry for the active solution & ensure deterministic item IDs
    running_item_id = 1
    for day in scheduled_days:
        for it in day.get("items", []):
            if not it.get("id"):
                it["id"] = running_item_id
            it.setdefault("is_locked", False)
            it.setdefault("travel_distance_meters", 0)
            running_item_id += 1
        day["route_geometry"] = _recompute_route_geometry(day.get("items", []))

    # Keep active solution inside pareto_solutions synchronized with computed route_geometry
    for sol in pareto_solutions:
        if sol.get("solution_id") == selected_solution_id:
            sol["days"] = scheduled_days
            break

    # Step 6: Persist to Supabase (when configured) AND fallback store
    trip_id: Optional[str] = None
    display_label = f"{target_sub_area} ({target_city})" if target_sub_area and target_sub_area.lower() not in target_city.lower() else target_city
    trip_title = f"Chuyến đi {display_label} ({num_days} ngày)"

    client = get_supabase_client()
    saved_to_db = False
    can_persist_to_db = client is not None and _all_itinerary_pois_from_supabase(scheduled_days)
    if can_persist_to_db:
        created_db_trip_id: Optional[str] = None
        try:
            trip_record: Dict[str, Any] = {
                "title": trip_title,
                "city": target_city,
                "budget_usd": budget_usd,
                "preferences": merged_intent,
                "pareto_solutions": pareto_solutions,
                "selected_solution_id": selected_solution_id,
                "objective_weights": final_weights,
                "objective_metrics": objective_metrics,
                "status": "planned",
            }
            safe_uid = _resolve_safe_db_user_id(client, payload.user_id)
            if safe_uid:
                trip_record["user_id"] = safe_uid

            created_db_trip_id, _used_v1_schema = _insert_trip_compat(client, trip_record)
            if created_db_trip_id:
                trip_id = created_db_trip_id
                for day in scheduled_days:
                    created_day = client.table("itinerary_days").insert(
                        {"trip_id": trip_id, "day_number": day["day_number"]}
                    ).execute()
                    if not created_day.data:
                        raise RuntimeError(f"Failed to create itinerary_day #{day['day_number']} for trip {trip_id}")
                    day_id = created_day.data[0]["id"]
                    day["id"] = day_id
                    if day.get("items"):
                        inserted_items = _insert_itinerary_items_compat(client, day_id, day["items"])
                        if inserted_items and inserted_items.data:
                            for orig, db_it in zip(day["items"], inserted_items.data):
                                orig["id"] = db_it["id"]
                saved_to_db = True
        except Exception as e:
            print(f"[Trips] Could not save itinerary to Supabase, persisting locally: {e}")
            if created_db_trip_id:
                try:
                    client.table("trips").delete().eq("id", created_db_trip_id).execute()
                except Exception as cleanup_err:
                    print(f"[Trips] Failed to clean up orphan trip {created_db_trip_id}: {cleanup_err}")
            trip_id = None
            saved_to_db = False
    elif client is not None:
        print(f"[Trips] Skipping Supabase write for '{target_city}' because itinerary uses local fallback POIs.")

    if not trip_id:
        trip_id = str(uuid.uuid4())

    now_iso = datetime.now(timezone.utc).isoformat()
    save_fallback_trip(
        trip_id,
        {
            "id": trip_id,
            "title": trip_title,
            "city": target_city,
            "sub_area": target_sub_area,
            "budget_usd": budget_usd,
            "preferences": merged_intent,
            "pareto_solutions": pareto_solutions,
            "selected_solution_id": selected_solution_id,
            "objective_weights": final_weights,
            "objective_metrics": objective_metrics,
            "hypervolume": hypervolume,
            "status": "planned",
            "updated_at": now_iso,
            "days": scheduled_days,
            "persisted_to_db": saved_to_db,
        },
    )

    return PlanTripResponse(
        trip_id=trip_id,
        city=target_city,
        sub_area=target_sub_area,
        num_days=num_days,
        intent=merged_intent,
        days=scheduled_days,
        recommended_pois=scored_pois[:12],
        pareto_solutions=pareto_solutions,
        selected_solution_id=selected_solution_id,
        objective_weights=final_weights,
        objective_metrics=objective_metrics,
        hypervolume=hypervolume,
    )


@router.get("/benchmark/compare")
def compare_optimization_algorithms(city: str = "TP. Đà Nẵng", num_days: int = 2):
    """
    Benchmark Greedy Baseline vs Google OR-Tools TSPTW + K-Means
    strictly scoped to the resolved 2025 province (no cross-city fallback).
    """
    resolved = resolve_province(city)
    target_city = resolved["city"] if resolved else city
    target_sub_area = resolved.get("sub_area") if resolved else None
    default_center = (
        (float(resolved["province"]["center_lat"]), float(resolved["province"]["center_lon"]))
        if resolved
        else (16.0544, 108.2022)
    )

    pois = _fetch_city_pois(target_city, target_sub_area, default_center)
    if not pois:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy dữ liệu POI cho '{city}'.")

    scored = [
        {**p, "ai_score": round(min(10.0, float(p.get("rating") or 4.5) * 2.0), 1)}
        for p in pois
    ]
    center = (float(scored[0]["latitude"]), float(scored[0]["longitude"]))
    result = benchmark_greedy_vs_ortools(
        pois=scored[:16],
        num_days=max(1, min(num_days, 7)),
        city_center=center,
    )
    result["city"] = target_city
    return result


@router.get("/{trip_id}")
def get_trip_detail(trip_id: str):
    """
    Fetch a complete trip with its scheduled days, items and POI details.
    """
    client = get_supabase_client()
    if client is not None:
        try:
            trip_res = client.table("trips").select("*").eq("id", trip_id).execute()
            if trip_res.data:
                trip = trip_res.data[0]
                resolved = resolve_province(trip.get("city", ""))
                default_center = (
                    (float(resolved["province"]["center_lat"]), float(resolved["province"]["center_lon"]))
                    if resolved
                    else (16.0544, 108.2022)
                )

                days_res = client.table("itinerary_days").select("*").eq("trip_id", trip_id).order("day_number").execute()
                days = days_res.data or []
                for day in days:
                    items_res = (
                        client.table("itinerary_items")
                        .select("*, pois(*)")
                        .eq("day_id", day["id"])
                        .order("visit_order")
                        .execute()
                    )
                    items = []
                    for row in items_res.data or []:
                        poi_data = enrich_poi_with_v2_metadata(row.get("pois") or {})
                        lat_lon = parse_wkb_point(poi_data.get("location")) if poi_data.get("location") else None
                        lat, lon = lat_lon if lat_lon else default_center
                        poi_data["latitude"] = lat
                        poi_data["longitude"] = lon
                        poi_data["_data_source"] = "supabase"
                        items.append(
                            {
                                "id": row["id"],
                                "poi_id": row["poi_id"],
                                "poi": poi_data,
                                "visit_order": row["visit_order"],
                                "planned_start": str(row["planned_start"])[:5] if row.get("planned_start") else "08:30",
                                "planned_end": str(row["planned_end"])[:5] if row.get("planned_end") else "10:00",
                                "travel_time_to_prev_minutes": row.get("travel_time_to_prev_minutes") or 0,
                                "travel_distance_meters": row.get("travel_distance_meters") or 0,
                                "status": row.get("status", "planned"),
                                "is_locked": bool(row.get("is_locked", False)),
                                "actual_start": str(row["actual_start"])[:5] if row.get("actual_start") else None,
                                "actual_end": str(row["actual_end"])[:5] if row.get("actual_end") else None,
                                "ai_score": float(row["ai_score"]) if row.get("ai_score") is not None else None,
                                "ai_reason": row.get("ai_reason"),
                            }
                        )
                    day["items"] = items
                    day["route_geometry"] = _recompute_route_geometry(items)

                # Merge v2 metadata from local cache when Supabase runs on v1 schema
                fb_cache = get_fallback_trip(trip_id)
                if fb_cache:
                    for v2_key in (
                        "sub_area",
                        "pareto_solutions",
                        "selected_solution_id",
                        "objective_weights",
                        "objective_metrics",
                        "hypervolume",
                    ):
                        if not trip.get(v2_key) and fb_cache.get(v2_key) is not None:
                            trip[v2_key] = fb_cache[v2_key]

                    _merge_v2_item_fields_from_cache(days, fb_cache)

                trip["days"] = days
                if "hypervolume" not in trip or trip["hypervolume"] is None:
                    metrics_blob = trip.get("objective_metrics") or {}
                    trip["hypervolume"] = float(metrics_blob.get("hypervolume", 0.0)) if isinstance(metrics_blob, dict) else 0.0
                return trip
        except Exception as e:
            print(f"[Trips] Supabase get_trip_detail failed for {trip_id}: {e}")

    fallback = get_fallback_trip(trip_id)
    if fallback:
        return fallback

    raise HTTPException(status_code=404, detail="Không tìm thấy chuyến đi.")


@router.post("/{trip_id}/select-pareto")
def select_pareto_solution_for_trip(trip_id: str, payload: SelectParetoRequest):
    """
    Switch the active itinerary of a trip to another Pareto-optimal solution,
    either explicitly by `solution_id` or automatically via TOPSIS/Weighted-Chebyshev
    using `weights`, then recompute road geometry and persist to DB + fallback store.
    """
    if not payload.solution_id and not payload.weights:
        raise HTTPException(
            status_code=400,
            detail="Vui lòng cung cấp `solution_id` hoặc `weights` để chọn phương án Pareto.",
        )

    client = get_supabase_client()
    fallback_trip = get_fallback_trip(trip_id)
    db_trip: Optional[Dict[str, Any]] = None

    if client is not None:
        try:
            res = client.table("trips").select("*").eq("id", trip_id).execute()
            if res.data:
                db_trip = res.data[0]
        except Exception as e:
            print(f"[Trips] Supabase lookup failed in select-pareto for {trip_id}: {e}")

    source_trip = db_trip or fallback_trip
    if not source_trip:
        raise HTTPException(status_code=404, detail="Không tìm thấy chuyến đi.")

    pareto_solutions: List[Dict[str, Any]] = (
        source_trip.get("pareto_solutions")
        or (fallback_trip.get("pareto_solutions") if fallback_trip else None)
        or []
    )
    if not pareto_solutions:
        raise HTTPException(
            status_code=400,
            detail="Chuyến đi này không có dữ liệu Biên Pareto để chuyển đổi.",
        )

    # Resolve target Pareto solution
    chosen: Optional[Dict[str, Any]] = None
    if payload.solution_id:
        chosen = next(
            (s for s in pareto_solutions if s.get("solution_id") == payload.solution_id),
            None,
        )
        if chosen is None:
            raise HTTPException(
                status_code=404,
                detail=f"Không tìm thấy phương án Pareto '{payload.solution_id}'.",
            )
    elif payload.weights is not None:
        chosen = select_by_weights(pareto_solutions, payload.weights.model_dump())

    if chosen is None:
        raise HTTPException(status_code=404, detail="Không thể chọn phương án Pareto phù hợp.")

    selected_id = str(chosen["solution_id"])

    # Normalize weights if supplied, else keep existing weights
    if payload.weights is not None:
        raw_w = payload.weights.model_dump()
        w_sum = sum(max(0.0, float(v)) for v in raw_w.values())
        updated_weights = (
            {k: round(max(0.0, float(v)) / w_sum, 4) for k, v in raw_w.items()}
            if w_sum > 1e-9
            else dict(DEFAULT_WEIGHTS)
        )
    else:
        updated_weights = source_trip.get("objective_weights") or dict(DEFAULT_WEIGHTS)

    # Deep-copy days & compute road-following OSRM geometry + unique item IDs
    raw_days = chosen.get("days") or []
    updated_days: List[Dict[str, Any]] = []
    running_id = 1
    for d in raw_days:
        items_copy: List[Dict[str, Any]] = []
        for idx, it in enumerate(d.get("items") or [], start=1):
            it_copy = dict(it)
            it_copy["id"] = running_id
            it_copy["visit_order"] = idx
            it_copy.setdefault("status", "planned")
            it_copy.setdefault("is_locked", False)
            it_copy.setdefault("travel_distance_meters", 0)
            items_copy.append(it_copy)
            running_id += 1
        updated_days.append(
            {
                "day_number": d.get("day_number", len(updated_days) + 1),
                "items": items_copy,
                "route_geometry": _recompute_route_geometry(items_copy),
            }
        )

    # Keep cached geometry inside pareto_solutions updated
    for sol in pareto_solutions:
        if sol.get("solution_id") == selected_id:
            sol["days"] = updated_days
            break

    prev_metrics = source_trip.get("objective_metrics") or {}
    hypervolume = float(
        source_trip.get("hypervolume")
        if source_trip.get("hypervolume") is not None
        else (prev_metrics.get("hypervolume", 0.0) if isinstance(prev_metrics, dict) else 0.0)
    )
    updated_metrics = {
        **(chosen.get("metrics") or {}),
        "normalized_scores": chosen.get("normalized_scores") or {},
        "hypervolume": hypervolume,
        "pareto_front_size": prev_metrics.get("pareto_front_size", len(pareto_solutions))
        if isinstance(prev_metrics, dict)
        else len(pareto_solutions),
    }

    updated_at = datetime.now(timezone.utc).isoformat()
    db_updated = False

    if client is not None and db_trip is not None and not _has_local_only_pois(updated_days):
        try:
            # Update trip metadata (v2 columns with automatic v1 schema fallback)
            _update_trip_compat(
                client,
                trip_id,
                {
                    "selected_solution_id": selected_id,
                    "objective_weights": updated_weights,
                    "objective_metrics": updated_metrics,
                    "pareto_solutions": pareto_solutions,
                    "updated_at": updated_at,
                },
            )

            # Replace itinerary_days & itinerary_items
            existing_days_res = client.table("itinerary_days").select("id, day_number").eq("trip_id", trip_id).execute()
            existing_day_map = {d["day_number"]: d["id"] for d in (existing_days_res.data or [])}
            incoming_nums = {d["day_number"] for d in updated_days}
            for old_num, old_id in existing_day_map.items():
                if old_num not in incoming_nums:
                    client.table("itinerary_days").delete().eq("id", old_id).execute()

            for day in updated_days:
                day_id = existing_day_map.get(day["day_number"])
                if not day_id:
                    created = client.table("itinerary_days").insert(
                        {"trip_id": trip_id, "day_number": day["day_number"]}
                    ).execute()
                    if created.data:
                        day_id = created.data[0]["id"]
                day["id"] = day_id
                if day_id:
                    client.table("itinerary_items").delete().eq("day_id", day_id).execute()
                    if day["items"]:
                        ins = _insert_itinerary_items_compat(client, day_id, day["items"])
                        if ins and ins.data:
                            for orig, db_row in zip(day["items"], ins.data):
                                orig["id"] = db_row["id"]
            db_updated = True
        except Exception as e:
            print(f"[Trips] Failed to persist select-pareto to Supabase for {trip_id}: {e}")

    # Persist to fallback local store (also serves as v2 cache for v1 Supabase trips)
    cache_trip = dict(fallback_trip) if fallback_trip is not None else dict(source_trip)
    cache_trip["id"] = trip_id
    cache_trip["days"] = updated_days
    cache_trip["pareto_solutions"] = pareto_solutions
    cache_trip["selected_solution_id"] = selected_id
    cache_trip["objective_weights"] = updated_weights
    cache_trip["objective_metrics"] = updated_metrics
    cache_trip["hypervolume"] = hypervolume
    cache_trip["updated_at"] = updated_at
    save_fallback_trip(trip_id, cache_trip)

    return {
        "status": "success",
        "trip_id": trip_id,
        "selected_solution_id": selected_id,
        "selected_solution": chosen,
        "objective_weights": updated_weights,
        "objective_metrics": updated_metrics,
        "hypervolume": hypervolume,
        "days": updated_days,
        "persisted_to_db": db_updated,
        "updated_at": updated_at,
    }


@router.put("/{trip_id}/days")
def update_trip_days(trip_id: str, payload: UpdateTripDaysRequest):
    """
    Persist full manual itinerary edits (reorder, add/remove POIs, time edits)
    to Supabase (`itinerary_days` & `itinerary_items`), touch `trips.updated_at`
    (triggering Supabase Realtime), and synchronize fallback local store.
    """
    client = get_supabase_client()
    fallback_trip = get_fallback_trip(trip_id)

    db_trip_exists = False
    if client is not None:
        try:
            check = client.table("trips").select("id").eq("id", trip_id).execute()
            db_trip_exists = bool(check.data)
        except Exception:
            db_trip_exists = False

    if not db_trip_exists and not fallback_trip:
        raise HTTPException(status_code=404, detail="Không tìm thấy chuyến đi để cập nhật.")

    # Build POI lookup from existing fallback trip (and Supabase DB when trip lives in DB)
    # so slim PUT payloads never wipe out poi metadata or wrongly tag Supabase POIs as local.
    existing_poi_by_id: Dict[int, Dict[str, Any]] = {}
    if fallback_trip:
        for old_day in fallback_trip.get("days", []):
            for old_it in old_day.get("items", []):
                if old_it.get("poi_id") is not None and isinstance(old_it.get("poi"), dict):
                    existing_poi_by_id[int(old_it["poi_id"])] = old_it["poi"]

    if client is not None and db_trip_exists:
        missing_pids = sorted(
            {
                int(it.poi_id)
                for day in payload.days
                for it in day.items
                if not it.poi and int(it.poi_id) not in existing_poi_by_id
            }
        )
        if missing_pids:
            try:
                db_poi_res = client.table("pois").select("*").in_("id", missing_pids).execute()
                for row in db_poi_res.data or []:
                    if row.get("id") is None:
                        continue
                    lat_lon = parse_wkb_point(row.get("location")) if row.get("location") else None
                    lat, lon = lat_lon if lat_lon else (16.0544, 108.2022)
                    enriched_p = enrich_poi_with_v2_metadata({**row, "latitude": lat, "longitude": lon})
                    enriched_p["_data_source"] = "supabase"
                    existing_poi_by_id[int(row["id"])] = enriched_p
            except Exception as exc:
                print(f"[Trips] Could not hydrate POIs from Supabase in PUT /days for {trip_id}: {exc}")

    used_item_ids = {
        int(it.id)
        for day in payload.days
        for it in day.items
        if it.id is not None
    }
    next_item_id = max(used_item_ids, default=0) + 1
    assigned_ids: set[int] = set()

    serialized_days: List[Dict[str, Any]] = []
    for day in payload.days:
        items_list: List[Dict[str, Any]] = []
        for idx, it in enumerate(day.items, start=1):
            item_dict = it.model_dump()
            item_dict["visit_order"] = idx

            # Normalize empty time strings to None (PostgreSQL TIME rejects "")
            if isinstance(item_dict.get("actual_start"), str) and not item_dict["actual_start"].strip():
                item_dict["actual_start"] = None
            if isinstance(item_dict.get("actual_end"), str) and not item_dict["actual_end"].strip():
                item_dict["actual_end"] = None

            # Hydrate missing `poi` blob from DB/existing trip first, falling back to local dataset only for local trips
            if not item_dict.get("poi"):
                pid = int(item_dict["poi_id"])
                hydrated = existing_poi_by_id.get(pid)
                if hydrated is None and not db_trip_exists:
                    hydrated = get_local_poi_by_id(pid)
                if hydrated:
                    item_dict["poi"] = dict(hydrated)

            # Guarantee unique non-colliding item IDs
            raw_id = item_dict.get("id")
            if raw_id is None or int(raw_id) in assigned_ids:
                while next_item_id in assigned_ids or next_item_id in used_item_ids:
                    next_item_id += 1
                item_dict["id"] = next_item_id
                next_item_id += 1
            assigned_ids.add(int(item_dict["id"]))
            items_list.append(item_dict)

        route_geom = day.route_geometry if day.route_geometry else _recompute_route_geometry(items_list)
        serialized_days.append(
            {
                "id": day.id,
                "day_number": day.day_number,
                "date": day.date,
                "items": items_list,
                "route_geometry": route_geom,
            }
        )

    db_updated = False
    updated_at = datetime.now(timezone.utc).isoformat()
    if client is not None and db_trip_exists and not _has_local_only_pois(serialized_days):
        try:
            existing_days_res = client.table("itinerary_days").select("id, day_number").eq("trip_id", trip_id).execute()
            existing_day_map = {d["day_number"]: d["id"] for d in (existing_days_res.data or [])}

            # Remove orphaned days that are no longer in payload.days
            incoming_day_numbers = {day["day_number"] for day in serialized_days}
            for old_day_num, old_day_id in existing_day_map.items():
                if old_day_num not in incoming_day_numbers:
                    client.table("itinerary_days").delete().eq("id", old_day_id).execute()

            for day in serialized_days:
                day_id = day.get("id") or existing_day_map.get(day["day_number"])
                if not day_id:
                    created_day = client.table("itinerary_days").insert(
                        {"trip_id": trip_id, "day_number": day["day_number"]}
                    ).execute()
                    if created_day.data:
                        day_id = created_day.data[0]["id"]
                        day["id"] = day_id
                else:
                    day["id"] = day_id

                if day_id:
                    client.table("itinerary_items").delete().eq("day_id", day_id).execute()
                    if day["items"]:
                        ins = _insert_itinerary_items_compat(client, day_id, day["items"])
                        if ins and ins.data:
                            for orig, db_row in zip(day["items"], ins.data):
                                orig["id"] = db_row["id"]

            updated_at = _touch_trip_updated_at(client, trip_id)
            db_updated = True
        except Exception as e:
            print(f"[Trips] Failed to persist days to Supabase for {trip_id}: {e}")

    if fallback_trip is not None:
        fallback_trip["days"] = serialized_days
        fallback_trip["updated_at"] = updated_at
        save_fallback_trip(trip_id, fallback_trip)

    return {
        "status": "success",
        "trip_id": trip_id,
        "persisted_to_db": db_updated,
        "updated_at": updated_at,
        "days": serialized_days,
    }


@router.patch("/{trip_id}/items/{item_id}")
def patch_itinerary_item(trip_id: str, item_id: int, payload: PatchItineraryItemRequest):
    """
    Update a single itinerary item (e.g. check-in visited/skipped, lock/unlock,
    actual arrival/departure time) in Supabase + fallback store and touch `trips.updated_at`.
    """
    updates: Dict[str, Any] = {}
    for k, v in payload.model_dump().items():
        if v is None:
            continue
        if k in ("actual_start", "actual_end") and isinstance(v, str) and not v.strip():
            updates[k] = None
        else:
            updates[k] = v
    if not updates:
        raise HTTPException(status_code=400, detail="Không có trường dữ liệu nào cần cập nhật.")

    if "status" in updates and updates["status"] not in ("planned", "visited", "skipped"):
        raise HTTPException(status_code=400, detail="Trạng thái không hợp lệ (chỉ chấp nhận: planned, visited, skipped).")

    client = get_supabase_client()
    db_updated = False
    db_v1_verified_row: Optional[Dict[str, Any]] = None
    updated_item: Optional[Dict[str, Any]] = None
    updated_at = datetime.now(timezone.utc).isoformat()
    has_v2_item_updates = any(k not in _ITEM_V1_COLUMNS for k in updates)

    if client is not None:
        try:
            # Verify item belongs to this trip via itinerary_days
            days_res = client.table("itinerary_days").select("id").eq("trip_id", trip_id).execute()
            day_ids = [d["id"] for d in (days_res.data or [])]
            if day_ids:
                try:
                    res = (
                        client.table("itinerary_items")
                        .update(updates)
                        .eq("id", item_id)
                        .in_("day_id", day_ids)
                        .execute()
                    )
                except Exception as patch_exc:
                    if _is_missing_column_error(patch_exc):
                        v1_updates = {k: v for k, v in updates.items() if k in _ITEM_V1_COLUMNS}
                        if v1_updates:
                            res = (
                                client.table("itinerary_items")
                                .update(v1_updates)
                                .eq("id", item_id)
                                .in_("day_id", day_ids)
                                .execute()
                            )
                        else:
                            # v2-only patch (e.g. is_locked / actual_start) on a v1 DB:
                            # verify item exists in DB so we sync cleanly to local cache instead of returning 404.
                            res = None
                            check_res = (
                                client.table("itinerary_items")
                                .select("*")
                                .eq("id", item_id)
                                .in_("day_id", day_ids)
                                .limit(1)
                                .execute()
                            )
                            if check_res.data:
                                db_v1_verified_row = check_res.data[0]
                                updated_item = {**db_v1_verified_row, **updates}
                                updated_at = _touch_trip_updated_at(client, trip_id)
                    else:
                        raise
                if res and res.data:
                    updated_item = {**res.data[0], **updates}
                    updated_at = _touch_trip_updated_at(client, trip_id)
                    db_updated = True
        except Exception as e:
            print(f"[Trips] Failed to patch item {item_id} in Supabase: {e}")

    fallback_trip = get_fallback_trip(trip_id)
    # If DB runs v1 schema and no local cache exists yet for this trip, bootstrap local cache
    # so v2-only item flags (`is_locked`, `actual_start`, `actual_end`) persist across GET reloads.
    if fallback_trip is None and (db_updated or db_v1_verified_row is not None) and has_v2_item_updates:
        _, loaded_trip, _, loaded_days = _load_trip_and_days(trip_id)
        if loaded_trip and loaded_days:
            fallback_trip = {
                **dict(loaded_trip),
                "id": trip_id,
                "days": loaded_days,
                "persisted_to_db": True,
            }

    found_in_fallback = False
    if fallback_trip is not None:
        # Pass 1: strict match by item `id` (prevents poi_id collision hijacking another item)
        for day in fallback_trip.get("days", []):
            for it in day.get("items", []):
                if it.get("id") == item_id:
                    it.update(updates)
                    updated_item = updated_item or dict(it)
                    found_in_fallback = True
                    break
            if found_in_fallback:
                break

        # Pass 2: legacy fallback only for items lacking an explicit `id`
        if not found_in_fallback:
            for day in fallback_trip.get("days", []):
                for it in day.get("items", []):
                    if it.get("id") is None and it.get("poi_id") == item_id:
                        it.update(updates)
                        updated_item = updated_item or dict(it)
                        found_in_fallback = True
                        break
                if found_in_fallback:
                    break

        if found_in_fallback:
            fallback_trip["updated_at"] = updated_at
            save_fallback_trip(trip_id, fallback_trip)

    if not db_updated and not found_in_fallback and db_v1_verified_row is None:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy điểm dừng #{item_id} trong chuyến đi.")

    return {
        "status": "success",
        "trip_id": trip_id,
        "item_id": item_id,
        "persisted_to_db": db_updated,
        "updated_at": updated_at,
        "item": updated_item,
    }


def _load_trip_and_days(trip_id: str):
    """Helper to load trip metadata and current ordered days from Supabase or local fallback."""
    client = get_supabase_client()
    fallback_trip = get_fallback_trip(trip_id)
    trip = None
    existing_days: List[Dict[str, Any]] = []

    if client is not None:
        try:
            trip_res = client.table("trips").select("*").eq("id", trip_id).single().execute()
            trip = trip_res.data
        except Exception:
            trip = None

    if not trip and fallback_trip:
        trip = fallback_trip
    elif trip and fallback_trip:
        trip = dict(trip)
        for v2_key in (
            "sub_area",
            "pareto_solutions",
            "selected_solution_id",
            "objective_weights",
            "objective_metrics",
            "hypervolume",
        ):
            if not trip.get(v2_key) and fallback_trip.get(v2_key) is not None:
                trip[v2_key] = fallback_trip[v2_key]

    if not trip:
        return client, None, None, []

    resolved = resolve_province(trip.get("city", ""))
    default_center = (
        (float(resolved["province"]["center_lat"]), float(resolved["province"]["center_lon"]))
        if resolved
        else (16.0544, 108.2022)
    )

    if client is not None:
        try:
            days_res = (
                client.table("itinerary_days")
                .select("*, itinerary_items(*, pois(*))")
                .eq("trip_id", trip_id)
                .order("day_number")
                .execute()
            )
            for day_row in days_res.data or []:
                sorted_items_raw = sorted(day_row.get("itinerary_items", []), key=lambda x: x.get("visit_order", 0))
                items = []
                for item_row in sorted_items_raw:
                    poi_row = enrich_poi_with_v2_metadata(item_row.get("pois") or {})
                    lat_lon = parse_wkb_point(poi_row.get("location")) if poi_row.get("location") else None
                    lat, lon = lat_lon if lat_lon else default_center
                    poi_obj = {**poi_row, "latitude": lat, "longitude": lon, "_data_source": "supabase"}
                    items.append(
                        {
                            "id": item_row.get("id"),
                            "poi_id": item_row.get("poi_id"),
                            "poi": poi_obj,
                            "visit_order": item_row.get("visit_order"),
                            "planned_start": str(item_row.get("planned_start", "08:30"))[:5],
                            "planned_end": str(item_row.get("planned_end", "10:00"))[:5],
                            "travel_time_to_prev_minutes": item_row.get("travel_time_to_prev_minutes", 0),
                            "travel_distance_meters": item_row.get("travel_distance_meters", 0),
                            "status": item_row.get("status", "planned"),
                            "is_locked": bool(item_row.get("is_locked", False)),
                            "actual_start": str(item_row["actual_start"])[:5] if item_row.get("actual_start") else None,
                            "actual_end": str(item_row["actual_end"])[:5] if item_row.get("actual_end") else None,
                            "ai_score": float(item_row["ai_score"]) if item_row.get("ai_score") is not None else None,
                            "ai_reason": item_row.get("ai_reason"),
                        }
                    )
                existing_days.append({"id": day_row["id"], "day_number": day_row["day_number"], "items": items})
        except Exception:
            existing_days = []

    if not existing_days and fallback_trip:
        existing_days = fallback_trip.get("days", [])
    elif existing_days and fallback_trip:
        # Merge local-only v2 item fields (is_locked, actual_start/end, travel_distance_meters, ai_score/reason)
        _merge_v2_item_fields_from_cache(existing_days, fallback_trip)

    return client, trip, fallback_trip, existing_days


def _persist_itinerary_days(
    client: Any,
    trip_id: str,
    existing_days: List[Dict[str, Any]],
    updated_days: List[Dict[str, Any]],
    fallback_trip: Optional[Dict[str, Any]],
) -> tuple[bool, str]:
    """Persist `updated_days` to Supabase (preserving day IDs) + fallback store and touch `trips.updated_at`."""
    db_updated = False
    updated_at = datetime.now(timezone.utc).isoformat()

    if client is not None and not _has_local_only_pois(updated_days):
        try:
            trip_check = client.table("trips").select("id").eq("id", trip_id).limit(1).execute()
            if trip_check.data:
                existing_day_map = {
                    int(d["day_number"]): d["id"]
                    for d in existing_days
                    if d.get("id") is not None and d.get("day_number") is not None
                }
                if not existing_day_map:
                    res_d = client.table("itinerary_days").select("id, day_number").eq("trip_id", trip_id).execute()
                    existing_day_map = {int(d["day_number"]): d["id"] for d in (res_d.data or [])}

                for day in updated_days:
                    day_num = int(day.get("day_number") or 1)
                    day_id = day.get("id") or existing_day_map.get(day_num)
                    if not day_id:
                        created = client.table("itinerary_days").insert(
                            {"trip_id": trip_id, "day_number": day_num}
                        ).execute()
                        if created.data:
                            day_id = created.data[0]["id"]
                    day["id"] = day_id

                    if day_id:
                        client.table("itinerary_items").delete().eq("day_id", day_id).execute()
                        if day.get("items"):
                            ins = _insert_itinerary_items_compat(client, day_id, day["items"])
                            if ins and ins.data:
                                for orig, db_row in zip(day.get("items", []), ins.data):
                                    orig["id"] = db_row["id"]

                updated_at = _touch_trip_updated_at(client, trip_id)
                db_updated = True
        except Exception as exc:
            print(f"[Trips] Supabase persist days fallback for {trip_id}: {exc}")
            db_updated = False

    # Guarantee strictly unique, collision-free item IDs when running offline / fallback
    used_item_ids: set[int] = {
        int(it["id"])
        for day in updated_days
        for it in day.get("items", [])
        if it.get("id") is not None
    }
    next_id = max(used_item_ids, default=0) + 1
    assigned_ids: set[int] = set()
    for day in updated_days:
        for it in day.get("items", []):
            raw_id = it.get("id")
            if raw_id is None or int(raw_id) in assigned_ids:
                while next_id in assigned_ids or next_id in used_item_ids:
                    next_id += 1
                it["id"] = next_id
                next_id += 1
            assigned_ids.add(int(it["id"]))

    if fallback_trip is not None:
        fallback_trip["days"] = updated_days
        fallback_trip["updated_at"] = updated_at
        save_fallback_trip(trip_id, fallback_trip)

    return db_updated, updated_at


def _record_replan_event(
    client: Any,
    trip_id: str,
    trigger_type: str,
    old_itinerary: List[Dict[str, Any]],
    new_itinerary: List[Dict[str, Any]],
    diff_summary: Dict[str, Any],
    explanation: str,
    affected_pois: List[str],
) -> Dict[str, Any]:
    """Persist replanning event to Supabase `replanning_events` + local event history for Undo."""
    event_id = str(uuid.uuid4())
    db_event_id: Optional[Any] = None

    if client is not None:
        try:
            event_record = {
                "trip_id": trip_id,
                "trigger_type": trigger_type,
                "trigger_data": {
                    "explanation": explanation,
                    "affected": affected_pois,
                    "diff_summary": diff_summary,
                },
                "old_itinerary": old_itinerary,
                "new_itinerary": new_itinerary,
            }
            ins = client.table("replanning_events").insert(event_record).execute()
            if ins.data and ins.data[0].get("id") is not None:
                db_event_id = ins.data[0]["id"]
                event_id = str(db_event_id)
        except Exception as exc:
            print(f"[Trips] Supabase replanning_events insert fallback for {trip_id}: {exc}")

    local_ev = append_local_replan_event(
        trip_id,
        {
            "id": event_id,
            "db_id": db_event_id,
            "trip_id": trip_id,
            "trigger_type": trigger_type,
            "explanation": explanation,
            "affected_pois": affected_pois,
            "diff_summary": diff_summary,
            "old_itinerary": old_itinerary,
            "new_itinerary": new_itinerary,
        },
    )
    return local_ev


@router.put("/{trip_id}/replan")
def replan_existing_trip(trip_id: str, payload: ReplanTripRequest):
    """
    Real-time Adaptive MO Re-planning Endpoint (P3).
    Supports:
    - `mode="preview"`: returns `proposal_id`, `old_itinerary`, `new_itinerary`, `diff_summary`
      WITHOUT overwriting DB or local trip state.
    - `mode="apply"`: applies immediately, records `replanning_events`, and touches `trips.updated_at`.
    """
    client, trip, fallback_trip, existing_days = _load_trip_and_days(trip_id)
    if not trip:
        raise HTTPException(status_code=404, detail="Chuyến đi không tồn tại")

    resolved = resolve_province(trip.get("city", ""))
    target_city = resolved["city"] if resolved else trip.get("city", "TP. Đà Nẵng")
    target_sub_area = trip.get("sub_area") or (resolved.get("sub_area") if resolved else None)
    default_center = (
        (float(resolved["province"]["center_lat"]), float(resolved["province"]["center_lon"]))
        if resolved
        else (16.0544, 108.2022)
    )

    # Fetch candidate POIs strictly for target_city and preserve preference/intent scoring
    raw_pois = _fetch_city_pois(target_city, target_sub_area, default_center)
    prefs = trip.get("preferences") if isinstance(trip.get("preferences"), dict) else {}
    weather_forecast = None
    try:
        weather_forecast = get_weather_forecast(target_city)
    except Exception:
        weather_forecast = None

    try:
        all_candidate_pois = recommend_pois(
            city=target_city,
            intent=prefs,
            candidate_pois=raw_pois,
            user_id=trip.get("user_id"),
            weather_context=weather_forecast,
            sub_area=target_sub_area,
            use_llm_rerank=False,
        )
    except Exception:
        all_candidate_pois = [
            {**row, "ai_score": round(min(10.0, float(row.get("rating") or 4.5) * 2.0), 1)}
            for row in raw_pois
        ]

    # Preserve existing item ai_score/ai_reason if already set
    score_lookup = {int(p["id"]): p.get("ai_score") for p in all_candidate_pois if p.get("id") is not None}
    for d in existing_days:
        for it in d.get("items") or []:
            if it.get("ai_score") is None and it.get("poi_id") in score_lookup:
                it["ai_score"] = score_lookup[it["poi_id"]]

    city_center = (
        (float(all_candidate_pois[0]["latitude"]), float(all_candidate_pois[0]["longitude"]))
        if all_candidate_pois
        else default_center
    )
    gps_tuple = (
        (float(payload.current_gps[0]), float(payload.current_gps[1]))
        if payload.current_gps and len(payload.current_gps) == 2
        else None
    )
    mode_clean = (payload.mode or "apply").strip().lower()
    if mode_clean not in ("preview", "apply"):
        raise HTTPException(status_code=400, detail="Chế độ replan chỉ chấp nhận 'preview' hoặc 'apply'.")

    replan_result = replan_trip_itinerary(
        current_days=existing_days,
        all_candidate_pois=all_candidate_pois,
        trigger_type=payload.trigger_type,
        target_day_number=payload.day_number or 1,
        closed_poi_id=payload.closed_poi_id,
        delay_minutes=payload.delay_minutes if payload.delay_minutes is not None else 45,
        city_center=city_center,
        current_time_minutes=payload.current_time_minutes,
        current_gps=gps_tuple,
        visited_item_ids=payload.visited_item_ids,
        locked_item_ids=payload.locked_item_ids,
        weather_forecast=weather_forecast,
        simulation_overrides=payload.simulation_overrides,
        mode=mode_clean,
    )

    if mode_clean == "preview":
        proposal_id = replan_result["proposal_id"]
        save_replan_proposal(
            proposal_id,
            {
                "proposal_id": proposal_id,
                "trip_id": trip_id,
                "trigger_type": payload.trigger_type,
                "target_day_number": replan_result["target_day_number"],
                "old_itinerary": replan_result["old_itinerary"],
                "new_itinerary": replan_result["new_itinerary"],
                "diff_summary": replan_result["diff_summary"],
                "explanation": replan_result["explanation"],
                "affected_pois": replan_result["affected_pois"],
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        return {
            "status": "preview",
            "mode": "preview",
            "proposal_id": proposal_id,
            "trip_id": trip_id,
            "trigger_type": payload.trigger_type,
            "target_day_number": replan_result["target_day_number"],
            "old_itinerary": replan_result["old_itinerary"],
            "new_itinerary": replan_result["new_itinerary"],
            "days": replan_result["days"],
            "diff_summary": replan_result["diff_summary"],
            "explanation": replan_result["explanation"],
            "affected_pois": replan_result["affected_pois"],
            "replan_latency_ms": replan_result["replan_latency_ms"],
        }

    # Immediate apply mode
    updated_days = replan_result["days"]
    db_updated, updated_at = _persist_itinerary_days(client, trip_id, existing_days, updated_days, fallback_trip)
    ev = _record_replan_event(
        client=client,
        trip_id=trip_id,
        trigger_type=payload.trigger_type,
        old_itinerary=replan_result["old_itinerary"],
        new_itinerary=updated_days,
        diff_summary=replan_result["diff_summary"],
        explanation=replan_result["explanation"],
        affected_pois=replan_result["affected_pois"],
    )
    try:
        from app.routers.monitor import clear_trip_alerts

        clear_trip_alerts(trip_id)
    except Exception:
        pass

    return {
        "status": "success",
        "mode": "apply",
        "event_id": ev["id"],
        "proposal_id": replan_result["proposal_id"],
        "trip_id": trip_id,
        "trigger_type": payload.trigger_type,
        "explanation": replan_result["explanation"],
        "affected_pois": replan_result["affected_pois"],
        "diff_summary": replan_result["diff_summary"],
        "days": updated_days,
        "persisted_to_db": db_updated,
        "can_undo": True,
        "updated_at": updated_at,
        "replan_latency_ms": replan_result["replan_latency_ms"],
    }


@router.post("/{trip_id}/replan/apply")
def apply_replan_proposal(trip_id: str, payload: ApplyReplanRequest):
    """
    Commit a previously generated `preview` replanning proposal to DB & fallback store,
    log a `replanning_events` entry for Undo, and touch `trips.updated_at`.
    """
    proposal = get_replan_proposal(payload.proposal_id)
    if not proposal or proposal.get("trip_id") != trip_id:
        raise HTTPException(
            status_code=404,
            detail="Không tìm thấy đề xuất tái lập (proposal) hoặc đề xuất đã hết hạn.",
        )

    client, trip, fallback_trip, existing_days = _load_trip_and_days(trip_id)
    if not trip:
        raise HTTPException(status_code=404, detail="Chuyến đi không tồn tại")

    new_days = proposal["new_itinerary"]
    old_days = proposal["old_itinerary"]

    db_updated, updated_at = _persist_itinerary_days(client, trip_id, existing_days, new_days, fallback_trip)
    ev = _record_replan_event(
        client=client,
        trip_id=trip_id,
        trigger_type=proposal.get("trigger_type", "manual"),
        old_itinerary=old_days,
        new_itinerary=new_days,
        diff_summary=proposal.get("diff_summary") or {},
        explanation=proposal.get("explanation") or "",
        affected_pois=proposal.get("affected_pois") or [],
    )
    delete_replan_proposal(payload.proposal_id)
    try:
        from app.routers.monitor import clear_trip_alerts

        clear_trip_alerts(trip_id)
    except Exception:
        pass

    return {
        "status": "applied",
        "event_id": ev["id"],
        "proposal_id": payload.proposal_id,
        "trip_id": trip_id,
        "trigger_type": proposal.get("trigger_type"),
        "days": new_days,
        "diff_summary": proposal.get("diff_summary"),
        "explanation": proposal.get("explanation"),
        "affected_pois": proposal.get("affected_pois") or [],
        "persisted_to_db": db_updated,
        "can_undo": True,
        "updated_at": updated_at,
    }


@router.post("/{trip_id}/replan/undo")
def undo_last_replan(trip_id: str, payload: Optional[UndoReplanRequest] = None):
    """
    Revert the most recent replanning event (or specific `event_id`) by restoring
    `old_itinerary` from `replanning_events`, persisting to DB + fallback store,
    and touching `trips.updated_at`.
    """
    client, trip, fallback_trip, existing_days = _load_trip_and_days(trip_id)
    if not trip:
        raise HTTPException(status_code=404, detail="Chuyến đi không tồn tại")

    req_event_id = payload.event_id if payload else None
    event_to_undo = pop_latest_undoable_replan_event(trip_id, event_id=req_event_id)

    # Also check Supabase `replanning_events` if local history was empty (e.g. server restart)
    if event_to_undo is None and client is not None:
        try:
            q = (
                client.table("replanning_events")
                .select("*")
                .eq("trip_id", trip_id)
                .order("created_at", desc=True)
                .limit(1)
            )
            if req_event_id:
                q = client.table("replanning_events").select("*").eq("trip_id", trip_id).eq("id", req_event_id).limit(1)
            res = q.execute()
            if res.data:
                row = res.data[0]
                event_to_undo = {
                    "id": str(row.get("id")),
                    "db_id": row.get("id"),
                    "old_itinerary": row.get("old_itinerary"),
                    "trigger_type": row.get("trigger_type"),
                }
        except Exception as exc:
            print(f"[Trips] Supabase replanning_events lookup failed for undo: {exc}")

    if not event_to_undo or not event_to_undo.get("old_itinerary"):
        raise HTTPException(status_code=404, detail="Không có lịch sử tái lập nào để hoàn tác.")

    restored_days = event_to_undo["old_itinerary"]
    db_updated, updated_at = _persist_itinerary_days(client, trip_id, existing_days, restored_days, fallback_trip)

    # Remove undone event from Supabase `replanning_events` if present so repeated undo pops prior event
    if client is not None and event_to_undo.get("db_id") is not None:
        try:
            client.table("replanning_events").delete().eq("id", event_to_undo["db_id"]).execute()
        except Exception:
            pass

    remaining = [ev for ev in get_local_replan_events(trip_id) if not ev.get("undone")]

    return {
        "status": "undone",
        "trip_id": trip_id,
        "restored_event_id": str(event_to_undo.get("id")),
        "trigger_type": event_to_undo.get("trigger_type"),
        "days": restored_days,
        "persisted_to_db": db_updated,
        "remaining_undo_count": len(remaining),
        "can_undo": len(remaining) > 0,
        "updated_at": updated_at,
    }


@router.get("/{trip_id}/replan/history")
def get_replan_history(trip_id: str):
    """Return replanning event history (local + Supabase `replanning_events`) and Undo availability."""
    events = get_local_replan_events(trip_id)
    if not events:
        client = get_supabase_client()
        if client is not None:
            try:
                res = (
                    client.table("replanning_events")
                    .select("id, trigger_type, trigger_data, created_at")
                    .eq("trip_id", trip_id)
                    .order("created_at", desc=False)
                    .limit(50)
                    .execute()
                )
                for row in res.data or []:
                    td = row.get("trigger_data") if isinstance(row.get("trigger_data"), dict) else {}
                    events.append(
                        {
                            "id": str(row.get("id")),
                            "trigger_type": row.get("trigger_type"),
                            "explanation": td.get("explanation", ""),
                            "affected_pois": td.get("affected", []),
                            "diff_summary": td.get("diff_summary"),
                            "undone": False,
                            "created_at": row.get("created_at"),
                        }
                    )
            except Exception:
                pass

    undoable = [ev for ev in events if not ev.get("undone")]
    summary_events = [
        {
            "id": ev.get("id"),
            "trigger_type": ev.get("trigger_type"),
            "explanation": ev.get("explanation"),
            "affected_pois": ev.get("affected_pois", []),
            "diff_summary": ev.get("diff_summary"),
            "undone": bool(ev.get("undone")),
            "created_at": ev.get("created_at"),
        }
        for ev in reversed(events)
    ]
    return {
        "trip_id": trip_id,
        "events": summary_events,
        "can_undo": len(undoable) > 0,
        "undoable_count": len(undoable),
    }
