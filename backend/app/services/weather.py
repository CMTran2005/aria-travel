from __future__ import annotations

from datetime import datetime, timedelta, timezone
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.core.config import settings
from app.data.vietnam_provinces_2025 import resolve_province

WEATHER_CACHE_TTL_SECONDS = 15 * 60  # 15-minute cache per province coordinates
VN_TZ = timezone(timedelta(hours=7))

# Mapping of popular cities/aliases to approximate coordinates
CITY_COORDINATES: Dict[str, Dict[str, float]] = {
    "Hội An": {"lat": 15.8800, "lon": 108.3300},
    "Đà Nẵng": {"lat": 16.0544, "lon": 108.2022},
    "Huế": {"lat": 16.4637, "lon": 107.5909},
    "Hà Nội": {"lat": 21.0285, "lon": 105.8542},
    "TP. Hồ Chí Minh": {"lat": 10.8231, "lon": 106.6297},
    "Đà Lạt": {"lat": 11.9404, "lon": 108.4583},
    "Nha Trang": {"lat": 12.2388, "lon": 109.1967},
    "Sa Pa": {"lat": 22.3364, "lon": 103.8438},
    "Ninh Bình": {"lat": 20.2506, "lon": 105.9745},
    "Phú Quốc": {"lat": 10.2899, "lon": 103.9840},
}

_CACHE_LOCK = threading.Lock()
_CURRENT_WEATHER_CACHE: Dict[Tuple[float, float], Tuple[float, Dict[str, Any]]] = {}
_FORECAST_WEATHER_CACHE: Dict[Tuple[float, float], Tuple[float, Dict[str, Any]]] = {}


def clear_weather_cache() -> None:
    """Clear in-memory weather caches (for testing or forced refresh)."""
    with _CACHE_LOCK:
        _CURRENT_WEATHER_CACHE.clear()
        _FORECAST_WEATHER_CACHE.clear()


def _resolve_weather_coords(city: str) -> Dict[str, float]:
    if city in CITY_COORDINATES:
        return CITY_COORDINATES[city]
    resolved = resolve_province(city)
    if resolved and resolved.get("province"):
        prov = resolved["province"]
        return {"lat": float(prov["center_lat"]), "lon": float(prov["center_lon"])}
    return {"lat": 16.0544, "lon": 108.2022}


def _coord_cache_key(coords: Dict[str, float]) -> Tuple[float, float]:
    return (round(float(coords["lat"]), 2), round(float(coords["lon"]), 2))


def _minute_to_slot_label(minute_of_day: int) -> str:
    if minute_of_day < 660:
        return "morning"
    if minute_of_day < 810:
        return "noon"
    if minute_of_day < 1050:
        return "afternoon"
    return "evening"


def compute_weather_risk_score(
    pop: float,
    rain_3h_mm: float = 0.0,
    condition: str = "Clear",
    temp_c: float = 27.5,
    wind_speed_ms: float = 3.0,
) -> float:
    """
    Compute normalized outdoor weather risk score in [0.0, 1.0].
    Combines precipitation probability (`pop`), rain volume (`rain_3h_mm`),
    severe weather condition, extreme heat, and high wind.
    """
    pop_clamped = max(0.0, min(1.0, float(pop)))
    rain_mm = max(0.0, float(rain_3h_mm))
    cond_l = (condition or "clear").strip().lower()

    # Precipitation component
    rain_intensity = min(1.0, rain_mm / 10.0)
    risk = max(pop_clamped * 0.85, 0.50 * pop_clamped + 0.50 * rain_intensity)

    if any(k in cond_l for k in ("thunder", "storm", "squall", "tornado")):
        risk = max(risk, 0.92)
    elif any(k in cond_l for k in ("rain", "drizzle")):
        risk = max(risk, 0.65 if rain_mm >= 1.5 else 0.52)

    # Thermal & wind discomfort adjustments
    if temp_c >= 37.0:
        risk = max(risk, 0.55)
    elif temp_c >= 35.0:
        risk = min(1.0, risk + 0.12)
    elif temp_c <= 10.0:
        risk = min(1.0, risk + 0.12)

    if wind_speed_ms >= 12.0:
        risk = min(1.0, risk + 0.15)

    return round(max(0.0, min(1.0, risk)), 3)


def get_current_weather(city: str, force_refresh: bool = False) -> Dict[str, Any]:
    """
    Fetch current weather from OpenWeatherMap API with 15-minute coordinate cache.
    If API key is missing or request fails, returns realistic fallback data.
    """
    api_key = settings.OPENWEATHER_API_KEY
    coords = _resolve_weather_coords(city)
    cache_key = _coord_cache_key(coords)
    now_ts = time.time()

    if not force_refresh:
        with _CACHE_LOCK:
            cached = _CURRENT_WEATHER_CACHE.get(cache_key)
            if cached and (now_ts - cached[0]) < WEATHER_CACHE_TTL_SECONDS:
                return {**cached[1], "city": city, "cached": True}

    if api_key and api_key != "your-openweather-api-key":
        try:
            url = "https://api.openweathermap.org/data/2.5/weather"
            params = {
                "lat": coords["lat"],
                "lon": coords["lon"],
                "appid": api_key,
                "units": "metric",
                "lang": "vi",
            }
            with httpx.Client(timeout=4.0) as client:
                res = client.get(url, params=params)
                if res.status_code == 200:
                    data = res.json()
                    weather_info = (data.get("weather") or [{}])[0]
                    weather_desc = weather_info.get("description", "Quang đãng")
                    main_cond = weather_info.get("main", "Clear")
                    temp = round(float(data.get("main", {}).get("temp", 28.0)), 1)
                    humidity = int(data.get("main", {}).get("humidity", 70))
                    wind_speed = round(float(data.get("wind", {}).get("speed", 3.0)), 1)
                    rain_1h = float((data.get("rain") or {}).get("1h", 0.0) or 0.0)

                    is_bad_weather = (
                        main_cond.lower() in ("rain", "thunderstorm", "drizzle", "snow")
                        or "mưa" in weather_desc.lower()
                        or rain_1h >= 1.0
                    )
                    pop_est = 0.85 if is_bad_weather else (0.25 if "cloud" in main_cond.lower() else 0.10)

                    payload = {
                        "city": city,
                        "coords": coords,
                        "temperature_c": temp,
                        "condition": main_cond,
                        "description": weather_desc.capitalize(),
                        "humidity_percent": humidity,
                        "wind_speed_ms": wind_speed,
                        "rain_probability": pop_est,
                        "is_bad_weather": is_bad_weather,
                        "risk_score": compute_weather_risk_score(
                            pop=pop_est,
                            rain_3h_mm=rain_1h * 3.0,
                            condition=main_cond,
                            temp_c=temp,
                            wind_speed_ms=wind_speed,
                        ),
                        "source": "openweathermap",
                        "cached": False,
                    }
                    with _CACHE_LOCK:
                        _CURRENT_WEATHER_CACHE[cache_key] = (now_ts, payload)
                    return payload
        except Exception:
            pass

    # Realistic fallback (clear & pleasant tropical weather)
    fallback = {
        "city": city,
        "coords": coords,
        "temperature_c": 27.5,
        "condition": "Clear",
        "description": "Trời nắng đẹp, thoáng đãng",
        "humidity_percent": 68,
        "wind_speed_ms": 3.2,
        "rain_probability": 0.12,
        "is_bad_weather": False,
        "risk_score": 0.10,
        "source": "fallback",
        "cached": False,
    }
    return fallback


def _build_slot_risks_and_summary(
    slots: List[Dict[str, Any]],
) -> Tuple[Dict[int, Dict[str, float]], List[Dict[str, Any]]]:
    slot_buckets: Dict[int, Dict[str, List[float]]] = {}
    day_entries: Dict[int, List[Dict[str, Any]]] = {}

    for sl in slots:
        d_off = int(sl["day_offset"])
        mid_min = int((sl["start_minute"] + sl["end_minute"]) // 2)
        s_label = _minute_to_slot_label(mid_min)
        slot_buckets.setdefault(d_off, {}).setdefault(s_label, []).append(float(sl["risk_score"]))
        day_entries.setdefault(d_off, []).append(sl)

    slot_risks: Dict[int, Dict[str, float]] = {}
    for d_off, label_map in sorted(slot_buckets.items()):
        slot_risks[d_off] = {
            lbl: round(max(vals), 3) for lbl, vals in label_map.items()
        }

    daily_summary: List[Dict[str, Any]] = []
    for d_off in sorted(day_entries.keys()):
        entries = day_entries[d_off]
        worst = max(entries, key=lambda x: float(x["risk_score"]))
        avg_temp = round(sum(float(e["temperature_c"]) for e in entries) / len(entries), 1)
        max_pop = round(max(float(e["pop"]) for e in entries), 2)
        max_risk = round(float(worst["risk_score"]), 3)
        daily_summary.append(
            {
                "day_offset": d_off,
                "date": entries[0].get("date", ""),
                "avg_temp_c": avg_temp,
                "max_pop": max_pop,
                "max_risk": max_risk,
                "is_rainy": max_risk >= 0.50 or max_pop >= 0.55,
                "condition": worst["condition"],
                "description": worst["description"],
            }
        )

    return slot_risks, daily_summary


def _build_fallback_forecast(city: str, canonical_city: str, coords: Dict[str, float]) -> Dict[str, Any]:
    """Deterministic 5-day / 3-hour tropical Vietnam forecast fallback when OWM is offline."""
    now_local = datetime.now(VN_TZ)
    base_date = now_local.date()

    # Subtle diurnal pattern: crisp morning, slight tropical afternoon shower chance
    hour_profile = [
        (6, 25.0, 0.08, 0.0, "Clear", "Nắng nhẹ buổi sáng"),
        (9, 28.0, 0.10, 0.0, "Clear", "Trời nắng đẹp"),
        (12, 30.5, 0.14, 0.0, "Clouds", "Mây rải rác"),
        (15, 29.0, 0.22, 0.2, "Clouds", "Có mây, gió mát"),
        (18, 26.5, 0.15, 0.0, "Clear", "Mát mẻ buổi tối"),
        (21, 24.5, 0.10, 0.0, "Clear", "Trời quang"),
    ]

    slots: List[Dict[str, Any]] = []
    for day_offset in range(5):
        day_str = (base_date + timedelta(days=day_offset)).isoformat()
        for hour, temp_c, pop, rain_mm, cond, desc in hour_profile:
            start_min = hour * 60
            end_min = min(1440, start_min + 180)
            risk = compute_weather_risk_score(pop=pop, rain_3h_mm=rain_mm, condition=cond, temp_c=temp_c)
            slots.append(
                {
                    "day_offset": day_offset,
                    "date": day_str,
                    "dt_txt": f"{day_str} {hour:02d}:00:00",
                    "hour": hour,
                    "start_minute": start_min,
                    "end_minute": end_min,
                    "pop": pop,
                    "rain_3h_mm": rain_mm,
                    "temperature_c": temp_c,
                    "humidity_percent": 70,
                    "wind_speed_ms": 3.0,
                    "condition": cond,
                    "description": desc,
                    "risk_score": risk,
                }
            )

    slot_risks, daily_summary = _build_slot_risks_and_summary(slots)
    return {
        "city": city,
        "canonical_city": canonical_city,
        "coords": coords,
        "current": {
            "city": city,
            "temperature_c": 27.5,
            "condition": "Clear",
            "description": "Trời nắng đẹp, thoáng đãng",
            "humidity_percent": 68,
            "wind_speed_ms": 3.2,
            "is_bad_weather": False,
            "rain_probability": 0.12,
            "risk_score": 0.10,
            "source": "fallback",
        },
        "slots": slots,
        "slot_risks": slot_risks,
        "daily_summary": daily_summary,
        "is_bad_weather": False,
        "condition": "Clear",
        "description": "Trời nắng đẹp, thoáng đãng",
        "temperature_c": 27.5,
        "rain_prob": 0.12,
        "source": "fallback",
        "cached": False,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


def get_weather_forecast(city: str, force_refresh: bool = False) -> Dict[str, Any]:
    """
    Fetch OpenWeatherMap 5-day / 3-hour Forecast (`/data/2.5/forecast`) with 15-minute
    in-memory cache keyed by province coordinates.
    Returns structured 3h `slots`, `slot_risks` (compatible with MO-TOPTW optimizer),
    and `daily_summary`. Falls back cleanly offline.
    """
    resolved = resolve_province(city) if city else None
    canonical_city = resolved["city"] if resolved else city
    coords = _resolve_weather_coords(city)
    cache_key = _coord_cache_key(coords)
    now_ts = time.time()

    if not force_refresh:
        with _CACHE_LOCK:
            cached = _FORECAST_WEATHER_CACHE.get(cache_key)
            if cached and (now_ts - cached[0]) < WEATHER_CACHE_TTL_SECONDS:
                return {**cached[1], "city": city, "cached": True}

    api_key = settings.OPENWEATHER_API_KEY
    if api_key and api_key != "your-openweather-api-key":
        try:
            url = "https://api.openweathermap.org/data/2.5/forecast"
            params = {
                "lat": coords["lat"],
                "lon": coords["lon"],
                "appid": api_key,
                "units": "metric",
                "lang": "vi",
            }
            with httpx.Client(timeout=5.0) as client:
                res = client.get(url, params=params)
                if res.status_code == 200:
                    raw = res.json()
                    entries = raw.get("list") or []
                    if entries:
                        today_vn = datetime.now(VN_TZ).date()
                        slots: List[Dict[str, Any]] = []
                        for item in entries:
                            dt_epoch = item.get("dt")
                            if dt_epoch is not None:
                                dt_local = datetime.fromtimestamp(int(dt_epoch), tz=VN_TZ)
                            else:
                                dt_txt_raw = str(item.get("dt_txt") or "")
                                dt_local = datetime.strptime(dt_txt_raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(VN_TZ)

                            day_offset = max(0, (dt_local.date() - today_vn).days)
                            if day_offset > 5:
                                continue

                            start_min = dt_local.hour * 60 + dt_local.minute
                            end_min = min(1440, start_min + 180)
                            pop = round(max(0.0, min(1.0, float(item.get("pop", 0.0) or 0.0))), 2)
                            rain_3h = round(float((item.get("rain") or {}).get("3h", 0.0) or 0.0), 2)
                            main_blk = item.get("main") or {}
                            temp_c = round(float(main_blk.get("temp", 27.5)), 1)
                            humidity = int(main_blk.get("humidity", 70))
                            wind_ms = round(float((item.get("wind") or {}).get("speed", 3.0)), 1)
                            w_obj = (item.get("weather") or [{}])[0]
                            cond = str(w_obj.get("main", "Clear"))
                            desc = str(w_obj.get("description", "Quang đãng")).capitalize()
                            risk = compute_weather_risk_score(
                                pop=pop,
                                rain_3h_mm=rain_3h,
                                condition=cond,
                                temp_c=temp_c,
                                wind_speed_ms=wind_ms,
                            )
                            slots.append(
                                {
                                    "day_offset": day_offset,
                                    "date": dt_local.date().isoformat(),
                                    "dt_txt": dt_local.strftime("%Y-%m-%d %H:%M:%S"),
                                    "hour": dt_local.hour,
                                    "start_minute": start_min,
                                    "end_minute": end_min,
                                    "pop": pop,
                                    "rain_3h_mm": rain_3h,
                                    "temperature_c": temp_c,
                                    "humidity_percent": humidity,
                                    "wind_speed_ms": wind_ms,
                                    "condition": cond,
                                    "description": desc,
                                    "risk_score": risk,
                                }
                            )

                        if slots:
                            slot_risks, daily_summary = _build_slot_risks_and_summary(slots)
                            first = slots[0]
                            current_block = get_current_weather(city, force_refresh=force_refresh)
                            result = {
                                "city": city,
                                "canonical_city": canonical_city,
                                "coords": coords,
                                "current": current_block,
                                "slots": slots,
                                "slot_risks": slot_risks,
                                "daily_summary": daily_summary,
                                "is_bad_weather": bool(current_block.get("is_bad_weather")) or (first["risk_score"] >= 0.55),
                                "condition": current_block.get("condition", first["condition"]),
                                "description": current_block.get("description", first["description"]),
                                "temperature_c": current_block.get("temperature_c", first["temperature_c"]),
                                "rain_prob": first["pop"],
                                "source": "openweathermap",
                                "cached": False,
                                "fetched_at": datetime.now(timezone.utc).isoformat(),
                            }
                            with _CACHE_LOCK:
                                _FORECAST_WEATHER_CACHE[cache_key] = (now_ts, result)
                            return result
        except Exception:
            pass

    fallback = _build_fallback_forecast(city, canonical_city, coords)
    with _CACHE_LOCK:
        _FORECAST_WEATHER_CACHE[cache_key] = (now_ts, fallback)
    return fallback


def get_slot_weather_risk(
    forecast: Optional[Dict[str, Any]],
    day_offset: int,
    start_minute: int,
    end_minute: int,
) -> Dict[str, Any]:
    """
    Evaluate weather risk for a specific schedule window `[start_minute, end_minute]`
    on `day_offset` (0-indexed: Day 1 -> day_offset=0) using 3-hour forecast blocks.
    Returns `pop`, `rain_3h_mm`, `temperature_c`, `condition`, `description`, `risk_score` ∈ [0, 1].
    """
    s_min = max(0, min(1440, int(start_minute)))
    e_min = max(s_min + 1, min(1440, int(end_minute)))
    mid_min = (s_min + e_min) // 2
    slot_label = _minute_to_slot_label(mid_min)

    if not isinstance(forecast, dict):
        return {
            "day_offset": day_offset,
            "start_minute": s_min,
            "end_minute": e_min,
            "slot_label": slot_label,
            "pop": 0.12,
            "rain_3h_mm": 0.0,
            "temperature_c": 27.5,
            "condition": "Clear",
            "description": "Thời tiết thuận lợi",
            "risk_score": 0.10,
            "is_high_risk": False,
        }

    # Check structured 3-hour slots first
    slots = forecast.get("slots")
    if isinstance(slots, list) and slots:
        day_slots = [sl for sl in slots if int(sl.get("day_offset", -1)) == int(day_offset)]
        if not day_slots:
            # Clamp to nearest available forecast day (e.g. Day 6-7 of a long trip)
            avail_days = sorted({int(sl.get("day_offset", 0)) for sl in slots})
            nearest_day = min(avail_days, key=lambda d: abs(d - int(day_offset)))
            day_slots = [sl for sl in slots if int(sl.get("day_offset", -1)) == nearest_day]

        overlapping = [
            sl
            for sl in day_slots
            if int(sl.get("start_minute", 0)) < e_min and int(sl.get("end_minute", 1440)) > s_min
        ]
        if not overlapping and day_slots:
            nearest = min(
                day_slots,
                key=lambda sl: abs(((int(sl.get("start_minute", 0)) + int(sl.get("end_minute", 180))) // 2) - mid_min),
            )
            overlapping = [nearest]

        if overlapping:
            worst = max(overlapping, key=lambda sl: float(sl.get("risk_score", 0.0)))
            max_pop = max(float(sl.get("pop", 0.0)) for sl in overlapping)
            max_rain = max(float(sl.get("rain_3h_mm", 0.0)) for sl in overlapping)
            avg_temp = round(sum(float(sl.get("temperature_c", 27.5)) for sl in overlapping) / len(overlapping), 1)
            risk_score = round(max(float(sl.get("risk_score", 0.0)) for sl in overlapping), 3)
            return {
                "day_offset": day_offset,
                "start_minute": s_min,
                "end_minute": e_min,
                "slot_label": slot_label,
                "pop": round(max_pop, 2),
                "rain_3h_mm": round(max_rain, 2),
                "temperature_c": avg_temp,
                "condition": worst.get("condition", "Clear"),
                "description": worst.get("description", "Quang đãng"),
                "risk_score": risk_score,
                "is_high_risk": risk_score >= 0.50 or max_pop >= 0.55,
            }

    # Check simplified `slot_risks` map (often used in simulations / unit tests)
    slot_risks = forecast.get("slot_risks")
    if isinstance(slot_risks, dict):
        day_map = slot_risks.get(day_offset)
        if day_map is None:
            day_map = slot_risks.get(str(day_offset))
        if isinstance(day_map, dict) and slot_label in day_map:
            r_val = round(max(0.0, min(1.0, float(day_map[slot_label]))), 3)
            is_high = r_val >= 0.50
            return {
                "day_offset": day_offset,
                "start_minute": s_min,
                "end_minute": e_min,
                "slot_label": slot_label,
                "pop": r_val,
                "rain_3h_mm": round(r_val * 8.0, 2) if is_high else 0.0,
                "temperature_c": float(forecast.get("temperature_c", 27.5)),
                "condition": "Rain" if is_high else "Clear",
                "description": "Mưa lớn cục bộ" if is_high else "Thời tiết thuận lợi",
                "risk_score": r_val,
                "is_high_risk": is_high,
            }

    # Fallback to flat current-weather dict
    is_bad = bool(forecast.get("is_bad_weather"))
    pop = float(forecast.get("rain_probability") or forecast.get("rain_prob") or forecast.get("pop") or (0.80 if is_bad else 0.12))
    cond = str(forecast.get("condition") or ("Rain" if is_bad else "Clear"))
    temp_c = float(forecast.get("temperature_c") or 27.5)
    risk_score = compute_weather_risk_score(pop=pop, rain_3h_mm=5.0 if is_bad else 0.0, condition=cond, temp_c=temp_c)
    return {
        "day_offset": day_offset,
        "start_minute": s_min,
        "end_minute": e_min,
        "slot_label": slot_label,
        "pop": round(pop, 2),
        "rain_3h_mm": 5.0 if is_bad else 0.0,
        "temperature_c": temp_c,
        "condition": cond,
        "description": str(forecast.get("description") or ("Mưa to" if is_bad else "Thời tiết thuận lợi")),
        "risk_score": risk_score,
        "is_high_risk": risk_score >= 0.50 or is_bad,
    }
