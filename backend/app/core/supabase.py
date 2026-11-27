from typing import Optional
from supabase import create_client, Client
from app.core.config import settings

_CACHED_CLIENT: Optional[Client] = None
_INIT_ATTEMPTED: bool = False


def is_supabase_configured() -> bool:
    url = (settings.SUPABASE_URL or "").strip()
    key = (settings.SUPABASE_SERVICE_KEY or "").strip()
    if not url or not key:
        return False
    if "your-project-id" in url or "your-supabase" in key:
        return False
    return url.startswith("http://") or url.startswith("https://")


def get_supabase_client() -> Optional[Client]:
    """
    Safely return a Supabase client instance, or None when credentials are
    not configured / unreachable so endpoints fall back cleanly to local storage.
    """
    global _CACHED_CLIENT, _INIT_ATTEMPTED

    if not is_supabase_configured():
        return None

    if _CACHED_CLIENT is not None:
        return _CACHED_CLIENT

    if _INIT_ATTEMPTED:
        return None

    _INIT_ATTEMPTED = True
    try:
        _CACHED_CLIENT = create_client(settings.SUPABASE_URL, settings.SUPABASE_SERVICE_KEY)
        return _CACHED_CLIENT
    except Exception as exc:
        print(f"[Supabase] Failed to initialize client, using offline fallback: {exc}")
        return None


def reset_supabase_client() -> None:
    """Reset cached client (useful for tests or runtime re-configuration)."""
    global _CACHED_CLIENT, _INIT_ATTEMPTED
    _CACHED_CLIENT = None
    _INIT_ATTEMPTED = False
