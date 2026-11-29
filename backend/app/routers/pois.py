from fastapi import APIRouter, HTTPException, Query
from typing import Optional, List, Dict, Any
import uuid
from pydantic import BaseModel, Field

from app.core.supabase import get_supabase_client
from app.core.geo import parse_wkb_point
from app.data.vietnam_provinces_2025 import (
    get_city_query_variants,
    list_all_provinces,
    normalize_place_text,
    resolve_province,
)
from app.services.fallback_store import (
    INTERACTION_ACTION_WEIGHTS,
    VALID_INTERACTION_ACTIONS,
    compute_preferences_from_interactions,
    enrich_poi_with_v2_metadata,
    get_curated_pois_for_city,
    get_local_poi_by_id,
    get_local_user_interactions,
    get_local_user_preferences,
    record_local_interaction,
)
from app.services.osm_fetcher import CURATED_HOI_AN_POIS, CURATED_DALAT_POIS, CURATED_DANANG_POIS
from app.services.recommender import get_user_preference_profile, recommend_pois
from app.services.weather import get_current_weather

router = APIRouter(prefix="/pois", tags=["POIs"])


class UpdateLocationRequest(BaseModel):
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    data_source: Optional[str] = Field(
        None,
        description="Origin of the POI being edited ('supabase' or 'local'). Local POIs are blocked from overwriting Supabase rows.",
    )
    expected_name: Optional[str] = Field(
        None,
        description="Optional POI name guard to prevent accidental coordinate overwrite when IDs drift.",
    )


class POIInteractionRequest(BaseModel):
    user_id: str = Field(..., min_length=1, description="User UUID or guest identifier")
    poi_id: int = Field(..., ge=1)
    action: str = Field(..., description="liked | visited | skipped | removed | added | locked")
    trip_id: Optional[str] = None
    weight: Optional[float] = None
    poi: Optional[Dict[str, Any]] = None


def _is_valid_uuid(val: Optional[str]) -> bool:
    if not val:
        return False
    try:
        uuid.UUID(str(val))
        return True
    except (ValueError, TypeError):
        return False


class CreatePOIRequest(BaseModel):
    name: str
    category: str = "tourism"
    city: str
    sub_area: Optional[str] = None
    address: Optional[str] = ""
    latitude: float
    longitude: float
    avg_duration_minutes: Optional[int] = 60
    avg_cost_usd: Optional[float] = 0.0
    rating: Optional[float] = 4.5
    tags: Optional[List[str]] = []
    indoor_outdoor: Optional[str] = "both"
    best_time_slots: Optional[List[str]] = ["morning", "afternoon"]
    is_meal_spot: Optional[bool] = False
    price_tier: Optional[int] = 2
    description_vi: Optional[str] = ""
    source: Optional[str] = "manual"
    external_id: Optional[str] = None


@router.get("/provinces")
def get_vietnam_provinces_2025(
    q: Optional[str] = Query(None, description="Search by 2025 province name, old merged province, or tourist alias (e.g. Hội An, Đà Lạt, Phú Quốc)"),
    region: Optional[str] = Query(None, description="Filter by region: Miền Bắc | Miền Trung | Miền Nam"),
):
    """
    Return the official 34 provinces/cities of Vietnam (Resolution 202/2025/QH15)
    with merged-province lineage and tourist sub-area aliases.
    """
    provinces = list_all_provinces()

    if region:
        norm_region = normalize_place_text(region)
        provinces = [p for p in provinces if normalize_place_text(p["region"]) == norm_region]

    resolved_hint = None
    if q and q.strip():
        norm_q = normalize_place_text(q)
        resolved = resolve_province(q)
        if resolved:
            resolved_hint = {
                "city": resolved["city"],
                "code": resolved["code"],
                "sub_area": resolved.get("sub_area"),
                "matched_via": resolved.get("matched_via"),
            }

        filtered = []
        for p in provinces:
            haystack = [p["name"], p["short_name"], p["code"], p["description"]]
            haystack.extend(p.get("merged_from", []))
            haystack.extend(p.get("aliases", []))
            if any(norm_q in normalize_place_text(item) for item in haystack):
                filtered.append(p)
        provinces = filtered

    return {
        "count": len(provinces),
        "resolution": "Nghị quyết 202/2025/QH15",
        "resolved": resolved_hint,
        "data": provinces,
    }


@router.get("/")
def get_pois(
    city: Optional[str] = Query(None, description="2025 province name or alias (e.g. TP. Đà Nẵng, Hội An, Đà Lạt, Phú Quốc)"),
    sub_area: Optional[str] = Query(None, description="Optional tourist sub-area filter"),
    category: Optional[str] = Query(None, description="Category filter"),
    limit: int = Query(100, ge=1, le=200),
):
    """
    Get POIs from Supabase (with WKB lat/lon decoded) or seamlessly from the
    standardized 1,020-POI Vietnam 34-province dataset when Supabase is offline/empty.
    """
    resolved = resolve_province(city) if city else None
    canonical_city = resolved["city"] if resolved else (city.strip() if city else None)
    effective_sub_area = sub_area or (resolved.get("sub_area") if resolved else None)
    city_variants = get_city_query_variants(city) if city else []

    client = get_supabase_client()
    if client is not None:
        try:
            query = client.table("pois").select("*")
            if city_variants:
                query = (
                    query.in_("city", city_variants)
                    if len(city_variants) > 1
                    else query.eq("city", city_variants[0])
                )
            if category:
                query = query.eq("category", category)

            fetch_limit = max(limit, 200) if (effective_sub_area and city_variants) else limit
            res = query.order("id").limit(fetch_limit).execute()
            rows = res.data or []
            if rows:
                default_lat = resolved["province"]["center_lat"] if resolved else 16.0544
                default_lon = resolved["province"]["center_lon"] if resolved else 108.2022
                pois: List[Dict[str, Any]] = []
                for row in rows:
                    lat_lon = parse_wkb_point(row.get("location"))
                    lat, lon = lat_lon if lat_lon else (default_lat, default_lon)
                    enriched = enrich_poi_with_v2_metadata({**row, "latitude": lat, "longitude": lon})
                    enriched["_data_source"] = "supabase"
                    pois.append(enriched)

                if effective_sub_area:
                    norm_sub = normalize_place_text(effective_sub_area)
                    sub_first = [p for p in pois if norm_sub in normalize_place_text(p.get("sub_area") or "")]
                    others = [p for p in pois if norm_sub not in normalize_place_text(p.get("sub_area") or "")]
                    pois = sub_first + others

                return {
                    "data": pois[:limit],
                    "count": len(pois[:limit]),
                    "resolved_city": canonical_city,
                    "resolved_sub_area": effective_sub_area,
                    "data_source": "supabase",
                }
        except Exception as exc:
            print(f"[POIs] Supabase query failed, falling back to local 1,020-POI dataset: {exc}")

    # Local standardized 1,020-POI dataset (strictly scoped to requested province; never cross-city)
    local_pois = get_curated_pois_for_city(city, sub_area=effective_sub_area)
    if category:
        cat_lower = category.strip().lower()
        local_pois = [p for p in local_pois if cat_lower in (p.get("category") or "").lower()]

    sliced = [{**p, "_data_source": "local"} for p in local_pois[:limit]]
    return {
        "data": sliced,
        "count": len(sliced),
        "resolved_city": canonical_city,
        "resolved_sub_area": effective_sub_area,
        "data_source": "local",
        "fallback": True,
    }


@router.post("/interactions")
def create_poi_interaction(payload: POIInteractionRequest):
    """
    Record a user-POI feedback interaction (`liked`, `visited`, `skipped`, `removed`,
    `added`, `locked`), persist to Supabase `user_poi_interactions` + local fallback store,
    and automatically refresh learned preference vector/JSON in `profiles.preferences`.
    """
    action_clean = payload.action.strip().lower()
    if action_clean not in VALID_INTERACTION_ACTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Hành động '{payload.action}' không hợp lệ. Chấp nhận: {', '.join(VALID_INTERACTION_ACTIONS)}.",
        )

    eff_weight = float(payload.weight) if payload.weight is not None else INTERACTION_ACTION_WEIGHTS[action_clean]
    poi_meta = payload.poi or get_local_poi_by_id(payload.poi_id)

    client = get_supabase_client()
    # Try fetching POI metadata from Supabase if not found locally
    if poi_meta is None and client is not None:
        try:
            p_res = client.table("pois").select("*").eq("id", payload.poi_id).limit(1).execute()
            if p_res.data:
                poi_meta = enrich_poi_with_v2_metadata(p_res.data[0])
        except Exception:
            pass

    local_result = record_local_interaction(
        user_id=payload.user_id,
        poi_id=payload.poi_id,
        action=action_clean,
        trip_id=payload.trip_id,
        weight=eff_weight,
        poi=poi_meta,
    )
    preferences = local_result["preferences"]
    persisted_to_db = False

    if client is not None and _is_valid_uuid(payload.user_id):
        try:
            db_record: Dict[str, Any] = {
                "user_id": payload.user_id,
                "poi_id": payload.poi_id,
                "action": action_clean,
                "weight": round(eff_weight, 3),
            }
            if payload.trip_id and _is_valid_uuid(payload.trip_id):
                db_record["trip_id"] = payload.trip_id

            client.table("user_poi_interactions").insert(db_record).execute()
            persisted_to_db = True

            # Refresh learned preferences in profiles.preferences
            try:
                inter_res = (
                    client.table("user_poi_interactions")
                    .select("poi_id, action, weight, created_at, pois(*)")
                    .eq("user_id", payload.user_id)
                    .order("created_at", desc=True)
                    .limit(200)
                    .execute()
                )
                rows = inter_res.data or []
                if rows:
                    normalized_rows = [
                        {
                            "poi_id": r.get("poi_id"),
                            "action": r.get("action"),
                            "weight": r.get("weight"),
                            "poi": enrich_poi_with_v2_metadata(r.get("pois") or {}) if r.get("pois") else None,
                        }
                        for r in rows
                    ]
                    db_prefs = compute_preferences_from_interactions(normalized_rows)
                    if db_prefs.get("interaction_count", 0) >= preferences.get("interaction_count", 0):
                        preferences = db_prefs

                client.table("profiles").update({"preferences": preferences}).eq("id", payload.user_id).execute()
            except Exception as pref_err:
                print(f"[POIs] Could not update profiles.preferences: {pref_err}")
        except Exception as db_err:
            print(f"[POIs] Supabase interaction insert fallback: {db_err}")

    return {
        "status": "success",
        "interaction": local_result["interaction"],
        "preferences": preferences,
        "persisted_to_db": persisted_to_db,
    }


@router.get("/interactions")
def list_poi_interactions(
    user_id: str = Query(..., min_length=1, description="User UUID or guest ID"),
    limit: int = Query(50, ge=1, le=200),
):
    """
    Fetch a user's recent POI interactions and aggregated preference profile.
    """
    interactions = get_local_user_interactions(user_id, limit=limit)
    preferences = get_user_preference_profile(user_id)

    client = get_supabase_client()
    source = "local"
    if client is not None and _is_valid_uuid(user_id):
        try:
            res = (
                client.table("user_poi_interactions")
                .select("id, user_id, poi_id, trip_id, action, weight, created_at, pois(id, name, category, city, tags)")
                .eq("user_id", user_id)
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
            if res.data:
                interactions = res.data
                source = "supabase"
        except Exception:
            pass

    return {
        "user_id": user_id,
        "count": len(interactions),
        "interactions": interactions,
        "preferences": preferences,
        "source": source,
    }


@router.get("/recommendations")
def get_hybrid_poi_recommendations(
    city: str = Query(..., description="2025 province name or alias (e.g. TP. Đà Nẵng, Hội An, Đà Lạt)"),
    q: Optional[str] = Query(None, description="Semantic natural language search query"),
    sub_area: Optional[str] = Query(None, description="Optional tourist sub-area"),
    user_id: Optional[str] = Query(None, description="User UUID or guest ID for feedback personalization"),
    travel_style: Optional[str] = Query(None, description="Comma-separated travel styles"),
    group_type: Optional[str] = Query("couple", description="family | couple | friends | solo"),
    budget_usd: Optional[float] = Query(120.0, ge=0),
    num_days: int = Query(2, ge=1, le=7),
    indoor_only: bool = Query(False, description="Only return indoor or weather-safe POIs"),
    max_cost_usd: Optional[float] = Query(None, ge=0),
    category: Optional[str] = Query(None, description="Category or Vietnamese alias filter"),
    exclude_ids: Optional[str] = Query(None, description="Comma-separated POI IDs to exclude"),
    use_llm_rerank: bool = Query(False, description="Enable Stage 3 Groq/OpenRouter LLM reranking"),
    limit: int = Query(15, ge=1, le=50),
):
    """
    3-Stage Hybrid Intelligent POI Recommender API:
    Stage 1 (Hard Filter + pgvector/FastEmbed/TF-IDF Semantic Retrieval)
    -> Stage 2 (5-Factor Content/Context/Feedback/Rating Scoring)
    -> Stage 3 (Optional Top-K Groq/OpenRouter Structured Rerank).
    """
    resolved = resolve_province(city)
    canonical_city = resolved["city"] if resolved else city.strip()
    effective_sub_area = sub_area or (resolved.get("sub_area") if resolved else None)

    styles = [s.strip() for s in (travel_style or "").split(",") if s.strip()]
    excl: List[int] = []
    if exclude_ids:
        for tok in exclude_ids.split(","):
            tok = tok.strip()
            if tok.isdigit():
                excl.append(int(tok))

    weather_ctx: Optional[Dict[str, Any]] = None
    try:
        weather_ctx = get_current_weather(canonical_city)
    except Exception:
        weather_ctx = None

    intent = {
        "city": canonical_city,
        "sub_area": effective_sub_area,
        "num_days": num_days,
        "budget_usd": budget_usd if budget_usd is not None else 120.0,
        "group_type": group_type or "couple",
        "travel_style": styles,
        "user_prompt": q or "",
        "summary": q or f"Gợi ý địa điểm tại {canonical_city}",
    }

    ranked = recommend_pois(
        city=canonical_city,
        intent=intent,
        user_id=user_id,
        weather_context=weather_ctx,
        query_override=q,
        sub_area=effective_sub_area,
        indoor_only=indoor_only,
        max_cost_usd=max_cost_usd,
        category_filter=category,
        exclude_ids=excl,
        top_k_rerank=min(25, max(limit, 10)),
        use_llm_rerank=use_llm_rerank,
        limit=limit,
    )

    retrieval_source = (
        ranked[0].get("score_breakdown", {}).get("retrieval_source", "none")
        if ranked
        else "none"
    )
    llm_reranked = any(bool(p.get("score_breakdown", {}).get("llm_reranked")) for p in ranked)

    return {
        "data": ranked,
        "count": len(ranked),
        "resolved_city": canonical_city,
        "resolved_sub_area": effective_sub_area,
        "query": q,
        "retrieval_source": retrieval_source,
        "llm_reranked": llm_reranked,
    }


@router.patch("/{poi_id}/location")
def update_poi_location(poi_id: int, payload: UpdateLocationRequest):
    """
    Update POI location coordinates directly from Map interaction.
    Blocks accidental overwrites when POI originates from local fallback data
    or when the target record doesn't exist / mismatches on Supabase.
    """
    if payload.data_source is not None and payload.data_source.strip().lower() != "supabase":
        raise HTTPException(
            status_code=409,
            detail="Không thể lưu tọa độ lên Supabase vì địa điểm đang đến từ dữ liệu cục bộ (local fallback).",
        )

    client = get_supabase_client()
    if client is None:
        raise HTTPException(status_code=503, detail="Cơ sở dữ liệu Supabase chưa được cấu hình.")

    try:
        existing_res = client.table("pois").select("*").eq("id", poi_id).limit(1).execute()
        existing_rows = existing_res.data or []
        if not existing_rows:
            raise HTTPException(
                status_code=404,
                detail=f"Không tìm thấy POI #{poi_id} trên Supabase để cập nhật tọa độ.",
            )

        existing_row = existing_rows[0]
        if payload.expected_name:
            norm_expected = normalize_place_text(payload.expected_name)
            norm_actual = normalize_place_text(str(existing_row.get("name") or ""))
            if norm_expected and norm_actual and norm_expected != norm_actual:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Xung đột ID cho POI #{poi_id}: bản ghi trên Supabase là "
                        f"'{existing_row.get('name')}', không khớp với '{payload.expected_name}'."
                    ),
                )

        wkt_location = f"SRID=4326;POINT({payload.longitude} {payload.latitude})"
        res = client.table("pois").update({"location": wkt_location}).eq("id", poi_id).execute()
        if not res.data:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy POI #{poi_id} trên Supabase.")

        updated_row = res.data[0]
        updated_poi = enrich_poi_with_v2_metadata(
            {
                **updated_row,
                "latitude": payload.latitude,
                "longitude": payload.longitude,
                "_data_source": "supabase",
            }
        )
        updated_poi["_data_source"] = "supabase"

        return {
            "status": "success",
            "message": f"Updated location for POI #{poi_id}",
            "latitude": payload.latitude,
            "longitude": payload.longitude,
            "updated_poi": updated_poi,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _seed_legacy_list(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    client = get_supabase_client()
    if client is None:
        raise HTTPException(status_code=503, detail="Cơ sở dữ liệu Supabase chưa được cấu hình.")

    inserted = 0
    errors = []
    existing_res = client.table("pois").select("external_id").execute()
    existing_ids = {row["external_id"] for row in (existing_res.data or []) if row.get("external_id")}

    for item in items:
        if item["external_id"] in existing_ids:
            continue
        resolved = resolve_province(item["city"])
        canonical_city = resolved["city"] if resolved else item["city"]
        wkt_location = f"SRID=4326;POINT({item['longitude']} {item['latitude']})"
        record = {
            "name": item["name"],
            "category": item["category"],
            "location": wkt_location,
            "address": item["address"],
            "city": canonical_city,
            "avg_duration_minutes": item["avg_duration_minutes"],
            "avg_cost_usd": item["avg_cost_usd"],
            "rating": item["rating"],
            "tags": item["tags"],
            "source": item["source"],
            "external_id": item["external_id"],
        }
        try:
            client.table("pois").insert(record).execute()
            inserted += 1
        except Exception as err:
            errors.append(f"{item['name']}: {str(err)}")

    return {
        "status": "success",
        "inserted": inserted,
        "total_curated": len(items),
        "errors": errors,
    }


@router.post("/seed-hoian")
def seed_hoian_pois():
    return _seed_legacy_list(CURATED_HOI_AN_POIS)


@router.post("/seed-dalat")
def seed_dalat_pois():
    return _seed_legacy_list(CURATED_DALAT_POIS)


@router.post("/seed-danang")
def seed_danang_pois():
    return _seed_legacy_list(CURATED_DANANG_POIS)


@router.post("/", status_code=201)
def create_single_poi(payload: CreatePOIRequest):
    """
    Create a single POI in Supabase PostGIS.
    """
    client = get_supabase_client()
    if client is None:
        raise HTTPException(status_code=503, detail="Cơ sở dữ liệu Supabase chưa được cấu hình.")

    resolved = resolve_province(payload.city)
    canonical_city = resolved["city"] if resolved else payload.city
    wkt_location = f"SRID=4326;POINT({payload.longitude} {payload.latitude})"
    ext_id = payload.external_id or f"manual_{normalize_place_text(canonical_city).replace(' ', '_')}_{int(payload.latitude * 10000)}"

    record = {
        "name": payload.name,
        "category": payload.category,
        "location": wkt_location,
        "address": payload.address or "",
        "city": canonical_city,
        "sub_area": payload.sub_area or (resolved.get("sub_area") if resolved else None),
        "avg_duration_minutes": payload.avg_duration_minutes,
        "avg_cost_usd": payload.avg_cost_usd,
        "rating": payload.rating,
        "tags": payload.tags,
        "indoor_outdoor": payload.indoor_outdoor,
        "best_time_slots": payload.best_time_slots,
        "is_meal_spot": payload.is_meal_spot,
        "price_tier": payload.price_tier,
        "description_vi": payload.description_vi,
        "source": payload.source,
        "external_id": ext_id,
    }

    try:
        res = client.table("pois").insert(record).execute()
        return {
            "status": "success",
            "message": f"Đã thêm POI '{payload.name}' thành công.",
            "data": res.data,
        }
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"Lỗi khi thêm POI: {str(err)}")


@router.post("/batch", status_code=201)
def create_batch_pois(pois: List[CreatePOIRequest]):
    """
    Batch insert POIs into Supabase PostGIS.
    """
    client = get_supabase_client()
    if client is None:
        raise HTTPException(status_code=503, detail="Cơ sở dữ liệu Supabase chưa được cấu hình.")

    inserted = 0
    errors = []

    for item in pois:
        resolved = resolve_province(item.city)
        canonical_city = resolved["city"] if resolved else item.city
        wkt_location = f"SRID=4326;POINT({item.longitude} {item.latitude})"
        ext_id = item.external_id or f"manual_{normalize_place_text(canonical_city).replace(' ', '_')}_{int(item.latitude * 10000)}"
        record = {
            "name": item.name,
            "category": item.category,
            "location": wkt_location,
            "address": item.address or "",
            "city": canonical_city,
            "sub_area": item.sub_area or (resolved.get("sub_area") if resolved else None),
            "avg_duration_minutes": item.avg_duration_minutes,
            "avg_cost_usd": item.avg_cost_usd,
            "rating": item.rating,
            "tags": item.tags,
            "source": item.source,
            "external_id": ext_id,
        }
        try:
            client.table("pois").insert(record).execute()
            inserted += 1
        except Exception as err:
            errors.append(f"{item.name}: {str(err)}")

    return {
        "status": "success",
        "inserted": inserted,
        "total": len(pois),
        "errors": errors,
    }
