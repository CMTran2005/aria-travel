import importlib.util
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import settings
from app.core.supabase import get_supabase_client
from app.data.vietnam_provinces_2025 import VIETNAM_PROVINCES_2025
from app.routers import trips, pois, weather
from app.services.fallback_store import get_all_local_pois

app = FastAPI(
    title="ARIA API",
    description="Adaptive Route Intelligence Assistant API — Multi-Objective & AI Travel System",
    version="2.0.0",
)

# Standards-compliant CORS setup (explicit origin whitelist with credentials)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Core Routers
app.include_router(trips.router, prefix="/api")
app.include_router(pois.router, prefix="/api")
app.include_router(weather.router, prefix="/api")

# Optional v2 Routers (registered automatically when present in later phases P3-P5)
for _mod_name in ("copilot", "monitor", "benchmark"):
    if importlib.util.find_spec(f"app.routers.{_mod_name}") is not None:
        _mod = __import__(f"app.routers.{_mod_name}", fromlist=["router"])
        if hasattr(_mod, "router"):
            app.include_router(_mod.router, prefix="/api")


@app.get("/health")
def health_check():
    supabase_status = "offline_fallback"
    pgvector_status = "offline_fallback"

    client = get_supabase_client()
    if client is not None:
        try:
            client.table("pois").select("id").limit(1).execute()
            supabase_status = "connected"
            try:
                # Lightweight probe for v2 pgvector RPC availability
                client.rpc(
                    "match_pois_semantic",
                    {"query_embedding": None, "target_city": "TP. Đà Nẵng", "match_count": 1},
                ).execute()
                pgvector_status = "ready"
            except Exception:
                pgvector_status = "migration_pending"
        except Exception as e:
            supabase_status = f"error: {str(e)}"
            pgvector_status = "unreachable"

    fastembed_installed = importlib.util.find_spec("fastembed") is not None
    ortools_installed = importlib.util.find_spec("ortools") is not None
    local_pois = get_all_local_pois()

    return {
        "status": "ok",
        "service": "ARIA Backend",
        "version": "2.0.0",
        "database": supabase_status,
        "pgvector": pgvector_status,
        "fastembed": "installed" if fastembed_installed else "missing",
        "ortools": "installed" if ortools_installed else "missing",
        "embedding_model": settings.EMBEDDING_MODEL,
        "groq_model": settings.GROQ_MODEL,
        "provinces_count": len(VIETNAM_PROVINCES_2025),
        "dataset_pois_count": len(local_pois),
    }
