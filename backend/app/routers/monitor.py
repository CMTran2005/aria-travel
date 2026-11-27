"""
Real-time Proactive Monitoring (SSE) & Live Event Simulator Router (P3).

Endpoints (mounted under `/api` via `app.main`):
- `GET  /api/trips/{trip_id}/stream`         — Server-Sent Events proactive context monitor
- `POST /api/trips/{trip_id}/simulate-event` — Dispatch simulated real-time disruption (rain/closure/delay)
- `GET  /api/trips/{trip_id}/alerts`         — Fetch recent proactive alerts for a trip
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
from typing import Any, AsyncGenerator, Dict, List, Optional, Set
import uuid

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.routers.trips import _load_trip_and_days
from app.services.optimizer import get_poi_open_close_minutes, parse_time_to_minutes
from app.services.replanner import is_outdoor_poi
from app.services.weather import get_slot_weather_risk, get_weather_forecast

router = APIRouter(prefix="/trips", tags=["Live Monitor"])

# Process-local SSE pub/sub hub & recent alert buffer
_TRIP_SUBSCRIBERS: Dict[str, Set[asyncio.Queue]] = {}
_RECENT_ALERTS: Dict[str, List[Dict[str, Any]]] = {}


class SimulateEventRequest(BaseModel):
    trigger_type: str = Field(..., description="weather_rain | poi_closed | traffic_delay")
    day_number: int = Field(1, ge=1, le=7)
    closed_poi_id: Optional[int] = None
    closed_poi_name: Optional[str] = None
    delay_minutes: int = Field(45, ge=5, le=240)
    current_time_minutes: Optional[int] = Field(None, ge=0, le=1439)
    current_gps: Optional[List[float]] = None
    rain_slot: Optional[str] = "afternoon"  # morning | noon | afternoon | evening | all_day
    rain_prob: Optional[float] = Field(0.90, ge=0.0, le=1.0)
    message: Optional[str] = None


def _format_sse(event: str, data: Dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


def _store_recent_alert(trip_id: str, alert: Dict[str, Any]) -> None:
    bucket = _RECENT_ALERTS.setdefault(trip_id, [])
    bucket.append(alert)
    if len(bucket) > 20:
        _RECENT_ALERTS[trip_id] = bucket[-20:]


def clear_trip_alerts(trip_id: str) -> None:
    """Clear buffered simulated alerts for a trip (e.g. after a replan proposal is applied)."""
    _RECENT_ALERTS.pop(trip_id, None)


def clear_monitor_state(trip_id: Optional[str] = None) -> None:
    if trip_id:
        _RECENT_ALERTS.pop(trip_id, None)
        _TRIP_SUBSCRIBERS.pop(trip_id, None)
    else:
        _RECENT_ALERTS.clear()
        _TRIP_SUBSCRIBERS.clear()


def _evaluate_trip_context_alerts(
    trip_id: str,
    day_number: int = 1,
    current_time_minutes: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Proactively inspect 3-hour weather forecast, upcoming closing times, and live
    schedule drift for `trip_id` on `day_number`.
    """
    _, trip, _, existing_days = _load_trip_and_days(trip_id)
    if not trip or not existing_days:
        return []

    target_day = next(
        (d for d in existing_days if int(d.get("day_number") or 0) == int(day_number)),
        existing_days[0],
    )
    items = target_day.get("items") or []
    if not items:
        return []

    alerts: List[Dict[str, Any]] = []
    city = trip.get("city") or "TP. Đà Nẵng"

    # 1. Check 3-hour Weather Forecast against outdoor POIs
    try:
        forecast = get_weather_forecast(city)
        d_off = max(0, int(target_day.get("day_number") or 1) - 1)
        exposed_outdoor: List[Dict[str, Any]] = []
        max_pop = 0.0
        for it in items:
            if str(it.get("status") or "planned").lower() == "visited" or bool(it.get("is_locked")):
                continue
            poi = it.get("poi") or {}
            if not is_outdoor_poi(poi):
                continue
            st_m = parse_time_to_minutes(it.get("planned_start") or "09:00")
            en_m = parse_time_to_minutes(it.get("planned_end") or "10:30")
            risk = get_slot_weather_risk(forecast, d_off, st_m, en_m)
            if risk.get("is_high_risk"):
                exposed_outdoor.append(
                    {
                        "poi_id": it.get("poi_id"),
                        "name": poi.get("name"),
                        "slot": risk["slot_label"],
                        "pop": risk["pop"],
                        "risk_score": risk["risk_score"],
                    }
                )
                max_pop = max(max_pop, float(risk["pop"]))

        if exposed_outdoor:
            names = ", ".join(str(x["name"]) for x in exposed_outdoor[:2])
            alerts.append(
                {
                    "alert_id": str(uuid.uuid4()),
                    "trip_id": trip_id,
                    "source": "proactive_weather_monitor",
                    "trigger_type": "weather_rain",
                    "severity": "high" if max_pop >= 0.70 else "medium",
                    "day_number": int(target_day.get("day_number") or 1),
                    "title": f"Cảnh báo mưa ({int(round(max_pop * 100))}%) tại {city}",
                    "message": (
                        f"Dự báo 3h có mưa ảnh hưởng đến {len(exposed_outdoor)} điểm ngoài trời "
                        f"({names}) ở Ngày {target_day.get('day_number', 1)}. Nên hoán đổi chéo ngày hoặc chuyển điểm trong nhà."
                    ),
                    "affected_items": exposed_outdoor,
                    "recommended_replan_payload": {
                        "trigger_type": "weather_rain",
                        "day_number": int(target_day.get("day_number") or 1),
                        "mode": "preview",
                        "current_time_minutes": current_time_minutes,
                    },
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            )
    except Exception:
        pass

    # 2. Check live schedule delay / closing-time collision if current_time_minutes is supplied
    if current_time_minutes is not None:
        overdue_items: List[Dict[str, Any]] = []
        closing_soon_items: List[Dict[str, Any]] = []
        for it in items:
            if str(it.get("status") or "planned").lower() != "planned":
                continue
            poi = it.get("poi") or {}
            st_m = parse_time_to_minutes(it.get("planned_start") or "09:00")
            _, close_m = get_poi_open_close_minutes(poi)
            if current_time_minutes > st_m + 25:
                overdue_items.append(
                    {
                        "poi_id": it.get("poi_id"),
                        "name": poi.get("name"),
                        "planned_start": it.get("planned_start"),
                        "delay_minutes": current_time_minutes - st_m,
                    }
                )
            elif 0 < (close_m - current_time_minutes) <= 45:
                closing_soon_items.append(
                    {
                        "poi_id": it.get("poi_id"),
                        "name": poi.get("name"),
                        "closes_at_minutes": close_m,
                    }
                )

        if overdue_items:
            max_delay = max(20, min(180, int(overdue_items[0]["delay_minutes"])))
            alerts.append(
                {
                    "alert_id": str(uuid.uuid4()),
                    "trip_id": trip_id,
                    "source": "proactive_schedule_monitor",
                    "trigger_type": "traffic_delay",
                    "severity": "medium",
                    "day_number": int(target_day.get("day_number") or 1),
                    "title": f"Phát hiện trễ tiến độ ~{max_delay} phút",
                    "message": (
                        f"Điểm '{overdue_items[0]['name']}' đã quá giờ dự kiến ({overdue_items[0]['planned_start']}). "
                        f"Đề xuất tịnh tiến lại các điểm còn lại của Ngày {target_day.get('day_number', 1)}."
                    ),
                    "affected_items": overdue_items,
                    "recommended_replan_payload": {
                        "trigger_type": "traffic_delay",
                        "day_number": int(target_day.get("day_number") or 1),
                        "delay_minutes": max_delay,
                        "current_time_minutes": current_time_minutes,
                        "mode": "preview",
                    },
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            )
        elif closing_soon_items:
            alerts.append(
                {
                    "alert_id": str(uuid.uuid4()),
                    "trip_id": trip_id,
                    "source": "proactive_closing_monitor",
                    "trigger_type": "poi_closed",
                    "severity": "medium",
                    "day_number": int(target_day.get("day_number") or 1),
                    "title": f"Điểm '{closing_soon_items[0]['name']}' sắp đóng cửa",
                    "message": "Thời gian còn lại trước giờ đóng cửa dưới 45 phút. Bạn có thể xem đề xuất điểm thay thế gần nhất.",
                    "affected_items": closing_soon_items,
                    "recommended_replan_payload": {
                        "trigger_type": "poi_closed",
                        "day_number": int(target_day.get("day_number") or 1),
                        "closed_poi_id": closing_soon_items[0]["poi_id"],
                        "current_time_minutes": current_time_minutes,
                        "mode": "preview",
                    },
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            )

    return alerts


@router.post("/{trip_id}/simulate-event")
async def simulate_live_trip_event(trip_id: str, payload: SimulateEventRequest):
    """
    Live Simulator endpoint: injects a realistic disruption (rain slot, specific venue closure,
    or traffic delay) and broadcasts a Proactive Alert over SSE to all connected clients.
    """
    trigger = payload.trigger_type.strip().lower()
    if trigger not in ("weather_rain", "poi_closed", "traffic_delay"):
        raise HTTPException(
            status_code=400,
            detail="Loại sự cố không hợp lệ. Chỉ chấp nhận: weather_rain, poi_closed, traffic_delay.",
        )

    _, trip, _, existing_days = _load_trip_and_days(trip_id)
    if not trip:
        raise HTTPException(status_code=404, detail="Không tìm thấy chuyến đi.")

    slot_vi_map = {
        "morning": "buổi sáng",
        "noon": "buổi trưa",
        "afternoon": "buổi chiều",
        "evening": "buổi tối",
        "all_day": "cả ngày",
    }

    closed_name = payload.closed_poi_name
    closed_id = payload.closed_poi_id
    if trigger == "poi_closed" and existing_days:
        day_obj = next(
            (d for d in existing_days if int(d.get("day_number") or 0) == payload.day_number),
            existing_days[0],
        )
        day_items = day_obj.get("items") or []
        if closed_id is not None and not closed_name:
            match_it = next((it for it in day_items if int(it.get("poi_id") or -1) == int(closed_id)), None)
            if match_it:
                closed_name = (match_it.get("poi") or {}).get("name")
        elif closed_id is None and day_items:
            first_unfrozen = next(
                (it for it in day_items if str(it.get("status") or "planned") != "visited" and not it.get("is_locked")),
                day_items[0],
            )
            closed_id = int(first_unfrozen["poi_id"])
            closed_name = (first_unfrozen.get("poi") or {}).get("name")

    if trigger == "weather_rain":
        slot_vi = slot_vi_map.get((payload.rain_slot or "afternoon").lower(), "buổi chiều")
        prob_pct = int(round((payload.rain_prob if payload.rain_prob is not None else 0.9) * 100))
        title = f"Cảnh báo mưa lớn {slot_vi} Ngày {payload.day_number} ({prob_pct}%)"
        default_msg = (
            f"Hệ thống giám sát thời tiết phát hiện mưa to {slot_vi} Ngày {payload.day_number} tại {trip.get('city', '')}. "
            f"Bấm xem đề xuất để thử Hoán đổi chéo ngày hoặc chuyển điểm trong nhà."
        )
        recommended_payload: Dict[str, Any] = {
            "trigger_type": "weather_rain",
            "day_number": payload.day_number,
            "mode": "preview",
            "current_time_minutes": payload.current_time_minutes,
            "current_gps": payload.current_gps,
            "simulation_overrides": {
                "rain_slot": payload.rain_slot or "afternoon",
                "rain_prob": payload.rain_prob if payload.rain_prob is not None else 0.9,
            },
        }
        severity = "high"
    elif trigger == "poi_closed":
        label = closed_name or (f"POI #{closed_id}" if closed_id else "1 địa điểm")
        title = f"Sự cố đóng cửa đột xuất: {label}"
        default_msg = (
            f"'{label}' (Ngày {payload.day_number}) vừa báo đóng cửa/bảo trì đột xuất. "
            f"ARIA đã sẵn sàng đề xuất điểm thay thế tối ưu gần nhất."
        )
        recommended_payload = {
            "trigger_type": "poi_closed",
            "day_number": payload.day_number,
            "closed_poi_id": closed_id,
            "mode": "preview",
            "current_time_minutes": payload.current_time_minutes,
            "current_gps": payload.current_gps,
        }
        severity = "high"
    else:
        title = f"Cảnh báo kẹt xe / trễ giờ +{payload.delay_minutes} phút (Ngày {payload.day_number})"
        default_msg = (
            f"Tình trạng giao thông chậm ~{payload.delay_minutes} phút tại Ngày {payload.day_number}. "
            f"Bấm xem trước để tịnh tiến lịch trình an toàn (không vượt giờ đóng cửa)."
        )
        recommended_payload = {
            "trigger_type": "traffic_delay",
            "day_number": payload.day_number,
            "delay_minutes": payload.delay_minutes,
            "mode": "preview",
            "current_time_minutes": payload.current_time_minutes,
            "current_gps": payload.current_gps,
        }
        severity = "medium"

    alert = {
        "alert_id": str(uuid.uuid4()),
        "trip_id": trip_id,
        "source": "live_simulator",
        "trigger_type": trigger,
        "severity": severity,
        "day_number": payload.day_number,
        "title": title,
        "message": (payload.message or default_msg).strip(),
        "recommended_replan_payload": recommended_payload,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    _store_recent_alert(trip_id, alert)

    subscribers = list(_TRIP_SUBSCRIBERS.get(trip_id, set()))
    notified = 0
    for q in subscribers:
        try:
            q.put_nowait(alert)
            notified += 1
        except asyncio.QueueFull:
            pass

    return {
        "status": "dispatched",
        "trip_id": trip_id,
        "subscribers_notified": notified,
        "alert": alert,
    }


@router.get("/{trip_id}/alerts")
def get_recent_trip_alerts(
    trip_id: str,
    day_number: int = Query(1, ge=1, le=7),
    current_time_minutes: Optional[int] = Query(None, ge=0, le=1439),
):
    """Fetch buffered simulated alerts plus live context check alerts."""
    proactive = _evaluate_trip_context_alerts(
        trip_id=trip_id,
        day_number=day_number,
        current_time_minutes=current_time_minutes,
    )
    buffered = list(_RECENT_ALERTS.get(trip_id, []))
    return {
        "trip_id": trip_id,
        "alerts": list(reversed(buffered)) + proactive,
        "count": len(buffered) + len(proactive),
    }


@router.get("/{trip_id}/stream")
async def stream_trip_monitor(
    trip_id: str,
    request: Request,
    day_number: int = Query(1, ge=1, le=7),
    current_time_minutes: Optional[int] = Query(None, ge=0, le=1439),
    once: bool = Query(False, description="Emit initial connection & context snapshot then close (for tests)"),
    heartbeat_seconds: int = Query(20, ge=2, le=60),
):
    """
    Server-Sent Events (`text/event-stream`) stream pushing proactive weather/delay
    checks and real-time Live Simulator alerts directly to the browser.
    """
    queue: asyncio.Queue = asyncio.Queue(maxsize=32)
    _TRIP_SUBSCRIBERS.setdefault(trip_id, set()).add(queue)

    async def event_generator() -> AsyncGenerator[str, None]:
        seen_context_sigs: Set[str] = set()
        heartbeat_ticks = 0
        try:
            yield _format_sse(
                "connected",
                {
                    "trip_id": trip_id,
                    "day_number": day_number,
                    "status": "monitoring_active",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                },
            )

            # Emit latest buffered simulated alert (if any) & live context check (off event loop)
            recent = _RECENT_ALERTS.get(trip_id, [])
            if recent:
                yield _format_sse("proactive_alert", recent[-1])

            context_alerts = await asyncio.to_thread(
                _evaluate_trip_context_alerts,
                trip_id,
                day_number,
                current_time_minutes,
            )
            for alert in context_alerts:
                sig = f"{alert.get('source')}|{alert.get('trigger_type')}|{alert.get('day_number')}|{alert.get('title')}"
                seen_context_sigs.add(sig)
                yield _format_sse("proactive_alert", alert)

            if once:
                return

            while True:
                if await request.is_disconnected():
                    break
                try:
                    alert_item = await asyncio.wait_for(queue.get(), timeout=float(heartbeat_seconds))
                    yield _format_sse("proactive_alert", alert_item)
                except asyncio.TimeoutError:
                    heartbeat_ticks += 1
                    # Periodically re-evaluate live weather & schedule context every 3 heartbeats
                    if heartbeat_ticks % 3 == 0:
                        periodic_alerts = await asyncio.to_thread(
                            _evaluate_trip_context_alerts,
                            trip_id,
                            day_number,
                            current_time_minutes,
                        )
                        for alert in periodic_alerts:
                            sig = f"{alert.get('source')}|{alert.get('trigger_type')}|{alert.get('day_number')}|{alert.get('title')}"
                            if sig not in seen_context_sigs:
                                seen_context_sigs.add(sig)
                                yield _format_sse("proactive_alert", alert)
                    yield _format_sse(
                        "heartbeat",
                        {
                            "trip_id": trip_id,
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                        },
                    )
        finally:
            subs = _TRIP_SUBSCRIBERS.get(trip_id)
            if subs:
                subs.discard(queue)
                if not subs:
                    _TRIP_SUBSCRIBERS.pop(trip_id, None)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
