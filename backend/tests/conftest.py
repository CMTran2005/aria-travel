"""
Pytest offline test isolation.

Guarantees that running `pytest` directly works 100% offline, fast, and
deterministically even when `backend/.env` contains live Supabase, LLM,
OpenWeather, or OSRM credentials.
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.core.supabase import reset_supabase_client
from app.services import routing as routing_service


def _apply_offline_settings() -> None:
    settings.SUPABASE_URL = ""
    settings.SUPABASE_SERVICE_KEY = ""
    settings.GROQ_API_KEY = ""
    settings.OPENROUTER_API_KEY = ""
    settings.OPENWEATHER_API_KEY = ""
    settings.OSRM_BASE_URL = ""
    reset_supabase_client()


# Disable live credentials immediately when pytest loads conftest.py
# (before test modules import FastAPI app or routers).
_apply_offline_settings()


class _OfflineBlockedHttpxClient:
    """Instant offline stub preventing live OSRM HTTP requests during pytest."""

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def get(self, *args, **kwargs):
        raise RuntimeError("External OSRM HTTP disabled in offline pytest mode")


@pytest.fixture(autouse=True)
def _isolate_offline_environment(monkeypatch: pytest.MonkeyPatch):
    """Re-enforce offline settings before every test and block live OSRM HTTP calls."""
    monkeypatch.setattr(settings, "SUPABASE_URL", "")
    monkeypatch.setattr(settings, "SUPABASE_SERVICE_KEY", "")
    monkeypatch.setattr(settings, "GROQ_API_KEY", "")
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "")
    monkeypatch.setattr(settings, "OPENWEATHER_API_KEY", "")
    monkeypatch.setattr(settings, "OSRM_BASE_URL", "")
    monkeypatch.setattr(routing_service.httpx, "Client", _OfflineBlockedHttpxClient)
    reset_supabase_client()
    yield
    reset_supabase_client()
