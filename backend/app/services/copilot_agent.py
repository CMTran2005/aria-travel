"""
Agentic AI Travel Copilot for ARIA (P4).

Architecture:
- LangChain Tool Calling Agent on Groq (`llama-3.3-70b-versatile`) with OpenRouter fallback.
- Smart Deterministic Fallback Router: guarantees 100% reliable tool execution and grounded
  Vietnamese XAI responses even when LLM keys are missing, rate-limited, or offline.
- 6 Real Executable Tools:
    1. `search_pois_rag(query, city, indoor_only, max_cost_usd)`
    2. `get_trip_weather_forecast(trip_id, day_number)`
    3. `propose_replan_tool(trip_id, trigger_type, day_number, closed_poi_name, delay_minutes)`
    4. `reoptimize_pareto_tool(trip_id, preference_focus)`
    5. `swap_or_modify_poi_tool(trip_id, day_number, remove_poi_name, add_poi_query, max_cost_usd)`
    6. `explain_pareto_tradeoffs_tool(trip_id)`
- Human-in-the-loop Preview Diff:
    Every schedule-modifying tool runs in `preview` mode, generating a `proposal_id` +
    quantitative `proposed_diff` (Δkm, Δminutes, Δcost, Stability%, added/removed/swaps)
    without mutating DB until the user explicitly calls Apply (or Reject).
- Persistent Conversation Memory per `trip_id` (Supabase `copilot_messages` + local JSON fallback).
"""

from __future__ import annotations

import copy
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.core.supabase import get_supabase_client
from app.data.vietnam_provinces_2025 import normalize_place_text, resolve_province
from app.services.ai_agent import generate_quantitative_xai, get_llm
from app.services.fallback_store import (
    append_local_copilot_message,
    delete_replan_proposal,
    get_local_copilot_messages,
    get_replan_proposal,
    save_fallback_trip,
    save_replan_proposal,
    update_local_copilot_proposal_status,
)
from app.services.mo_optimizer import (
    DEFAULT_WEIGHTS,
    optimize_trip_mo_nsga2,
    select_by_weights,
)
from app.services.recommender import recommend_pois
from app.services.replanner import (
    DAY_START_MINUTES,
    _compute_diff_summary,
    _compute_itinerary_metrics,
    _extract_poi_with_item_meta,
    _is_item_frozen,
    _is_item_skipped,
    _poi_coords,
    _safe_parse_minutes,
    _schedule_day_preserving_frozen,
    is_outdoor_poi,
    replan_trip_itinerary,
)
from app.services.routing import get_route_geometry, haversine_distance
from app.services.weather import get_slot_weather_risk, get_weather_forecast

FOCUS_WEIGHT_MAP: Dict[str, Dict[str, float]] = {
    "experience": {"experience": 0.60, "travel": 0.15, "cost": 0.10, "comfort": 0.15},
    "travel": {"experience": 0.15, "travel": 0.55, "cost": 0.15, "comfort": 0.15},
    "cost": {"experience": 0.15, "travel": 0.15, "cost": 0.55, "comfort": 0.15},
    "comfort": {"experience": 0.15, "travel": 0.25, "cost": 0.10, "comfort": 0.50},
    "balanced": dict(DEFAULT_WEIGHTS),
}

FOCUS_LABELS_VI: Dict[str, str] = {
    "experience": "ưu tiên Trải nghiệm & Đa dạng tối đa",
    "travel": "ưu tiên Ít di chuyển, lộ trình gọn nhẹ",
    "cost": "ưu tiên Tiết kiệm chi phí tối đa",
    "comfort": "ưu tiên Thoải mái, thư giãn & An toàn thời tiết",
    "balanced": "Cân bằng đa mục tiêu (Điểm khuỷu Pareto)",
}

FOCUS_PREFERRED_SOL_ID: Dict[str, str] = {
    "experience": "max_experience",
    "travel": "min_travel",
    "cost": "min_cost",
    "comfort": "weather_safe",
    "balanced": "knee_balanced",
}


# ---------------------------------------------------------------------------
# Internal Helpers: Trip Loading, City POIs, Message Persistence
# ---------------------------------------------------------------------------


def _load_trip_context(trip_id: str) -> Tuple[Any, Optional[Dict[str, Any]], Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    from app.routers.trips import _load_trip_and_days

    return _load_trip_and_days(trip_id)


def _fetch_scored_city_pois(
    trip: Dict[str, Any],
    weather_forecast: Optional[Dict[str, Any]] = None,
) -> Tuple[str, Optional[str], Tuple[float, float], List[Dict[str, Any]]]:
    from app.routers.trips import _fetch_city_pois

    resolved = resolve_province(trip.get("city", ""))
    target_city = resolved["city"] if resolved else (trip.get("city") or "TP. Đà Nẵng")
    target_sub_area = trip.get("sub_area") or (resolved.get("sub_area") if resolved else None)
    default_center = (
        (float(resolved["province"]["center_lat"]), float(resolved["province"]["center_lon"]))
        if resolved
        else (16.0544, 108.2022)
    )

    raw_pois = _fetch_city_pois(target_city, target_sub_area, default_center)
    prefs = trip.get("preferences") if isinstance(trip.get("preferences"), dict) else {}

    try:
        scored = recommend_pois(
            city=target_city,
            intent=prefs,
            candidate_pois=raw_pois,
            user_id=trip.get("user_id"),
            weather_context=weather_forecast,
            sub_area=target_sub_area,
            use_llm_rerank=False,
        )
    except Exception:
        scored = [
            {**row, "ai_score": round(min(10.0, float(row.get("rating") or 4.5) * 2.0), 1)}
            for row in raw_pois
        ]

    city_center = (
        (float(scored[0]["latitude"]), float(scored[0]["longitude"]))
        if scored and scored[0].get("latitude") is not None
        else default_center
    )
    return target_city, target_sub_area, city_center, scored


def _format_rag_poi(p: Dict[str, Any]) -> Dict[str, Any]:
    cost_usd = round(float(p.get("avg_cost_usd") or 0.0), 2)
    return {
        "id": int(p["id"]),
        "name": str(p.get("name") or ""),
        "category": str(p.get("category") or ""),
        "city": str(p.get("city") or ""),
        "sub_area": p.get("sub_area"),
        "address": p.get("address") or "",
        "opening_hours": p.get("opening_hours"),
        "avg_cost_usd": cost_usd,
        "avg_cost_vnd": int(round(cost_usd * 25000)),
        "avg_duration_minutes": int(p.get("avg_duration_minutes") or 60),
        "indoor_outdoor": str(p.get("indoor_outdoor") or "both"),
        "is_meal_spot": bool(p.get("is_meal_spot", False)),
        "rating": round(float(p.get("rating") or 4.5), 2),
        "ai_score": round(float(p.get("ai_score") or 7.5), 2),
        "description_vi": str(p.get("description_vi") or p.get("ai_reason") or ""),
        "tags": list(p.get("tags") or [])[:6],
    }


def _normalize_focus(raw_focus: str) -> str:
    norm = normalize_place_text(raw_focus or "")
    if any(k in norm for k in ("travel", "di chuyen", "met", "gan", "rut gon", "nhanh", "it di", "short")):
        return "travel"
    if any(k in norm for k in ("cost", "re", "tiet kiem", "budget", "ngan sach", "cheap", "money")):
        return "cost"
    if any(k in norm for k in ("comfort", "thoai mai", "thu gian", "mua", "thoi tiet", "weather", "relax", "nhe nhang")):
        return "comfort"
    if any(k in norm for k in ("experience", "trai nghiem", "da dang", "nhieu diem", "kham pha", "rich", "max")):
        return "experience"
    return "balanced"


def _persist_copilot_message(
    trip_id: str,
    role: str,
    content: str,
    tool_calls: Optional[List[Dict[str, Any]]] = None,
    proposed_diff: Optional[Dict[str, Any]] = None,
    proposal_id: Optional[str] = None,
    rag_sources: Optional[List[Dict[str, Any]]] = None,
    status: str = "info",
) -> Dict[str, Any]:
    created_at = datetime.now(timezone.utc).isoformat()
    db_id: Optional[Any] = None

    # Pack proposal_id & rag_sources into proposed_diff metadata for Supabase JSONB compatibility
    db_proposed_diff = None
    if proposed_diff is not None:
        db_proposed_diff = dict(proposed_diff)
        if proposal_id:
            db_proposed_diff["proposal_id"] = proposal_id

    client = get_supabase_client()
    if client is not None:
        try:
            row = {
                "trip_id": trip_id,
                "role": role,
                "content": content,
                "tool_calls": tool_calls or [],
                "proposed_diff": db_proposed_diff,
                "status": status if status in ("pending", "applied", "rejected", "info") else "info",
            }
            ins = client.table("copilot_messages").insert(row).execute()
            if ins.data and ins.data[0].get("id") is not None:
                db_id = ins.data[0]["id"]
                created_at = ins.data[0].get("created_at") or created_at
        except Exception as exc:
            print(f"[Copilot] Supabase copilot_messages insert fallback for {trip_id}: {exc}")

    local_msg = append_local_copilot_message(
        trip_id,
        {
            "id": db_id,
            "trip_id": trip_id,
            "role": role,
            "content": content,
            "tool_calls": tool_calls or [],
            "proposed_diff": db_proposed_diff,
            "proposal_id": proposal_id,
            "rag_sources": rag_sources or [],
            "status": status,
            "created_at": created_at,
        },
    )
    return local_msg


def get_copilot_history(trip_id: str, limit: int = 50) -> List[Dict[str, Any]]:
    """Load Copilot conversation history for `trip_id` (local cache + Supabase fallback)."""
    local_msgs = get_local_copilot_messages(trip_id, limit=limit)
    if local_msgs:
        return local_msgs

    client = get_supabase_client()
    if client is not None:
        try:
            res = (
                client.table("copilot_messages")
                .select("*")
                .eq("trip_id", trip_id)
                .order("created_at", desc=False)
                .limit(limit)
                .execute()
            )
            out: List[Dict[str, Any]] = []
            for row in res.data or []:
                pdiff = row.get("proposed_diff")
                pid = pdiff.get("proposal_id") if isinstance(pdiff, dict) else None
                out.append(
                    {
                        "id": row.get("id"),
                        "trip_id": trip_id,
                        "role": row.get("role", "assistant"),
                        "content": row.get("content", ""),
                        "tool_calls": row.get("tool_calls") or [],
                        "proposed_diff": pdiff,
                        "proposal_id": pid,
                        "rag_sources": [],
                        "status": row.get("status", "info"),
                        "created_at": row.get("created_at"),
                    }
                )
            return out
        except Exception as exc:
            print(f"[Copilot] Supabase copilot_messages fetch fallback for {trip_id}: {exc}")

    return []


def _update_copilot_message_status(trip_id: str, proposal_id: str, status: str) -> None:
    update_local_copilot_proposal_status(trip_id, proposal_id, status)
    client = get_supabase_client()
    if client is not None:
        try:
            res = (
                client.table("copilot_messages")
                .select("id, proposed_diff")
                .eq("trip_id", trip_id)
                .eq("status", "pending")
                .execute()
            )
            for row in res.data or []:
                pdiff = row.get("proposed_diff")
                if isinstance(pdiff, dict) and str(pdiff.get("proposal_id")) == str(proposal_id):
                    client.table("copilot_messages").update({"status": status}).eq("id", row["id"]).execute()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 6 Real Executable Copilot Tools
# ---------------------------------------------------------------------------


def search_pois_rag(
    query: str,
    city: str = "",
    indoor_only: bool = False,
    max_cost_usd: Optional[float] = None,
    trip_id: Optional[str] = None,
    limit: int = 6,
) -> Dict[str, Any]:
    """
    Tool 1: Semantic RAG POI search grounded in ARIA's 1,020-POI dataset / pgvector.
    Returns verified opening_hours, cost, indoor/outdoor, rating, and Vietnamese description.
    """
    target_city = (city or "").strip()
    target_sub_area: Optional[str] = None
    user_id: Optional[str] = None
    exclude_ids: Set[int] = set()

    if not target_city and trip_id:
        _, trip, _, existing_days = _load_trip_context(trip_id)
        if trip:
            target_city = str(trip.get("city") or "TP. Đà Nẵng")
            target_sub_area = trip.get("sub_area")
            user_id = trip.get("user_id")
            for d in existing_days:
                for it in d.get("items") or []:
                    if it.get("poi_id") is not None:
                        exclude_ids.add(int(it["poi_id"]))

    if not target_city:
        resolved_q = resolve_province(query)
        target_city = resolved_q["city"] if resolved_q else "TP. Đà Nẵng"

    resolved = resolve_province(target_city)
    canonical_city = resolved["city"] if resolved else target_city
    if not target_sub_area and resolved:
        target_sub_area = resolved.get("sub_area")

    # Infer category filter from query if strongly food/cafe focused
    norm_q = normalize_place_text(query)
    cat_filter: Optional[str] = None
    if any(k in norm_q for k in ("quan an", "nha hang", "an trua", "an toi", "am thuc", "chay", "hai san", "bun", "pho", "mi quang")):
        cat_filter = "food"
    elif any(k in norm_q for k in ("ca phe", "cafe", "coffee", "tra sua")):
        cat_filter = "cafe"

    results = recommend_pois(
        city=canonical_city,
        query_override=query,
        sub_area=target_sub_area,
        user_id=user_id,
        indoor_only=bool(indoor_only),
        max_cost_usd=max_cost_usd,
        category_filter=cat_filter,
        use_llm_rerank=False,
        limit=max(1, min(int(limit), 12)),
    )

    # Relax category filter if too narrow, while strictly honoring indoor_only & max_cost_usd
    if not results and cat_filter is not None:
        results = recommend_pois(
            city=canonical_city,
            query_override=query,
            sub_area=target_sub_area,
            user_id=user_id,
            indoor_only=bool(indoor_only),
            max_cost_usd=max_cost_usd,
            category_filter=None,
            use_llm_rerank=False,
            limit=max(1, min(int(limit), 12)),
        )

    formatted = [_format_rag_poi(p) for p in results]
    retrieval_source = (
        results[0].get("score_breakdown", {}).get("retrieval_source", "local_semantic")
        if results
        else "local_semantic"
    )
    return {
        "status": "ok",
        "city": canonical_city,
        "query": query,
        "indoor_only": bool(indoor_only),
        "max_cost_usd": max_cost_usd,
        "retrieval_source": retrieval_source,
        "count": len(formatted),
        "pois": formatted,
    }


def get_trip_weather_forecast(trip_id: str, day_number: int = 1) -> Dict[str, Any]:
    """
    Tool 2: Read 5-day / 3-hour OpenWeatherMap forecast for a trip's city and evaluate
    weather risk for each scheduled time slot on `day_number`.
    """
    _, trip, _, existing_days = _load_trip_context(trip_id)
    if not trip:
        return {"status": "error", "error": f"Không tìm thấy chuyến đi {trip_id}"}

    city = str(trip.get("city") or "TP. Đà Nẵng")
    forecast = get_weather_forecast(city)
    day_num = max(1, int(day_number or 1))
    day_offset = day_num - 1

    all_slots = forecast.get("slots") or []
    day_slots = [sl for sl in all_slots if int(sl.get("day_offset", -1)) == day_offset]
    if not day_slots and all_slots:
        avail = sorted({int(sl.get("day_offset", 0)) for sl in all_slots})
        nearest = min(avail, key=lambda d: abs(d - day_offset))
        day_slots = [sl for sl in all_slots if int(sl.get("day_offset", -1)) == nearest]

    daily_list = forecast.get("daily_summary") or []
    day_summary = next(
        (d for d in daily_list if int(d.get("day_offset", -1)) == day_offset),
        daily_list[0] if daily_list else {},
    )

    target_day = next(
        (d for d in existing_days if int(d.get("day_number") or 0) == day_num),
        existing_days[0] if existing_days else None,
    )
    exposed_outdoor_stops: List[Dict[str, Any]] = []
    if target_day:
        for it in target_day.get("items") or []:
            poi = it.get("poi") or {}
            st_m = _safe_parse_minutes(it.get("planned_start"), 540)
            en_m = _safe_parse_minutes(it.get("planned_end"), st_m + 60)
            slot_info = get_slot_weather_risk(forecast, day_offset, st_m, en_m)
            if is_outdoor_poi(poi):
                exposed_outdoor_stops.append(
                    {
                        "poi_id": it.get("poi_id"),
                        "name": poi.get("name"),
                        "time": f"{it.get('planned_start')}–{it.get('planned_end')}",
                        "pop": slot_info["pop"],
                        "risk_score": slot_info["risk_score"],
                        "condition": slot_info["condition"],
                    }
                )

    max_pop = max((float(sl.get("pop", 0.0)) for sl in day_slots), default=0.0)
    max_risk = max((float(sl.get("risk_score", 0.0)) for sl in day_slots), default=0.0)

    return {
        "status": "ok",
        "trip_id": trip_id,
        "city": forecast.get("canonical_city") or city,
        "day_number": day_num,
        "source": forecast.get("source", "openweathermap"),
        "daily_summary": day_summary,
        "max_rain_prob": round(max_pop, 2),
        "max_risk_score": round(max_risk, 3),
        "slots_3h": [
            {
                "time": f"{int(sl.get('hour', 0)):02d}:00",
                "temp_c": sl.get("temperature_c"),
                "pop_pct": int(round(float(sl.get("pop", 0.0)) * 100)),
                "rain_3h_mm": sl.get("rain_3h_mm", 0.0),
                "condition": sl.get("condition"),
                "description": sl.get("description"),
                "risk_score": sl.get("risk_score", 0.0),
            }
            for sl in day_slots[:8]
        ],
        "exposed_outdoor_stops": exposed_outdoor_stops,
    }


def propose_replan_tool(
    trip_id: str,
    trigger_type: str = "weather_rain",
    day_number: int = 1,
    closed_poi_name: Optional[str] = None,
    delay_minutes: int = 45,
    current_time_minutes: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Tool 3: Run Adaptive MO-Replanner in `preview` mode to create a Human-in-the-loop
    `proposal_id` + quantitative `proposed_diff` without mutating DB.
    """
    _, trip, _, existing_days = _load_trip_context(trip_id)
    if not trip or not existing_days:
        return {"status": "error", "error": f"Không tìm thấy chuyến đi {trip_id}"}

    trig = str(trigger_type or "weather_rain").strip().lower()
    if trig not in ("weather_rain", "poi_closed", "traffic_delay", "manual"):
        trig = "weather_rain"

    target_day_num = max(1, min(int(day_number or 1), len(existing_days)))
    weather_forecast = get_weather_forecast(str(trip.get("city") or "TP. Đà Nẵng"))
    _, _, city_center, candidate_pois = _fetch_scored_city_pois(trip, weather_forecast)

    # Resolve closed_poi_name -> closed_poi_id (and adjust day_number if POI is on another day)
    closed_poi_id: Optional[int] = None
    if trig == "poi_closed" and closed_poi_name:
        q_norm = normalize_place_text(closed_poi_name)
        for d in existing_days:
            for it in d.get("items") or []:
                p_name = normalize_place_text(str((it.get("poi") or {}).get("name") or ""))
                if q_norm and (q_norm in p_name or p_name in q_norm):
                    closed_poi_id = int(it["poi_id"])
                    target_day_num = int(d.get("day_number") or target_day_num)
                    break
            if closed_poi_id is not None:
                break

    # If user explicitly says it's raining, ensure rain override activates weather swap even on clear forecast days
    sim_overrides: Optional[Dict[str, Any]] = None
    if trig == "weather_rain":
        day_slots = [
            sl for sl in (weather_forecast.get("slots") or [])
            if int(sl.get("day_offset", -1)) == (target_day_num - 1)
        ]
        max_pop = max((float(sl.get("pop", 0.0)) for sl in day_slots), default=0.0)
        if max_pop < 0.55:
            sim_overrides = {"rain_slot": "all_day", "rain_prob": 0.90}

    result = replan_trip_itinerary(
        current_days=existing_days,
        all_candidate_pois=candidate_pois,
        trigger_type=trig,
        target_day_number=target_day_num,
        closed_poi_id=closed_poi_id,
        delay_minutes=max(5, int(delay_minutes or 45)),
        city_center=city_center,
        current_time_minutes=current_time_minutes,
        weather_forecast=weather_forecast,
        simulation_overrides=sim_overrides,
        mode="preview",
        compute_osrm_geometry=True,
    )

    diff = dict(result["diff_summary"])
    rain_prob = 0.90 if sim_overrides else float(weather_forecast.get("rain_prob") or 0.15)
    xai = generate_quantitative_xai(
        delta_km=diff["delta_km"],
        delta_minutes=diff["delta_minutes"],
        delta_cost_usd=diff["delta_cost_usd"],
        delta_utility=diff["delta_utility"],
        stability_pct=diff["stability_pct"],
        rain_prob=rain_prob if trig == "weather_rain" else 0.0,
        risk_reduction_pct=diff.get("risk_reduction_pct", 0.0),
        context_type="replan",
        extra_context={
            "trigger_type": trig,
            "day_number": target_day_num,
            "swapped_cross_day": diff.get("swapped_cross_day") or [],
            "action_summary": diff.get("xai_explanation"),
        },
        use_llm=False,
    )
    diff["xai_explanation"] = xai["summary"]
    diff["key_tradeoffs"] = xai["key_tradeoffs"]

    proposal_id = result["proposal_id"]
    save_replan_proposal(
        proposal_id,
        {
            "proposal_id": proposal_id,
            "trip_id": trip_id,
            "source": "copilot",
            "trigger_type": trig,
            "target_day_number": target_day_num,
            "old_itinerary": result["old_itinerary"],
            "new_itinerary": result["new_itinerary"],
            "diff_summary": diff,
            "explanation": xai["summary"],
            "affected_pois": result["affected_pois"],
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    )

    proposed_diff = {
        "proposal_id": proposal_id,
        "action_type": "replan",
        "trigger_type": trig,
        "target_day_number": target_day_num,
        "title": f"Đề xuất Tái lập Ngày {target_day_num} ({trig})",
        "diff_summary": diff,
        "affected_pois": result["affected_pois"],
        "old_itinerary": result["old_itinerary"],
        "new_itinerary": result["new_itinerary"],
        "replan_latency_ms": result["replan_latency_ms"],
    }

    return {
        "status": "preview",
        "proposal_id": proposal_id,
        "proposed_diff": proposed_diff,
        "explanation": xai["summary"],
        "affected_pois": result["affected_pois"],
    }


def reoptimize_pareto_tool(
    trip_id: str,
    preference_focus: str = "travel",
) -> Dict[str, Any]:
    """
    Tool 4: Re-select or re-run Hybrid NSGA-II (MO-TOPTW) under a new objective focus
    (`experience` | `travel` | `cost` | `comfort` | `balanced`) and return a `preview` proposal.
    """
    _, trip, _, existing_days = _load_trip_context(trip_id)
    if not trip or not existing_days:
        return {"status": "error", "error": f"Không tìm thấy chuyến đi {trip_id}"}

    focus = _normalize_focus(preference_focus)
    target_weights = dict(FOCUS_WEIGHT_MAP[focus])
    focus_label_vi = FOCUS_LABELS_VI[focus]
    preferred_sol_id = FOCUS_PREFERRED_SOL_ID[focus]

    weather_forecast = get_weather_forecast(str(trip.get("city") or "TP. Đà Nẵng"))
    target_city, _, city_center, candidate_pois = _fetch_scored_city_pois(trip, weather_forecast)

    old_days = copy.deepcopy(existing_days)
    existing_day_ids = {int(d.get("day_number") or (i + 1)): d.get("id") for i, d in enumerate(old_days)}
    old_sig = tuple(
        tuple(int(it["poi_id"]) for it in (d.get("items") or []))
        for d in old_days
    )

    pareto_solutions = list(trip.get("pareto_solutions") or [])
    chosen_sol: Optional[Dict[str, Any]] = None
    updated_pareto_solutions = pareto_solutions
    updated_hv = float(trip.get("hypervolume") or (trip.get("objective_metrics") or {}).get("hypervolume") or 0.0)

    # First try choosing a distinct representative from existing Pareto front
    def _focus_sort_key(sol: Dict[str, Any]) -> Tuple[float, ...]:
        m = sol.get("metrics") or {}
        if focus == "travel":
            return (float(m.get("total_distance_km", 9999.0)), float(m.get("total_travel_minutes", 9999.0)))
        if focus == "cost":
            return (float(m.get("total_cost_usd", 9999.0)), float(m.get("total_distance_km", 9999.0)))
        if focus == "comfort":
            return (float(m.get("weather_risk", 9999.0)), float(m.get("total_distance_km", 9999.0)))
        if focus == "experience":
            return (-float(m.get("utility_score", 0.0)), float(m.get("total_distance_km", 9999.0)))
        return (float(m.get("total_distance_km", 9999.0)), -float(m.get("utility_score", 0.0)))

    def _sol_sig(sol: Dict[str, Any]) -> Tuple[Tuple[int, ...], ...]:
        return tuple(
            tuple(int(it["poi_id"]) for it in (d.get("items") or []) if it.get("poi_id") is not None)
            for d in (sol.get("days") or [])
        )

    if pareto_solutions:
        direct_match = next(
            (s for s in pareto_solutions if s.get("solution_id") == preferred_sol_id),
            None,
        )
        candidate_order: List[Dict[str, Any]] = []
        if direct_match:
            candidate_order.append(direct_match)
        weighted_pick = select_by_weights(pareto_solutions, target_weights)
        if weighted_pick and weighted_pick not in candidate_order:
            candidate_order.append(weighted_pick)
        for s in sorted(pareto_solutions, key=_focus_sort_key):
            if s not in candidate_order:
                candidate_order.append(s)

        for cand in candidate_order:
            if cand.get("days") and _sol_sig(cand) != old_sig:
                chosen_sol = copy.deepcopy(cand)
                break

    # Otherwise re-run Hybrid NSGA-II MO-TOPTW tailored to the new preference focus
    if chosen_sol is None:
        prefs = trip.get("preferences") if isinstance(trip.get("preferences"), dict) else {}
        pace = "relaxed" if focus in ("travel", "comfort") else ("packed" if focus == "experience" else str(prefs.get("pace") or "balanced"))
        budget_usd = float(trip.get("budget_usd") or prefs.get("budget_usd") or 120.0)
        if focus == "cost":
            budget_usd = max(25.0, round(budget_usd * 0.75, 2))

        mo_res = optimize_trip_mo_nsga2(
            candidate_pois=candidate_pois,
            num_days=len(old_days),
            budget_usd=budget_usd,
            city_center=city_center,
            pace=pace,
            must_visit=prefs.get("must_visit") or [],
            avoid=prefs.get("avoid") or [],
            objective_weights=target_weights,
            weather_forecast=weather_forecast,
            use_osrm=False,
            pop_size=36,
            generations=24,
            seed=77 if focus == "travel" else 42,
        )
        updated_pareto_solutions = mo_res["pareto_solutions"]
        updated_hv = float(mo_res.get("hypervolume") or 0.0)
        direct_match = next(
            (s for s in updated_pareto_solutions if s.get("solution_id") == preferred_sol_id),
            None,
        )
        fresh_candidates = [c for c in [direct_match, mo_res["selected_solution"], *sorted(updated_pareto_solutions, key=_focus_sort_key)] if c]
        chosen_sol = copy.deepcopy(
            next((c for c in fresh_candidates if c.get("days") and _sol_sig(c) != old_sig), fresh_candidates[0])
        )

    # Collect frozen (`visited` or `is_locked`) items from `old_days` so they are NEVER overwritten
    frozen_by_day: Dict[int, List[Dict[str, Any]]] = {}
    all_frozen_poi_ids: Set[int] = set()
    for idx, od in enumerate(old_days):
        dn = int(od.get("day_number") or (idx + 1))
        f_items = [copy.deepcopy(it) for it in (od.get("items") or []) if _is_item_frozen(it, set(), set())]
        if f_items:
            frozen_by_day[dn] = f_items
            for fi in f_items:
                if fi.get("poi_id") is not None:
                    all_frozen_poi_ids.add(int(fi["poi_id"]))
    total_frozen_count = sum(len(v) for v in frozen_by_day.values())

    new_days = copy.deepcopy(chosen_sol.get("days") or [])
    used_across_days: Set[int] = set(all_frozen_poi_ids)

    for idx, d in enumerate(new_days):
        dn = int(d.get("day_number") or (idx + 1))
        d["day_number"] = dn
        if dn in existing_day_ids and existing_day_ids[dn] is not None:
            d["id"] = existing_day_ids[dn]

        day_frozen = frozen_by_day.get(dn, [])
        if total_frozen_count > 0:
            if day_frozen:
                # Keep frozen items at their pinned slots and fill remaining slots with non-duplicate POIs
                movable_pois: List[Dict[str, Any]] = []
                max_day_items = max(len(d.get("items") or []), len(day_frozen))
                for it in d.get("items") or []:
                    pid = it.get("poi_id")
                    if pid is None or int(pid) in used_across_days:
                        continue
                    if len(day_frozen) + len(movable_pois) >= max_day_items:
                        break
                    used_across_days.add(int(pid))
                    movable_pois.append(_extract_poi_with_item_meta(it))

                d["items"] = _schedule_day_preserving_frozen(
                    day_number=dn,
                    frozen_items=day_frozen,
                    movable_pois=movable_pois,
                    start_pos=city_center,
                    start_time_minutes=DAY_START_MINUTES,
                    skipped_items=[],
                )
            else:
                # Re-index surviving non-duplicate items cleanly and record their IDs
                kept_items: List[Dict[str, Any]] = []
                for it in d.get("items") or []:
                    pid = it.get("poi_id")
                    if pid is None or int(pid) in used_across_days:
                        continue
                    used_across_days.add(int(pid))
                    kept_items.append(it)
                for order_idx, it in enumerate(kept_items, start=1):
                    it["visit_order"] = order_idx
                d["items"] = kept_items

        coords = [_poi_coords(it.get("poi") or {}, city_center) for it in (d.get("items") or [])]
        d["route_geometry"] = get_route_geometry(coords) if len(coords) >= 2 else [[lat, lon] for lat, lon in coords]

    diff = _compute_diff_summary(
        old_days=old_days,
        new_days=new_days,
        forecast=weather_forecast,
        fallback_center=city_center,
        swapped_cross_day=[],
        frozen_count=total_frozen_count,
        trigger_type="manual",
        target_day_number=1,
        delay_minutes=0,
    )

    xai = generate_quantitative_xai(
        delta_km=diff["delta_km"],
        delta_minutes=diff["delta_minutes"],
        delta_cost_usd=diff["delta_cost_usd"],
        delta_utility=diff["delta_utility"],
        stability_pct=diff["stability_pct"],
        rain_prob=float(weather_forecast.get("rain_prob") or 0.0),
        risk_reduction_pct=diff.get("risk_reduction_pct", 0.0),
        context_type="reoptimize",
        extra_context={
            "focus": focus,
            "focus_label": focus_label_vi,
            "target_solution_label": chosen_sol.get("label"),
            "city": target_city,
        },
        use_llm=False,
    )
    diff["xai_explanation"] = xai["summary"]
    diff["key_tradeoffs"] = xai["key_tradeoffs"]

    proposal_id = str(uuid.uuid4())
    affected: List[str] = [
        f"Phương án Pareto: {chosen_sol.get('label', preferred_sol_id)}",
        f"Trọng số mới: {focus_label_vi}",
    ]
    for p in diff.get("added_pois", [])[:3]:
        affected.append(f"+ {p['name']} (N{p['day_number']})")
    for p in diff.get("removed_pois", [])[:3]:
        affected.append(f"- {p['name']} (N{p['day_number']})")

    save_replan_proposal(
        proposal_id,
        {
            "proposal_id": proposal_id,
            "trip_id": trip_id,
            "source": "copilot",
            "trigger_type": f"pareto_{focus}",
            "target_day_number": 1,
            "old_itinerary": old_days,
            "new_itinerary": new_days,
            "diff_summary": diff,
            "explanation": xai["summary"],
            "affected_pois": affected,
            "pareto_update": {
                "selected_solution_id": chosen_sol.get("solution_id", preferred_sol_id),
                "objective_weights": target_weights,
                "pareto_solutions": updated_pareto_solutions,
                "objective_metrics": {
                    **(chosen_sol.get("metrics") or {}),
                    "normalized_scores": chosen_sol.get("normalized_scores") or {},
                    "hypervolume": updated_hv,
                },
                "hypervolume": updated_hv,
            },
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    )

    proposed_diff = {
        "proposal_id": proposal_id,
        "action_type": "reoptimize_pareto",
        "preference_focus": focus,
        "target_solution_id": chosen_sol.get("solution_id", preferred_sol_id),
        "target_solution_label": chosen_sol.get("label", focus_label_vi),
        "objective_weights": target_weights,
        "title": f"Tái tối ưu Pareto: {chosen_sol.get('label', focus_label_vi)}",
        "diff_summary": diff,
        "affected_pois": affected,
        "old_itinerary": old_days,
        "new_itinerary": new_days,
    }

    return {
        "status": "preview",
        "proposal_id": proposal_id,
        "preference_focus": focus,
        "target_solution_id": chosen_sol.get("solution_id", preferred_sol_id),
        "target_label": chosen_sol.get("label", focus_label_vi),
        "proposed_diff": proposed_diff,
        "explanation": xai["summary"],
    }


def _is_meal_item(item: Dict[str, Any]) -> bool:
    poi = item.get("poi") or {}
    if bool(poi.get("is_meal_spot")):
        return True
    cat = str(poi.get("category") or "").lower()
    if "restaurant" in cat or "food" in cat:
        return True
    tags = {str(t).lower() for t in (poi.get("tags") or [])}
    return bool(tags & {"food", "local_food", "street_food", "seafood", "dining", "specialty"})


def swap_or_modify_poi_tool(
    trip_id: str,
    day_number: int = 1,
    remove_poi_name: Optional[str] = None,
    add_poi_query: str = "",
    max_cost_usd: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Tool 5: Find a verified replacement POI via RAG, swap it into `day_number`,
    re-schedule timeline preserving frozen items, recompute route geometry, and return `preview` diff.
    """
    _, trip, _, existing_days = _load_trip_context(trip_id)
    if not trip or not existing_days:
        return {"status": "error", "error": f"Không tìm thấy chuyến đi {trip_id}"}

    old_days = copy.deepcopy(existing_days)
    working_days = copy.deepcopy(existing_days)

    target_day_num = max(1, min(int(day_number or 1), len(working_days)))
    target_day = next(
        (d for d in working_days if int(d.get("day_number") or 0) == target_day_num),
        working_days[0],
    )
    target_day_num = int(target_day.get("day_number") or 1)

    weather_forecast = get_weather_forecast(str(trip.get("city") or "TP. Đà Nẵng"))
    target_city, target_sub_area, city_center, _ = _fetch_scored_city_pois(trip, weather_forecast)

    q_norm = normalize_place_text(add_poi_query or "")
    wants_meal = any(
        k in q_norm
        for k in ("an trua", "an toi", "an sang", "quan an", "nha hang", "chay", "hai san", "dac san", "food", "lunch", "dinner")
    )
    wants_lunch = any(k in q_norm for k in ("trua", "lunch"))
    wants_dinner = any(k in q_norm for k in ("toi", "dinner"))
    wants_cafe = any(k in q_norm for k in ("ca phe", "cafe", "coffee"))
    wants_indoor = any(k in q_norm for k in ("trong nha", "indoor", "tranh mua", "mua"))
    wants_cheaper = any(k in q_norm for k in ("re hon", "tiet kiem", "binh dan", "cheaper", "duoi"))

    # Locate item to remove (respecting frozen status)
    remove_idx: Optional[int] = None
    target_items = list(target_day.get("items") or [])

    if remove_poi_name:
        rn = normalize_place_text(remove_poi_name)
        for idx, it in enumerate(target_items):
            pn = normalize_place_text(str((it.get("poi") or {}).get("name") or ""))
            if rn and (rn in pn or pn in rn):
                remove_idx = idx
                break
        # Search other days if not found on specified day
        if remove_idx is None:
            for d in working_days:
                for idx, it in enumerate(d.get("items") or []):
                    pn = normalize_place_text(str((it.get("poi") or {}).get("name") or ""))
                    if rn and (rn in pn or pn in rn):
                        target_day = d
                        target_day_num = int(d.get("day_number") or 1)
                        target_items = list(target_day.get("items") or [])
                        remove_idx = idx
                        break
                if remove_idx is not None:
                    break

    if remove_idx is None:
        unfrozen_indices = [
            i for i, it in enumerate(target_items)
            if not _is_item_frozen(it, set(), set()) and not _is_item_skipped(it)
        ]
        if wants_meal and unfrozen_indices:
            meal_indices = [i for i in unfrozen_indices if _is_meal_item(target_items[i])]
            if meal_indices:
                if wants_lunch:
                    meal_indices.sort(
                        key=lambda i: abs(_safe_parse_minutes(target_items[i].get("planned_start"), 720) - 720)
                    )
                elif wants_dinner:
                    meal_indices.sort(
                        key=lambda i: abs(_safe_parse_minutes(target_items[i].get("planned_start"), 1110) - 1110)
                    )
                elif wants_cheaper:
                    meal_indices.sort(
                        key=lambda i: float((target_items[i].get("poi") or {}).get("avg_cost_usd") or 0.0),
                        reverse=True,
                    )
                remove_idx = meal_indices[0]
            else:
                # Pick midday stop if no explicit meal spot exists on that day
                unfrozen_indices.sort(
                    key=lambda i: abs(_safe_parse_minutes(target_items[i].get("planned_start"), 720) - 720)
                )
                remove_idx = unfrozen_indices[0]
        elif wants_cafe and unfrozen_indices:
            cafe_indices = [
                i for i in unfrozen_indices
                if "cafe" in str((target_items[i].get("poi") or {}).get("category") or "").lower()
            ]
            remove_idx = cafe_indices[0] if cafe_indices else unfrozen_indices[-1]
        elif unfrozen_indices:
            if wants_cheaper:
                unfrozen_indices.sort(
                    key=lambda i: float((target_items[i].get("poi") or {}).get("avg_cost_usd") or 0.0),
                    reverse=True,
                )
                remove_idx = unfrozen_indices[0]
            else:
                remove_idx = unfrozen_indices[-1]

    removed_item: Optional[Dict[str, Any]] = None
    if remove_idx is not None and 0 <= remove_idx < len(target_items):
        cand_rem = target_items[remove_idx]
        if _is_item_frozen(cand_rem, set(), set()):
            return {
                "status": "blocked_frozen",
                "error": (
                    f"Địa điểm '{(cand_rem.get('poi') or {}).get('name')}' đã được đánh dấu Đã đi hoặc Đã ghim cứng, "
                    "không thể tự động thay thế. Vui lòng bỏ ghim trước nếu bạn muốn đổi."
                ),
            }
        removed_item = cand_rem

    # Compute effective max_cost_usd
    eff_max_cost = float(max_cost_usd) if max_cost_usd is not None else None
    if eff_max_cost is None and wants_cheaper and removed_item is not None:
        rem_cost = float((removed_item.get("poi") or {}).get("avg_cost_usd") or 0.0)
        if rem_cost > 2.0:
            eff_max_cost = round(max(1.5, rem_cost - 0.5), 2)

    # Exclude all POIs already used in the trip so we never introduce duplicates
    used_trip_poi_ids: Set[int] = {
        int(it["poi_id"])
        for d in working_days
        for it in (d.get("items") or [])
        if it.get("poi_id") is not None
    }

    search_query = add_poi_query.strip() if add_poi_query else "địa điểm nổi bật ẩm thực đặc sản"
    cat_filter = "food" if wants_meal else ("cafe" if wants_cafe else None)

    rag_candidates = recommend_pois(
        city=target_city,
        query_override=search_query,
        sub_area=target_sub_area,
        user_id=trip.get("user_id"),
        weather_context=weather_forecast,
        indoor_only=wants_indoor,
        max_cost_usd=eff_max_cost,
        category_filter=cat_filter,
        exclude_ids=used_trip_poi_ids,
        use_llm_rerank=False,
        limit=8,
    )
    if not rag_candidates and cat_filter is not None:
        rag_candidates = recommend_pois(
            city=target_city,
            query_override=search_query,
            sub_area=target_sub_area,
            user_id=trip.get("user_id"),
            weather_context=weather_forecast,
            indoor_only=wants_indoor,
            max_cost_usd=eff_max_cost,
            category_filter=None,
            exclude_ids=used_trip_poi_ids,
            use_llm_rerank=False,
            limit=8,
        )

    if not rag_candidates:
        return {
            "status": "no_candidate",
            "error": (
                f"Không tìm thấy địa điểm phù hợp tại {target_city}"
                + (f" với mức giá ≤ ${eff_max_cost:.1f} (~{int(eff_max_cost * 25000):,}đ)".replace(",", ".") if eff_max_cost is not None else "")
                + " chưa có trong lịch trình."
            ),
            "rag_sources": [],
        }

    # Compute geographic anchor for `target_day` so swaps stay close to the day's cluster
    # (prevents jumping 25+ km across merged 2025 provinces e.g. Da Nang <-> Hoi An)
    anchor_coords: Tuple[float, float] = city_center
    if removed_item is not None and isinstance(removed_item.get("poi"), dict):
        anchor_coords = _poi_coords(removed_item["poi"], city_center)
    else:
        day_coords = [
            _poi_coords(it.get("poi") or {}, city_center)
            for it in target_items
            if isinstance(it.get("poi"), dict) and it["poi"].get("latitude") is not None
        ]
        if day_coords:
            anchor_coords = (
                sum(c[0] for c in day_coords) / len(day_coords),
                sum(c[1] for c in day_coords) / len(day_coords),
            )

    def _cand_dist_km(p: Dict[str, Any]) -> float:
        return haversine_distance(anchor_coords, _poi_coords(p, anchor_coords))

    # Prefer nearby, affordable, high-scoring candidates (never detour 25km just to save $0.50)
    if wants_cheaper or eff_max_cost is not None:
        rag_candidates.sort(
            key=lambda p: (
                0 if _cand_dist_km(p) <= 8.0 else 1,
                round(_cand_dist_km(p) * 0.45 + float(p.get("avg_cost_usd") or 0.0) * 1.0 - float(p.get("ai_score") or 7.0) * 0.35, 3),
                float(p.get("avg_cost_usd") or 0.0),
            )
        )
    else:
        rag_candidates.sort(
            key=lambda p: (
                0 if _cand_dist_km(p) <= 10.0 else 1,
                round(_cand_dist_km(p) * 0.35 - float(p.get("ai_score") or 7.0), 3),
            )
        )

    replacement_poi = dict(rag_candidates[0])
    rag_sources = [_format_rag_poi(p) for p in rag_candidates[:4]]

    # Build frozen / skipped / movable lists for target_day
    frozen_items = [it for it in target_items if _is_item_frozen(it, set(), set())]
    skipped_items = [it for it in target_items if not _is_item_frozen(it, set(), set()) and _is_item_skipped(it)]
    movable_pois: List[Dict[str, Any]] = []
    replaced = False
    for idx, it in enumerate(target_items):
        if _is_item_frozen(it, set(), set()) or _is_item_skipped(it):
            continue
        if remove_idx is not None and idx == remove_idx:
            movable_pois.append(replacement_poi)
            replaced = True
        else:
            movable_pois.append(_extract_poi_with_item_meta(it))
    if not replaced:
        movable_pois.append(replacement_poi)

    target_day["items"] = _schedule_day_preserving_frozen(
        day_number=target_day_num,
        frozen_items=frozen_items,
        movable_pois=movable_pois,
        start_pos=city_center,
        start_time_minutes=DAY_START_MINUTES,
        skipped_items=skipped_items,
    )

    coords = [_poi_coords(it.get("poi") or {}, city_center) for it in (target_day.get("items") or [])]
    target_day["route_geometry"] = (
        get_route_geometry(coords) if len(coords) >= 2 else [[lat, lon] for lat, lon in coords]
    )

    diff = _compute_diff_summary(
        old_days=old_days,
        new_days=working_days,
        forecast=weather_forecast,
        fallback_center=city_center,
        swapped_cross_day=[],
        frozen_count=len(frozen_items),
        trigger_type="manual",
        target_day_number=target_day_num,
        delay_minutes=0,
    )

    removed_name = str((removed_item.get("poi") or {}).get("name") or "") if removed_item else None
    added_name = str(replacement_poi.get("name") or "")
    added_cost_vnd = int(round(float(replacement_poi.get("avg_cost_usd") or 0.0) * 25000))
    added_cost_vnd_str = f"{added_cost_vnd:,}đ".replace(",", ".")
    xai = generate_quantitative_xai(
        delta_km=diff["delta_km"],
        delta_minutes=diff["delta_minutes"],
        delta_cost_usd=diff["delta_cost_usd"],
        delta_utility=diff["delta_utility"],
        stability_pct=diff["stability_pct"],
        rain_prob=0.0,
        risk_reduction_pct=diff.get("risk_reduction_pct", 0.0),
        context_type="swap",
        extra_context={
            "day_number": target_day_num,
            "removed_name": removed_name,
            "added_name": added_name,
            "action_summary": (
                f"Đề xuất thay '{removed_name}' bằng '{added_name}' "
                f"(giá ~{added_cost_vnd_str}, ★{replacement_poi.get('rating', 4.5)}) tại Ngày {target_day_num}."
            )
            if removed_name
            else f"Đề xuất thêm '{added_name}' vào Ngày {target_day_num}.",
        },
        use_llm=False,
    )
    diff["xai_explanation"] = xai["summary"]
    diff["key_tradeoffs"] = xai["key_tradeoffs"]

    proposal_id = str(uuid.uuid4())
    affected_pois = (
        [f"{removed_name} ➔ {added_name} (Ngày {target_day_num})"]
        if removed_name
        else [f"+ {added_name} (Ngày {target_day_num})"]
    )
    save_replan_proposal(
        proposal_id,
        {
            "proposal_id": proposal_id,
            "trip_id": trip_id,
            "source": "copilot",
            "trigger_type": "copilot_swap",
            "target_day_number": target_day_num,
            "old_itinerary": old_days,
            "new_itinerary": working_days,
            "diff_summary": diff,
            "explanation": xai["summary"],
            "affected_pois": affected_pois,
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    )

    proposed_diff = {
        "proposal_id": proposal_id,
        "action_type": "swap_poi",
        "target_day_number": target_day_num,
        "removed_poi": removed_name,
        "added_poi": _format_rag_poi(replacement_poi),
        "title": f"Đổi điểm dừng Ngày {target_day_num}: {added_name}",
        "diff_summary": diff,
        "affected_pois": affected_pois,
        "old_itinerary": old_days,
        "new_itinerary": working_days,
    }

    return {
        "status": "preview",
        "proposal_id": proposal_id,
        "proposed_diff": proposed_diff,
        "rag_sources": rag_sources,
        "explanation": xai["summary"],
    }


def explain_pareto_tradeoffs_tool(trip_id: str) -> Dict[str, Any]:
    """
    Tool 6: Quantitative XAI analysis comparing the active itinerary against all other
    solutions on the trip's Pareto Front (Δkm, Δcost, Δexperience, weather risk, Hypervolume).
    """
    _, trip, _, existing_days = _load_trip_context(trip_id)
    if not trip:
        return {"status": "error", "error": f"Không tìm thấy chuyến đi {trip_id}"}

    city = str(trip.get("city") or "TP. Đà Nẵng")
    resolved = resolve_province(city)
    center = (
        (float(resolved["province"]["center_lat"]), float(resolved["province"]["center_lon"]))
        if resolved
        else (16.0544, 108.2022)
    )
    weather_forecast = get_weather_forecast(city)
    pareto_solutions = list(trip.get("pareto_solutions") or [])
    selected_id = str(trip.get("selected_solution_id") or "knee_balanced")
    hv = float(trip.get("hypervolume") or (trip.get("objective_metrics") or {}).get("hypervolume") or 0.0)

    current_sol = next(
        (s for s in pareto_solutions if s.get("solution_id") == selected_id),
        None,
    )
    if current_sol is None:
        live_m = _compute_itinerary_metrics(existing_days, weather_forecast, center)
        current_sol = {
            "solution_id": selected_id,
            "label": "Lộ trình hiện tại",
            "metrics": {
                "total_pois": live_m["total_pois"],
                "total_distance_km": live_m["total_km"],
                "total_travel_minutes": live_m["total_travel_minutes"],
                "total_cost_usd": live_m["total_cost_usd"],
                "utility_score": live_m["total_utility"],
                "weather_risk": live_m["weather_risk"],
            },
        }

    curr_m = current_sol.get("metrics") or {}
    comparisons: List[Dict[str, Any]] = []
    for sol in pareto_solutions:
        if sol.get("solution_id") == current_sol.get("solution_id"):
            continue
        sm = sol.get("metrics") or {}
        comparisons.append(
            {
                "solution_id": sol.get("solution_id"),
                "label": sol.get("label") or sol.get("solution_id"),
                "delta_km": round(float(curr_m.get("total_distance_km", 0.0)) - float(sm.get("total_distance_km", 0.0)), 2),
                "delta_minutes": int(curr_m.get("total_travel_minutes", 0)) - int(sm.get("total_travel_minutes", 0)),
                "delta_cost_usd": round(float(curr_m.get("total_cost_usd", 0.0)) - float(sm.get("total_cost_usd", 0.0)), 2),
                "delta_utility": round(float(curr_m.get("utility_score", 0.0)) - float(sm.get("utility_score", 0.0)), 2),
                "delta_weather_risk": round(float(curr_m.get("weather_risk", 0.0)) - float(sm.get("weather_risk", 0.0)), 3),
                "metrics": sm,
            }
        )

    max_rain_prob = max(
        (float(sl.get("pop", 0.0)) for sl in (weather_forecast.get("slots") or [])[:16]),
        default=float(weather_forecast.get("rain_prob") or 0.0),
    )

    xai = generate_quantitative_xai(
        rain_prob=max_rain_prob,
        context_type="pareto",
        extra_context={
            "current_solution": current_sol,
            "alternatives": comparisons,
            "hypervolume": hv,
            "city": city,
        },
        use_llm=False,
    )

    return {
        "status": "ok",
        "trip_id": trip_id,
        "selected_solution_id": current_sol.get("solution_id"),
        "selected_label": current_sol.get("label"),
        "hypervolume": hv,
        "current_metrics": curr_m,
        "comparisons": comparisons,
        "max_rain_prob": round(max_rain_prob, 2),
        "explanation": xai["summary"],
        "key_tradeoffs": xai["key_tradeoffs"],
    }


# ---------------------------------------------------------------------------
# LangChain Tool Schemas + Agent Runner + Smart Deterministic Fallback
# ---------------------------------------------------------------------------


class SearchPoisRagInput(BaseModel):
    query: str = Field(..., description="Từ khóa mô tả địa điểm cần tìm (VD: 'quán ăn trưa chay rẻ', 'bảo tàng tránh mưa').")
    city: str = Field(default="", description="Tên tỉnh/thành phố (để trống sẽ tự lấy từ chuyến đi).")
    indoor_only: bool = Field(default=False, description="True nếu chỉ tìm điểm trong nhà / tránh mưa.")
    max_cost_usd: Optional[float] = Field(default=None, description="Giới hạn chi phí tối đa tính bằng USD (1 USD ≈ 25,000 VND).")


class WeatherForecastInput(BaseModel):
    day_number: int = Field(default=1, ge=1, le=7, description="Số thứ tự ngày trong chuyến đi (1..7).")


class ProposeReplanInput(BaseModel):
    trigger_type: str = Field(
        default="weather_rain",
        description="Loại sự cố: 'weather_rain', 'poi_closed', 'traffic_delay', hoặc 'manual'.",
    )
    day_number: int = Field(default=1, ge=1, le=7, description="Ngày bị ảnh hưởng.")
    closed_poi_name: Optional[str] = Field(default=None, description="Tên điểm bị đóng cửa (nếu trigger_type='poi_closed').")
    delay_minutes: int = Field(default=45, ge=5, le=240, description="Số phút bị kẹt xe / trễ giờ.")


class ReoptimizeParetoInput(BaseModel):
    preference_focus: str = Field(
        default="travel",
        description="Trọng tâm tối ưu mới: 'experience', 'travel', 'cost', 'comfort', hoặc 'balanced'.",
    )


class SwapPoiInput(BaseModel):
    day_number: int = Field(default=1, ge=1, le=7, description="Ngày cần đổi địa điểm.")
    remove_poi_name: Optional[str] = Field(default=None, description="Tên địa điểm muốn bỏ/thay (có thể để trống để tự chọn quán ăn/điểm phù hợp).")
    add_poi_query: str = Field(..., description="Mô tả địa điểm thay thế mong muốn (VD: 'quán ăn trưa đặc sản rẻ').")
    max_cost_usd: Optional[float] = Field(default=None, description="Ngân sách tối đa cho điểm thay thế (USD; 150k VND = 6 USD).")


class ExplainParetoInput(BaseModel):
    pass


def _parse_vnd_or_usd_limit(text: str) -> Optional[float]:
    norm = normalize_place_text(text)
    # Match e.g. "duoi 150k", "150.000", "150000d", "< 200k"
    k_match = re.search(r"(?:duoi|khong qua|toi da|<|<=|tam|khoang)?\s*(\d+(?:[.,]\d+)?)\s*k\b", norm)
    if k_match:
        try:
            k_val = float(k_match.group(1).replace(",", "."))
            return round((k_val * 1000.0) / 25000.0, 2)
        except ValueError:
            pass
    vnd_match = re.search(r"(\d{2,3})[.,]?000\s*(?:d|vnd|dong)?", norm)
    if vnd_match:
        try:
            vnd_val = float(vnd_match.group(1)) * 1000.0
            return round(vnd_val / 25000.0, 2)
        except ValueError:
            pass
    usd_match = re.search(r"(?:\$\s*(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)\s*(?:usd|\$))", norm)
    if usd_match:
        try:
            raw = usd_match.group(1) or usd_match.group(2)
            return round(float(raw.replace(",", ".")), 2)
        except ValueError:
            pass
    return None


def _extract_day_number(text: str, default_day: int) -> int:
    norm = normalize_place_text(text)
    m = re.search(r"(?:ngay|day)\s*(\d)", norm)
    if m:
        try:
            return max(1, min(7, int(m.group(1))))
        except ValueError:
            pass
    return max(1, int(default_day or 1))


def _extract_delay_minutes(text: str) -> int:
    norm = normalize_place_text(text)
    m = re.search(r"(\d+)\s*(?:phut|p\b|min)", norm)
    if m:
        try:
            return max(10, min(240, int(m.group(1))))
        except ValueError:
            pass
    h_match = re.search(r"(\d+)\s*(?:tieng|gio|h\b)", norm)
    if h_match:
        try:
            return max(15, min(240, int(h_match.group(1)) * 60))
        except ValueError:
            pass
    return 45


def _deterministic_route_and_execute(
    trip_id: str,
    trip: Dict[str, Any],
    message: str,
    day_number: int,
    current_time_minutes: Optional[int],
) -> Tuple[str, List[Dict[str, Any]], Optional[Dict[str, Any]], Optional[str], List[Dict[str, Any]]]:
    """
    Smart deterministic intent -> tool execution router so the Copilot NEVER fails
    when LLM is offline, times out, or returns invalid tool syntax.
    """
    norm = normalize_place_text(message)
    eff_day = _extract_day_number(message, day_number)
    max_cost = _parse_vnd_or_usd_limit(message)
    city = str(trip.get("city") or "TP. Đà Nẵng")

    tool_calls_log: List[Dict[str, Any]] = []
    proposed_diff: Optional[Dict[str, Any]] = None
    proposal_id: Optional[str] = None
    rag_sources: List[Dict[str, Any]] = []

    # 1. Explain Pareto tradeoffs
    if any(
        k in norm
        for k in ("giai thich", "vi sao", "tai sao", "pareto", "danh doi", "tradeoff", "so sanh phuong an", "explain")
    ):
        res = explain_pareto_tradeoffs_tool(trip_id)
        tool_calls_log.append(
            {
                "name": "explain_pareto_tradeoffs_tool",
                "args": {"trip_id": trip_id},
                "status": res.get("status", "ok"),
                "summary": f"Phân tích Biên Pareto (HV={res.get('hypervolume', 0):.3f})",
            }
        )
        lines = [res.get("explanation", "")]
        tradeoffs = res.get("key_tradeoffs") or []
        if tradeoffs:
            lines.append("\n**Chi tiết đánh đổi định lượng:**")
            lines.extend([f"- {t}" for t in tradeoffs])
        return "\n".join(lines), tool_calls_log, None, None, rag_sources

    # 2. Weather rain replanning
    if any(k in norm for k in ("troi mua", "mua roi", "doi diem ngoai troi", "tranh mua", "rain", "bao")) and any(
        k in norm for k in ("doi", "thay", "tai lap", "replan", "giup", "xu ly", "chuyen", "sap xep")
    ):
        w_res = get_trip_weather_forecast(trip_id, eff_day)
        tool_calls_log.append(
            {
                "name": "get_trip_weather_forecast",
                "args": {"trip_id": trip_id, "day_number": eff_day},
                "status": w_res.get("status", "ok"),
                "summary": f"Dự báo Ngày {eff_day}: xác suất mưa cao nhất {int(round(w_res.get('max_rain_prob', 0) * 100))}%",
            }
        )
        r_res = propose_replan_tool(
            trip_id=trip_id,
            trigger_type="weather_rain",
            day_number=eff_day,
            current_time_minutes=current_time_minutes,
        )
        tool_calls_log.append(
            {
                "name": "propose_replan_tool",
                "args": {"trip_id": trip_id, "trigger_type": "weather_rain", "day_number": eff_day},
                "status": r_res.get("status", "preview"),
                "summary": f"Tạo Preview Diff tái lập tránh mưa Ngày {eff_day}",
            }
        )
        proposed_diff = r_res.get("proposed_diff")
        proposal_id = r_res.get("proposal_id")
        reply = (
            f"{r_res.get('explanation', '')}\n\n"
            "Mình đã chuẩn bị bản xem trước thay đổi (Action Card) bên dưới — bạn hãy kiểm tra số liệu Δkm, Δchi phí, "
            "độ ổn định và bấm **Áp dụng thay đổi** nếu đồng ý nhé."
        )
        return reply, tool_calls_log, proposed_diff, proposal_id, rag_sources

    # 3. POI closed replanning
    if any(k in norm for k in ("dong cua", "closed", "ngung hoat dong", "sua chua")):
        # Try matching a POI name in the trip
        _, _, _, existing_days = _load_trip_context(trip_id)
        matched_name: Optional[str] = None
        for d in existing_days:
            for it in d.get("items") or []:
                pname = str((it.get("poi") or {}).get("name") or "")
                if pname and normalize_place_text(pname) in norm:
                    matched_name = pname
                    eff_day = int(d.get("day_number") or eff_day)
                    break
            if matched_name:
                break

        r_res = propose_replan_tool(
            trip_id=trip_id,
            trigger_type="poi_closed",
            day_number=eff_day,
            closed_poi_name=matched_name,
            current_time_minutes=current_time_minutes,
        )
        tool_calls_log.append(
            {
                "name": "propose_replan_tool",
                "args": {
                    "trip_id": trip_id,
                    "trigger_type": "poi_closed",
                    "day_number": eff_day,
                    "closed_poi_name": matched_name,
                },
                "status": r_res.get("status", "preview"),
                "summary": f"Thay thế điểm đóng cửa Ngày {eff_day}",
            }
        )
        proposed_diff = r_res.get("proposed_diff")
        proposal_id = r_res.get("proposal_id")
        reply = (
            f"{r_res.get('explanation', '')}\n\n"
            "Bạn xem chi tiết điểm thay thế trong Action Card bên dưới rồi bấm **Áp dụng thay đổi** hoặc **Giữ nguyên**."
        )
        return reply, tool_calls_log, proposed_diff, proposal_id, rag_sources

    # 4. Traffic delay replanning
    if any(k in norm for k in ("ket xe", "tac duong", "tre gio", "delay", "muon")):
        delay_m = _extract_delay_minutes(message)
        r_res = propose_replan_tool(
            trip_id=trip_id,
            trigger_type="traffic_delay",
            day_number=eff_day,
            delay_minutes=delay_m,
            current_time_minutes=current_time_minutes,
        )
        tool_calls_log.append(
            {
                "name": "propose_replan_tool",
                "args": {
                    "trip_id": trip_id,
                    "trigger_type": "traffic_delay",
                    "day_number": eff_day,
                    "delay_minutes": delay_m,
                },
                "status": r_res.get("status", "preview"),
                "summary": f"Tịnh tiến lịch Ngày {eff_day} (+{delay_m} phút)",
            }
        )
        proposed_diff = r_res.get("proposed_diff")
        proposal_id = r_res.get("proposal_id")
        return r_res.get("explanation", ""), tool_calls_log, proposed_diff, proposal_id, rag_sources

    # 5. Swap or modify a specific POI (e.g. cheaper lunch / swap restaurant / cafe)
    if any(k in norm for k in ("doi quan", "thay quan", "doi nha hang", "doi diem", "thay diem", "swap", "doi cho an", "quan an trua", "quan chay")):
        rag_res = search_pois_rag(
            query=message,
            city=city,
            indoor_only=("trong nha" in norm or "mua" in norm),
            max_cost_usd=max_cost,
            trip_id=trip_id,
            limit=5,
        )
        rag_sources = list(rag_res.get("pois") or [])
        tool_calls_log.append(
            {
                "name": "search_pois_rag",
                "args": {"query": message, "city": city, "max_cost_usd": max_cost},
                "status": rag_res.get("status", "ok"),
                "summary": f"Truy hồi RAG {rag_res.get('count', 0)} địa điểm thật tại {city}",
            }
        )
        s_res = swap_or_modify_poi_tool(
            trip_id=trip_id,
            day_number=eff_day,
            add_poi_query=message,
            max_cost_usd=max_cost,
        )
        tool_calls_log.append(
            {
                "name": "swap_or_modify_poi_tool",
                "args": {"trip_id": trip_id, "day_number": eff_day, "add_poi_query": message, "max_cost_usd": max_cost},
                "status": s_res.get("status", "preview"),
                "summary": f"Đề xuất đổi điểm Ngày {eff_day}",
            }
        )
        if s_res.get("rag_sources"):
            rag_sources = s_res["rag_sources"]
        if s_res.get("status") == "preview":
            proposed_diff = s_res.get("proposed_diff")
            proposal_id = s_res.get("proposal_id")
            reply = (
                f"{s_res.get('explanation', '')}\n\n"
                "Mình đã tính lại khung giờ và tuyến đường OSRM ở chế độ xem trước. Bấm **Áp dụng thay đổi** trên Action Card để cập nhật ngay!"
            )
            return reply, tool_calls_log, proposed_diff, proposal_id, rag_sources
        return s_res.get("error", "Không tìm được điểm thay thế phù hợp."), tool_calls_log, None, None, rag_sources

    # 6. Re-optimize Pareto (tired / less travel / cheaper whole trip / more experience / comfort)
    if any(
        k in norm
        for k in (
            "met",
            "it di chuyen",
            "rut gon",
            "toi uu lai",
            "tiet kiem hon",
            "re hon",
            "nhieu trai nghiem",
            "nhe nhang",
            "thoai mai hon",
            "pareto",
            "reoptimize",
        )
    ):
        focus = _normalize_focus(message)
        opt_res = reoptimize_pareto_tool(trip_id=trip_id, preference_focus=focus)
        tool_calls_log.append(
            {
                "name": "reoptimize_pareto_tool",
                "args": {"trip_id": trip_id, "preference_focus": focus},
                "status": opt_res.get("status", "preview"),
                "summary": f"Tái tối ưu MO-TOPTW theo trọng tâm '{focus}'",
            }
        )
        proposed_diff = opt_res.get("proposed_diff")
        proposal_id = opt_res.get("proposal_id")
        reply = (
            f"{opt_res.get('explanation', '')}\n\n"
            "Mình đã chuẩn bị bản so sánh Trước/Sau trên Action Card bên dưới — bấm **Áp dụng thay đổi** để chuyển sang phương án mới."
        )
        return reply, tool_calls_log, proposed_diff, proposal_id, rag_sources

    # 7. Weather forecast query (read-only)
    if any(k in norm for k in ("thoi tiet", "du bao", "co mua khong", "nhiet do", "weather", "forecast")):
        w_res = get_trip_weather_forecast(trip_id, eff_day)
        tool_calls_log.append(
            {
                "name": "get_trip_weather_forecast",
                "args": {"trip_id": trip_id, "day_number": eff_day},
                "status": w_res.get("status", "ok"),
                "summary": f"Đọc dự báo 3h cho {w_res.get('city')} (Ngày {eff_day})",
            }
        )
        summary = w_res.get("daily_summary") or {}
        slots = w_res.get("slots_3h") or []
        slot_lines = [
            f"- **{sl['time']}**: {sl['temp_c']}°C, {sl['description']} (xác suất mưa {sl['pop_pct']}%)"
            for sl in slots[:5]
        ]
        exposed = w_res.get("exposed_outdoor_stops") or []
        reply_parts = [
            f"Dự báo thời tiết **Ngày {eff_day}** tại **{w_res.get('city', city)}**: "
            f"nhiệt độ trung bình ~{summary.get('avg_temp_c', 27)}°C, "
            f"xác suất mưa cao nhất **{int(round(w_res.get('max_rain_prob', 0) * 100))}%**."
        ]
        if slot_lines:
            reply_parts.append("\n**Chi tiết theo khung 3 giờ:**\n" + "\n".join(slot_lines))
        if exposed:
            names = ", ".join(str(e["name"]) for e in exposed[:4])
            reply_parts.append(f"\nCác điểm ngoài trời trong Ngày {eff_day}: {names}. Nếu cần mình đổi sang điểm trong nhà tránh mưa, hãy nhắn mình nhé!")
        return "\n".join(reply_parts), tool_calls_log, None, None, rag_sources

    # 8. Default: RAG semantic POI search grounded in database
    rag_res = search_pois_rag(
        query=message,
        city=city,
        indoor_only=("trong nha" in norm or "mua" in norm),
        max_cost_usd=max_cost,
        trip_id=trip_id,
        limit=5,
    )
    rag_sources = list(rag_res.get("pois") or [])
    tool_calls_log.append(
        {
            "name": "search_pois_rag",
            "args": {"query": message, "city": city, "indoor_only": ("trong nha" in norm or "mua" in norm), "max_cost_usd": max_cost},
            "status": rag_res.get("status", "ok"),
            "summary": f"Truy hồi RAG {rag_res.get('count', 0)} địa điểm thật tại {city}",
        }
    )
    if rag_sources:
        poi_lines = []
        for p in rag_sources[:4]:
            cost_str = f"~{p['avg_cost_vnd']:,}đ".replace(",", ".") if p["avg_cost_vnd"] > 0 else "Miễn phí"
            io_label = "Trong nhà" if p["indoor_outdoor"] == "indoor" else ("Ngoài trời" if p["indoor_outdoor"] == "outdoor" else "Linh hoạt")
            poi_lines.append(
                f"- **{p['name']}** (★{p['rating']}, {cost_str}, {io_label}): {p['description_vi']}"
            )
        reply = (
            f"Dựa trên cơ sở dữ liệu địa điểm thật tại **{rag_res.get('city', city)}** (RAG — nguồn `{rag_res.get('retrieval_source')}`), "
            f"mình gợi ý các điểm phù hợp nhất:\n" + "\n".join(poi_lines)
            + "\n\nBạn có thể nhắn *\"Đổi điểm [tên] sang [điểm mới]\"* để mình tạo bản xem trước cập nhật lộ trình nhé!"
        )
    else:
        reply = (
            f"Mình chưa tìm thấy địa điểm khớp chính xác với yêu cầu tại **{city}**. "
            "Bạn thử mô tả rõ hơn (VD: *\"Trời mưa rồi, đổi điểm ngoài trời\"*, *\"Hôm nay hơi mệt, tối ưu ít di chuyển hơn\"*, "
            "hoặc *\"Đổi quán ăn trưa rẻ hơn dưới 150k\"*) nhé!"
        )
    return reply, tool_calls_log, None, None, rag_sources


def run_copilot_chat(
    trip_id: str,
    message: str,
    day_number: int = 1,
    current_time_minutes: Optional[int] = None,
    use_llm: bool = True,
) -> Dict[str, Any]:
    """
    Main entry point for AI Travel Copilot chat.
    1. Loads trip + conversation history.
    2. Persists user message.
    3. Attempts LangChain Tool Calling (Groq -> OpenRouter fallback) with the 6 bound tools;
       falls back seamlessly to Smart Deterministic Tool Routing on timeout/offline/no-tool-match.
    4. Persists assistant response (including `tool_calls`, `proposed_diff`, `status`).
    """
    _, trip, _, existing_days = _load_trip_context(trip_id)
    if not trip:
        raise ValueError(f"Chuyến đi '{trip_id}' không tồn tại.")

    clean_msg = (message or "").strip()
    if not clean_msg:
        raise ValueError("Nội dung tin nhắn không được để trống.")

    eff_day = max(1, min(int(day_number or 1), max(1, len(existing_days))))
    city = str(trip.get("city") or "TP. Đà Nẵng")

    # Load recent conversation history before appending current turn
    recent_history = get_copilot_history(trip_id, limit=8)

    # Persist user message
    _persist_copilot_message(
        trip_id=trip_id,
        role="user",
        content=clean_msg,
        status="info",
    )

    assistant_text = ""
    tool_calls_log: List[Dict[str, Any]] = []
    proposed_diff: Optional[Dict[str, Any]] = None
    proposal_id: Optional[str] = None
    rag_sources: List[Dict[str, Any]] = []

    llm_succeeded = False
    if use_llm:
        try:
            llm = get_llm()

            # Capture side-effects from bound tool executions during this turn
            turn_state: Dict[str, Any] = {
                "tool_calls": [],
                "proposed_diff": None,
                "proposal_id": None,
                "rag_sources": [],
            }

            def _t_search_pois_rag(query: str, city: str = "", indoor_only: bool = False, max_cost_usd: Optional[float] = None) -> str:
                res = search_pois_rag(query=query, city=city or str(trip.get("city") or ""), indoor_only=indoor_only, max_cost_usd=max_cost_usd, trip_id=trip_id)
                turn_state["tool_calls"].append({"name": "search_pois_rag", "args": {"query": query, "city": res.get("city"), "indoor_only": indoor_only, "max_cost_usd": max_cost_usd}, "status": res.get("status", "ok"), "summary": f"Truy hồi RAG {res.get('count', 0)} điểm thật"})
                if res.get("pois"):
                    turn_state["rag_sources"].extend(res["pois"][:4])
                return json.dumps(res, ensure_ascii=False)

            def _t_get_weather(day_number: int = eff_day) -> str:
                res = get_trip_weather_forecast(trip_id=trip_id, day_number=day_number)
                turn_state["tool_calls"].append({"name": "get_trip_weather_forecast", "args": {"trip_id": trip_id, "day_number": day_number}, "status": res.get("status", "ok"), "summary": f"Dự báo 3h Ngày {day_number}"})
                return json.dumps(res, ensure_ascii=False)

            def _t_propose_replan(trigger_type: str = "weather_rain", day_number: int = eff_day, closed_poi_name: Optional[str] = None, delay_minutes: int = 45) -> str:
                res = propose_replan_tool(trip_id=trip_id, trigger_type=trigger_type, day_number=day_number, closed_poi_name=closed_poi_name, delay_minutes=delay_minutes, current_time_minutes=current_time_minutes)
                turn_state["tool_calls"].append({"name": "propose_replan_tool", "args": {"trigger_type": trigger_type, "day_number": day_number, "closed_poi_name": closed_poi_name, "delay_minutes": delay_minutes}, "status": res.get("status", "preview"), "summary": f"Preview tái lập ({trigger_type}) Ngày {day_number}"})
                if res.get("proposal_id"):
                    turn_state["proposal_id"] = res["proposal_id"]
                    turn_state["proposed_diff"] = res.get("proposed_diff")
                compact = {k: v for k, v in res.items() if k != "proposed_diff"}
                compact["diff_summary"] = (res.get("proposed_diff") or {}).get("diff_summary")
                return json.dumps(compact, ensure_ascii=False)

            def _t_reoptimize_pareto(preference_focus: str = "travel") -> str:
                res = reoptimize_pareto_tool(trip_id=trip_id, preference_focus=preference_focus)
                turn_state["tool_calls"].append({"name": "reoptimize_pareto_tool", "args": {"preference_focus": preference_focus}, "status": res.get("status", "preview"), "summary": f"Tái tối ưu Pareto ({preference_focus})"})
                if res.get("proposal_id"):
                    turn_state["proposal_id"] = res["proposal_id"]
                    turn_state["proposed_diff"] = res.get("proposed_diff")
                compact = {k: v for k, v in res.items() if k != "proposed_diff"}
                compact["diff_summary"] = (res.get("proposed_diff") or {}).get("diff_summary")
                return json.dumps(compact, ensure_ascii=False)

            def _t_swap_poi(day_number: int = eff_day, remove_poi_name: Optional[str] = None, add_poi_query: str = "", max_cost_usd: Optional[float] = None) -> str:
                res = swap_or_modify_poi_tool(trip_id=trip_id, day_number=day_number, remove_poi_name=remove_poi_name, add_poi_query=add_poi_query, max_cost_usd=max_cost_usd)
                turn_state["tool_calls"].append({"name": "swap_or_modify_poi_tool", "args": {"day_number": day_number, "remove_poi_name": remove_poi_name, "add_poi_query": add_poi_query, "max_cost_usd": max_cost_usd}, "status": res.get("status", "preview"), "summary": f"Đổi địa điểm Ngày {day_number}"})
                if res.get("rag_sources"):
                    turn_state["rag_sources"].extend(res["rag_sources"][:4])
                if res.get("proposal_id"):
                    turn_state["proposal_id"] = res["proposal_id"]
                    turn_state["proposed_diff"] = res.get("proposed_diff")
                compact = {k: v for k, v in res.items() if k != "proposed_diff"}
                compact["diff_summary"] = (res.get("proposed_diff") or {}).get("diff_summary")
                return json.dumps(compact, ensure_ascii=False)

            def _t_explain_pareto() -> str:
                res = explain_pareto_tradeoffs_tool(trip_id=trip_id)
                turn_state["tool_calls"].append({"name": "explain_pareto_tradeoffs_tool", "args": {"trip_id": trip_id}, "status": res.get("status", "ok"), "summary": "Phân tích XAI Biên Pareto"})
                return json.dumps(res, ensure_ascii=False)

            lc_tools = [
                StructuredTool.from_function(
                    func=_t_search_pois_rag,
                    name="search_pois_rag",
                    description="Truy hồi ngữ nghĩa địa điểm thật (RAG) theo mô tả, lọc trong nhà và giới hạn chi phí USD.",
                    args_schema=SearchPoisRagInput,
                ),
                StructuredTool.from_function(
                    func=_t_get_weather,
                    name="get_trip_weather_forecast",
                    description="Đọc dự báo thời tiết 3 giờ OWM cho một ngày trong chuyến đi và kiểm tra điểm ngoài trời bị ảnh hưởng.",
                    args_schema=WeatherForecastInput,
                ),
                StructuredTool.from_function(
                    func=_t_propose_replan,
                    name="propose_replan_tool",
                    description="Chạy tái lập thích ứng ở chế độ xem trước (preview) khi trời mưa, điểm đóng cửa hoặc kẹt xe.",
                    args_schema=ProposeReplanInput,
                ),
                StructuredTool.from_function(
                    func=_t_reoptimize_pareto,
                    name="reoptimize_pareto_tool",
                    description="Tái tối ưu đa mục tiêu MO-TOPTW theo ưu tiên mới ('experience', 'travel', 'cost', 'comfort', 'balanced') ở chế độ preview.",
                    args_schema=ReoptimizeParetoInput,
                ),
                StructuredTool.from_function(
                    func=_t_swap_poi,
                    name="swap_or_modify_poi_tool",
                    description="Đổi một địa điểm cụ thể (VD quán ăn trưa rẻ hơn dưới 150k = 6 USD) bằng điểm thật từ RAG ở chế độ preview.",
                    args_schema=SwapPoiInput,
                ),
                StructuredTool.from_function(
                    func=_t_explain_pareto,
                    name="explain_pareto_tradeoffs_tool",
                    description="Giải thích XAI định lượng vì sao chọn lộ trình hiện tại và so sánh với các phương án khác trên Biên Pareto.",
                    args_schema=ExplainParetoInput,
                ),
            ]
            tool_map = {t.name: t for t in lc_tools}

            # Build compact trip context for the LLM
            itinerary_brief = []
            for d in existing_days:
                names = [
                    f"{it.get('planned_start')}-{it.get('planned_end')} {(it.get('poi') or {}).get('name')}"
                    for it in (d.get("items") or [])
                ]
                itinerary_brief.append(f"Ngày {d.get('day_number')}: " + "; ".join(names))

            sys_prompt = (
                "Bạn là ARIA AI Travel Copilot — trợ lý du lịch thông minh đa mục tiêu (MO-TOPTW + RAG + XAI). "
                "LUÔN gọi các tool được cung cấp để lấy dữ liệu thật và tạo đề xuất preview — TUYỆT ĐỐI không bịa địa điểm, giá tiền, hay số liệu. "
                "Khi người dùng yêu cầu đổi quán/đổi điểm/tránh mưa/tái lập/tái tối ưu lịch trình, BẮT BUỘC gọi tool tạo bản xem trước "
                "(`propose_replan_tool`, `swap_or_modify_poi_tool`, hoặc `reoptimize_pareto_tool`) để tạo Action Card Preview Diff — không chỉ trả lời văn bản. "
                "Quy đổi: 1 USD ≈ 25,000 VND (VD: 150k VND = 6 USD). "
                "Trả lời bằng tiếng Việt tự nhiên, súc tích dạng đoạn văn và gạch đầu dòng (KHÔNG vẽ bảng Markdown dài), "
                "nêu rõ số liệu thật (Δkm, Δphút, Δchi phí, độ ổn định %) từ kết quả tool.\n"
                f"Ngữ cảnh chuyến đi hiện tại: Thành phố={city}, Số ngày={len(existing_days)}, "
                f"Ngày đang xem=Ngày {eff_day}, Ngân sách=${trip.get('budget_usd', 120)}.\n"
                + "\n".join(itinerary_brief)
            )

            lc_messages: List[Any] = [SystemMessage(content=sys_prompt)]
            for hist in recent_history[-6:]:
                if hist.get("role") == "user":
                    lc_messages.append(HumanMessage(content=str(hist.get("content") or "")))
                elif hist.get("role") == "assistant":
                    lc_messages.append(AIMessage(content=str(hist.get("content") or "")))
            lc_messages.append(HumanMessage(content=clean_msg))

            llm_with_tools = llm.bind_tools(lc_tools)
            ai_resp = llm_with_tools.invoke(lc_messages)

            # Execute up to 2 rounds of tool calls
            rounds = 0
            while getattr(ai_resp, "tool_calls", None) and rounds < 2:
                rounds += 1
                lc_messages.append(ai_resp)
                for tc in ai_resp.tool_calls:
                    t_name = tc.get("name")
                    t_args = tc.get("args") or {}
                    t_id = tc.get("id") or str(uuid.uuid4())
                    tool_obj = tool_map.get(t_name)
                    if tool_obj is None:
                        tool_out = json.dumps({"error": f"Unknown tool {t_name}"}, ensure_ascii=False)
                    else:
                        try:
                            tool_out = tool_obj.invoke(t_args)
                        except Exception as t_exc:
                            tool_out = json.dumps({"error": str(t_exc)}, ensure_ascii=False)
                    lc_messages.append(ToolMessage(content=str(tool_out), tool_call_id=t_id))
                ai_resp = llm_with_tools.invoke(lc_messages)

            # Accept LLM answer only when it actually invoked a real tool (anti-hallucination grounding)
            if turn_state["tool_calls"] and getattr(ai_resp, "content", None):
                assistant_text = str(ai_resp.content).strip()
                tool_calls_log = turn_state["tool_calls"]
                proposed_diff = turn_state["proposed_diff"]
                proposal_id = turn_state["proposal_id"]
                # Deduplicate RAG sources by POI id
                seen_rag: Set[int] = set()
                for src in turn_state["rag_sources"]:
                    sid = int(src.get("id", 0))
                    if sid not in seen_rag:
                        seen_rag.add(sid)
                        rag_sources.append(src)
                llm_succeeded = True
        except Exception as exc:
            print(f"[Copilot] LLM Tool Calling fallback to deterministic router: {exc}")
            llm_succeeded = False

    if not llm_succeeded:
        (
            assistant_text,
            tool_calls_log,
            proposed_diff,
            proposal_id,
            rag_sources,
        ) = _deterministic_route_and_execute(
            trip_id=trip_id,
            trip=trip,
            message=clean_msg,
            day_number=eff_day,
            current_time_minutes=current_time_minutes,
        )

    msg_status = "pending" if proposal_id else "info"
    saved_msg = _persist_copilot_message(
        trip_id=trip_id,
        role="assistant",
        content=assistant_text,
        tool_calls=tool_calls_log,
        proposed_diff=proposed_diff,
        proposal_id=proposal_id,
        rag_sources=rag_sources,
        status=msg_status,
    )

    return {
        "trip_id": trip_id,
        "message_id": saved_msg.get("id"),
        "assistant_message": assistant_text,
        "tool_calls": tool_calls_log,
        "proposed_diff": proposed_diff,
        "proposal_id": proposal_id,
        "rag_sources": rag_sources,
        "status": msg_status,
        "created_at": saved_msg.get("created_at"),
    }


def apply_copilot_proposal(proposal_id: str) -> Dict[str, Any]:
    """
    Human-in-the-loop Apply: commits a Copilot preview proposal to DB & fallback store,
    records `replanning_events` (so Undo works identically with P3), updates Pareto metadata
    if applicable, and marks the Copilot message as `applied`.
    """
    from app.routers.trips import _persist_itinerary_days, _record_replan_event, _update_trip_compat

    proposal = get_replan_proposal(proposal_id)
    if not proposal:
        raise KeyError("Đề xuất không tồn tại hoặc đã được xử lý/hết hạn.")

    trip_id = str(proposal["trip_id"])
    client, trip, fallback_trip, existing_days = _load_trip_context(trip_id)
    if not trip:
        raise KeyError(f"Chuyến đi '{trip_id}' không tồn tại.")

    new_days = proposal["new_itinerary"]
    old_days = proposal["old_itinerary"]

    db_updated, updated_at = _persist_itinerary_days(client, trip_id, existing_days, new_days, fallback_trip)

    # Also persist updated Pareto solution/weights metadata when generated by `reoptimize_pareto_tool`
    pareto_update = proposal.get("pareto_update")
    if isinstance(pareto_update, dict):
        if client is not None:
            try:
                _update_trip_compat(
                    client,
                    trip_id,
                    {
                        "selected_solution_id": pareto_update.get("selected_solution_id"),
                        "objective_weights": pareto_update.get("objective_weights"),
                        "pareto_solutions": pareto_update.get("pareto_solutions"),
                        "objective_metrics": pareto_update.get("objective_metrics"),
                        "updated_at": updated_at,
                    },
                )
            except Exception as exc:
                print(f"[Copilot] Supabase Pareto metadata update fallback for {trip_id}: {exc}")

        cache_trip = dict(fallback_trip) if fallback_trip is not None else dict(trip)
        cache_trip["id"] = trip_id
        cache_trip["selected_solution_id"] = pareto_update.get("selected_solution_id")
        cache_trip["objective_weights"] = pareto_update.get("objective_weights")
        cache_trip["pareto_solutions"] = pareto_update.get("pareto_solutions")
        cache_trip["objective_metrics"] = pareto_update.get("objective_metrics")
        cache_trip["hypervolume"] = pareto_update.get("hypervolume")
        cache_trip["days"] = new_days
        cache_trip["updated_at"] = updated_at
        save_fallback_trip(trip_id, cache_trip)

    ev = _record_replan_event(
        client=client,
        trip_id=trip_id,
        trigger_type=str(proposal.get("trigger_type") or "copilot"),
        old_itinerary=old_days,
        new_itinerary=new_days,
        diff_summary=proposal.get("diff_summary") or {},
        explanation=proposal.get("explanation") or "",
        affected_pois=proposal.get("affected_pois") or [],
    )

    delete_replan_proposal(proposal_id)
    _update_copilot_message_status(trip_id, proposal_id, "applied")

    try:
        from app.routers.monitor import clear_trip_alerts

        clear_trip_alerts(trip_id)
    except Exception:
        pass

    response: Dict[str, Any] = {
        "status": "applied",
        "proposal_id": proposal_id,
        "event_id": ev["id"],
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
    if isinstance(pareto_update, dict):
        response.update(
            {
                "selected_solution_id": pareto_update.get("selected_solution_id"),
                "objective_weights": pareto_update.get("objective_weights"),
                "pareto_solutions": pareto_update.get("pareto_solutions"),
                "objective_metrics": pareto_update.get("objective_metrics"),
                "hypervolume": pareto_update.get("hypervolume"),
            }
        )
    return response


def reject_copilot_proposal(proposal_id: str) -> Dict[str, Any]:
    """
    Human-in-the-loop Reject: discards a pending Copilot preview proposal without mutating
    the trip and marks the Copilot message as `rejected`.
    """
    proposal = get_replan_proposal(proposal_id)
    if not proposal:
        raise KeyError("Đề xuất không tồn tại hoặc đã được xử lý.")

    trip_id = str(proposal["trip_id"])
    delete_replan_proposal(proposal_id)
    _update_copilot_message_status(trip_id, proposal_id, "rejected")

    return {
        "status": "rejected",
        "proposal_id": proposal_id,
        "trip_id": trip_id,
        "message": "Đã giữ nguyên lịch trình hiện tại và hủy đề xuất.",
    }
