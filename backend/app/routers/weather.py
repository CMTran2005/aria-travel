from fastapi import APIRouter, HTTPException, Query
from app.services.weather import get_current_weather, get_weather_forecast

router = APIRouter(prefix="/weather", tags=["Weather"])


@router.get("/{city}/forecast")
def fetch_city_weather_forecast(
    city: str,
    force_refresh: bool = Query(False, description="Bypass 15-minute coordinate cache"),
):
    """
    Fetch OpenWeatherMap 5-day / 3-hour Forecast with slot-level outdoor risk scores.
    """
    try:
        return get_weather_forecast(city, force_refresh=force_refresh)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi lấy dự báo thời tiết 3h: {str(e)}")


@router.get("/{city}")
def fetch_city_weather(city: str):
    """
    Fetch real-time weather for city (15-min cached, with offline fallback).
    """
    try:
        return get_current_weather(city)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi lấy thông tin thời tiết: {str(e)}")
