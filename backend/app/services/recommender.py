"""
3-Stage Hybrid Intelligent Recommender for ARIA (P2).

Pipeline:
- Stage 1 — Hard Filtering & Semantic Retrieval:
    Strict province/city scoping (34 Vietnam provinces 2025), sub_area priority,
    hard `avoid` removal, hard `must_visit` tagging, optional indoor/cost/category
    filters, and semantic similarity via Supabase pgvector RPC `match_pois_semantic`
    or local FastEmbed (384-dim) / scikit-learn TF-IDF cosine fallback.
- Stage 2 — Multi-Factor Hybrid Scoring (5 transparent XAI components):
    Combines `semantic`, `content`, `context`, `feedback` (Supabase + local fallback
    with smooth cold-start decay), and `rating`. Attaches full `score_breakdown`.
- Stage 3 — Top-K LLM Structured Reranking:
    Sends Top-25 candidates to Groq LLM (OpenRouter fallback, 15s timeout) using
    `with_structured_output(ScoredPOIBatch)` to refine scores and synthesize
    personalized Vietnamese `ai_reason`. When offline/unconfigured, generates
    quantitative XAI reasons directly from `score_breakdown`.
"""

from __future__ import annotations

import json
import math
import uuid
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_groq import ChatGroq
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.geo import parse_wkb_point
from app.core.supabase import get_supabase_client
from app.data.vietnam_provinces_2025 import get_city_query_variants, normalize_place_text, resolve_province
from app.services.embedding_service import EmbeddingService, get_embedding_service
from app.services.fallback_store import (
    compute_preferences_from_interactions,
    enrich_poi_with_v2_metadata,
    get_curated_pois_for_city,
    get_local_user_preferences,
)

# ---------------------------------------------------------------------------
# Stage 3 Structured Output Schemas (Pydantic)
# ---------------------------------------------------------------------------


class ScoredPOIItem(BaseModel):
    id: int = Field(..., description="ID của địa điểm POI")
    score: float = Field(..., ge=0.0, le=10.0, description="Điểm phù hợp tinh chỉnh từ 0.0 đến 10.0")
    reason: str = Field(
        ...,
        min_length=4,
        max_length=240,
        description="Lý do gợi ý tiếng Việt cá nhân hóa ngắn gọn (1 câu, có thông tin cụ thể)",
    )


class ScoredPOIBatch(BaseModel):
    items: List[ScoredPOIItem] = Field(
        default_factory=list,
        description="Danh sách kết quả chấm điểm và giải thích cá nhân hóa cho các ứng viên POI",
    )


# ---------------------------------------------------------------------------
# Domain Taxonomies (Travel Styles, Group Types, Category Aliases)
# ---------------------------------------------------------------------------

TRAVEL_STYLE_PROFILES: Dict[str, Dict[str, Any]] = {
    "street_food": {
        "vi_label": "ẩm thực & đặc sản",
        "query_terms": "ẩm thực đường phố đặc sản địa phương quán ăn ngon nhà hàng chợ đêm",
        "categories": {"amenity=restaurant", "marketplace"},
        "tags": {"food", "street_food", "local_food", "seafood", "specialty", "culinary", "dining", "market", "night_market", "cuisine", "banh_mi", "pho", "noodle"},
    },
    "food": {
        "vi_label": "ẩm thực",
        "query_terms": "ẩm thực đặc sản quán ăn ngon nhà hàng",
        "categories": {"amenity=restaurant", "marketplace"},
        "tags": {"food", "street_food", "local_food", "seafood", "specialty", "culinary", "dining"},
    },
    "heritage": {
        "vi_label": "di sản & lịch sử",
        "query_terms": "di sản lịch sử di tích phố cổ bảo tàng chùa đền kiến trúc cổ văn hóa",
        "categories": {"historic", "museum", "temple", "craft_village"},
        "tags": {"heritage", "history", "historic", "culture", "cultural", "museum", "temple", "pagoda", "ancient", "architecture", "unesco", "craft", "traditional", "monument"},
    },
    "culture": {
        "vi_label": "văn hóa địa phương",
        "query_terms": "văn hóa truyền thống bảo tàng làng nghề di tích chùa đền",
        "categories": {"historic", "museum", "temple", "craft_village"},
        "tags": {"culture", "cultural", "heritage", "museum", "craft", "traditional", "art", "local"},
    },
    "nature": {
        "vi_label": "thiên nhiên & cảnh quan",
        "query_terms": "thiên nhiên cảnh quan núi rừng thác nước hồ sinh thái săn mây công viên",
        "categories": {"natural", "park", "beach"},
        "tags": {"nature", "mountain", "waterfall", "forest", "lake", "river", "cave", "eco", "scenic", "viewpoint", "hiking", "trekking", "park", "garden", "island", "valley"},
    },
    "beach": {
        "vi_label": "biển đảo",
        "query_terms": "bãi biển tắm biển hải đảo vịnh hoàng hôn hải sản",
        "categories": {"beach", "natural", "resort"},
        "tags": {"beach", "sea", "island", "bay", "coastal", "snorkeling", "sunset", "seafood", "ocean", "swimming"},
    },
    "cafe_chill": {
        "vi_label": "cà phê & thư giãn",
        "query_terms": "quán cà phê cafe chill không gian yên tĩnh view đẹp đồ uống",
        "categories": {"amenity=cafe", "park"},
        "tags": {"cafe", "coffee", "chill", "cozy", "quiet", "view", "rooftop", "tea", "bakery", "relax"},
    },
    "photography": {
        "vi_label": "chụp ảnh & check-in",
        "query_terms": "chụp ảnh check-in sống ảo ngắm cảnh hoàng hôn biểu tượng đẹp",
        "categories": {"tourism", "historic", "natural", "beach", "amenity=cafe"},
        "tags": {"photo", "photography", "iconic", "scenic", "viewpoint", "sunset", "architecture", "colorful", "lantern", "bridge", "instagram", "panoramic", "flower"},
    },
    "relaxation": {
        "vi_label": "nghỉ dưỡng & thư giãn",
        "query_terms": "nghỉ dưỡng thư giãn nhẹ nhàng spa resort cà phê bãi biển yên tĩnh",
        "categories": {"resort", "beach", "amenity=cafe", "park"},
        "tags": {"relax", "relaxation", "wellness", "spa", "resort", "quiet", "peaceful", "beach", "cafe", "garden", "hot_spring"},
    },
    "nightlife": {
        "vi_label": "khám phá về đêm",
        "query_terms": "chợ đêm phố đi bộ giải trí về đêm đèn lồng bar pub ăn đêm",
        "categories": {"marketplace", "entertainment", "amenity=cafe"},
        "tags": {"night_market", "nightlife", "evening", "lantern", "walking_street", "music", "bar", "entertainment", "street_food"},
    },
    "adventure": {
        "vi_label": "khám phá & mạo hiểm",
        "query_terms": "khám phá phiêu lưu trekking leo núi hang động thác nước thiên nhiên",
        "categories": {"natural", "tourism", "beach"},
        "tags": {"adventure", "trekking", "hiking", "cave", "waterfall", "mountain", "kayak", "outdoor", "extreme", "camping"},
    },
    "shopping": {
        "vi_label": "mua sắm & chợ địa phương",
        "query_terms": "chợ địa phương mua sắm đặc sản quà lưu niệm làng nghề thủ công",
        "categories": {"marketplace", "craft_village"},
        "tags": {"shopping", "market", "night_market", "souvenir", "craft", "local", "specialty", "silk", "tailor"},
    },
}

GROUP_TYPE_AFFINITY: Dict[str, Dict[str, Set[str]]] = {
    "family": {
        "boost_cats": {"park", "museum", "beach", "amenity=restaurant", "tourism", "craft_village", "resort"},
        "boost_tags": {"family", "kid_friendly", "safe", "park", "beach", "museum", "culture", "food", "garden", "resort", "indoor"},
        "penalize_tags": {"bar", "pub", "nightlife", "extreme", "trekking"},
    },
    "couple": {
        "boost_cats": {"amenity=cafe", "beach", "historic", "resort", "tourism"},
        "boost_tags": {"romantic", "sunset", "view", "cafe", "beach", "lake", "lantern", "heritage", "scenic", "evening", "cozy", "photo"},
        "penalize_tags": set(),
    },
    "friends": {
        "boost_cats": {"amenity=restaurant", "marketplace", "beach", "entertainment", "natural"},
        "boost_tags": {"street_food", "seafood", "night_market", "nightlife", "beach", "adventure", "photo", "iconic", "fun", "food", "cafe"},
        "penalize_tags": set(),
    },
    "solo": {
        "boost_cats": {"amenity=cafe", "museum", "historic", "temple", "marketplace"},
        "boost_tags": {"cafe", "museum", "heritage", "walking", "culture", "street_food", "quiet", "local", "history", "art"},
        "penalize_tags": set(),
    },
}

CATEGORY_FILTER_ALIASES: Dict[str, Dict[str, Any]] = {
    "food": {
        "categories": {"amenity=restaurant", "marketplace"},
        "tags": {"food", "street_food", "local_food", "seafood", "culinary", "dining", "specialty", "market"},
        "meal_spot": True,
    },
    "am thuc": {
        "categories": {"amenity=restaurant", "marketplace"},
        "tags": {"food", "street_food", "local_food", "seafood", "culinary", "dining", "specialty"},
        "meal_spot": True,
    },
    "restaurant": {
        "categories": {"amenity=restaurant"},
        "tags": {"food", "local_food", "seafood", "dining"},
        "meal_spot": True,
    },
    "cafe": {
        "categories": {"amenity=cafe"},
        "tags": {"cafe", "coffee", "tea", "bakery"},
        "meal_spot": False,
    },
    "heritage": {
        "categories": {"historic", "museum", "temple", "craft_village"},
        "tags": {"heritage", "history", "museum", "temple", "pagoda", "culture"},
        "meal_spot": False,
    },
    "nature": {
        "categories": {"natural", "park", "beach"},
        "tags": {"nature", "beach", "mountain", "lake", "waterfall", "park"},
        "meal_spot": False,
    },
    "nightlife": {
        "categories": {"marketplace", "entertainment"},
        "tags": {"night_market", "nightlife", "evening", "walking_street"},
        "meal_spot": False,
    },
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _clamp(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(val)))


def _is_valid_uuid(val: Optional[str]) -> bool:
    if not val:
        return False
    try:
        uuid.UUID(str(val))
        return True
    except (ValueError, TypeError):
        return False


def _matches_poi_constraint(poi: Dict[str, Any], tokens: Iterable[Any], match_tags: bool = False) -> bool:
    """Check whether a POI matches any constraint entry (by ID, external_id, name substring, or optional tag/category)."""
    poi_id_str = str(poi.get("id", ""))
    ext_id = str(poi.get("external_id") or "").strip().lower()
    name_norm = normalize_place_text(str(poi.get("name") or ""))
    cat_norm = normalize_place_text(str(poi.get("category") or ""))
    tags_norm = {normalize_place_text(str(t)) for t in (poi.get("tags") or []) if t}

    for raw in tokens or []:
        if raw is None:
            continue
        raw_str = str(raw).strip()
        if not raw_str:
            continue
        if poi_id_str and raw_str == poi_id_str:
            return True
        if ext_id and raw_str.lower() == ext_id:
            return True
        tok_norm = normalize_place_text(raw_str)
        if not tok_norm:
            continue
        if len(tok_norm) >= 2 and name_norm and (tok_norm in name_norm or name_norm in tok_norm):
            return True
        if match_tags:
            if tok_norm == cat_norm or tok_norm in tags_norm:
                return True
    return False


def _matches_category_filter(poi: Dict[str, Any], category_filter: str) -> bool:
    norm_f = normalize_place_text(category_filter)
    if not norm_f:
        return True

    alias = CATEGORY_FILTER_ALIASES.get(norm_f)
    cat_lower = str(poi.get("category") or "").strip().lower()
    tags_lower = {str(t).strip().lower() for t in (poi.get("tags") or []) if t}

    if alias:
        if alias.get("meal_spot") and poi.get("is_meal_spot"):
            return True
        if cat_lower in alias["categories"]:
            return True
        if tags_lower & alias["tags"]:
            return True
        return False

    return norm_f in normalize_place_text(cat_lower) or any(norm_f in normalize_place_text(t) for t in tags_lower)


def build_semantic_query(intent: Dict[str, Any], query_override: Optional[str] = None) -> str:
    """Construct a rich bilingual semantic search query from user prompt, styles, group & area."""
    parts: List[str] = []

    if query_override and query_override.strip():
        parts.append(query_override.strip())

    raw_prompt = (intent.get("user_prompt") or intent.get("summary") or "").strip()
    if raw_prompt and (not query_override or raw_prompt.lower() != query_override.strip().lower()):
        parts.append(raw_prompt)

    sub_area = (intent.get("sub_area") or "").strip()
    city = (intent.get("city") or "").strip()
    if sub_area:
        parts.append(f"khu vực {sub_area}")
    elif city and not query_override:
        parts.append(city)

    for style in intent.get("travel_style") or []:
        s_key = str(style).strip().lower()
        prof = TRAVEL_STYLE_PROFILES.get(s_key)
        if prof:
            parts.append(prof["query_terms"])
        elif s_key:
            parts.append(s_key.replace("_", " "))

    group_type = str(intent.get("group_type") or "").strip().lower()
    group_hints = {
        "family": "gia đình trẻ em an toàn thân thiện",
        "couple": "cặp đôi lãng mạn hoàng hôn ngắm cảnh",
        "friends": "nhóm bạn vui chơi ẩm thực đường phố check-in",
        "solo": "du lịch một mình cà phê văn hóa khám phá",
    }
    if group_type in group_hints and not query_override:
        parts.append(group_hints[group_type])

    return " ".join(p for p in parts if p).strip()


# ---------------------------------------------------------------------------
# User Preference & Feedback Loading (Supabase + Local Fallback)
# ---------------------------------------------------------------------------


def get_user_preference_profile(user_id: Optional[str]) -> Dict[str, Any]:
    """
    Load learned user preference profile from Supabase (`user_poi_interactions`
    and `profiles.preferences`) merged with the local fallback store so both
    online UUID accounts and offline/guest users receive immediate personalization.
    """
    empty_profile = compute_preferences_from_interactions([])
    if not user_id or not str(user_id).strip():
        return empty_profile

    uid = str(user_id).strip()
    local_prefs = get_local_user_preferences(uid)

    client = get_supabase_client()
    if client is None or not _is_valid_uuid(uid):
        return local_prefs

    try:
        inter_res = (
            client.table("user_poi_interactions")
            .select("poi_id, action, weight, created_at, pois(*)")
            .eq("user_id", uid)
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
            if db_prefs.get("interaction_count", 0) >= local_prefs.get("interaction_count", 0):
                return db_prefs

        prof_res = client.table("profiles").select("preferences").eq("id", uid).limit(1).execute()
        if prof_res.data and isinstance(prof_res.data[0].get("preferences"), dict):
            stored = prof_res.data[0]["preferences"]
            if stored.get("interaction_count", 0) > local_prefs.get("interaction_count", 0):
                return stored
    except Exception as exc:
        print(f"[Recommender] Supabase user preference lookup fallback for '{uid}': {exc}")

    return local_prefs


# ---------------------------------------------------------------------------
# Stage 1 — Hard Filtering & Semantic Retrieval
# ---------------------------------------------------------------------------


def _fetch_stage1_pois_from_db_or_local(
    canonical_city: str,
    sub_area: Optional[str],
    default_center: Tuple[float, float],
) -> List[Dict[str, Any]]:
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
            res = query.execute()
            for row in res.data or []:
                lat_lon = parse_wkb_point(row.get("location")) if row.get("location") else None
                lat, lon = lat_lon if lat_lon else default_center
                enriched = enrich_poi_with_v2_metadata({**row, "latitude": lat, "longitude": lon})
                enriched["_data_source"] = "supabase"
                pois.append(enriched)
        except Exception as exc:
            print(f"[Recommender] Supabase POI fetch failed for '{canonical_city}': {exc}")

    if not pois:
        pois = get_curated_pois_for_city(canonical_city, sub_area=sub_area)
    return pois


def _retrieve_semantic_scores(
    semantic_query: str,
    canonical_city: str,
    candidates: List[Dict[str, Any]],
    embedding_service: EmbeddingService,
) -> Tuple[Dict[Any, float], str]:
    """
    Attempt Supabase pgvector RPC `match_pois_semantic` when connected & FastEmbed ready;
    otherwise compute cosine similarities locally via FastEmbed or scikit-learn TF-IDF.
    Returns `(raw_similarity_by_poi_id, retrieval_source)`.
    """
    if not candidates:
        return {}, embedding_service.backend

    if not semantic_query.strip():
        return {p.get("id", idx): 0.5 for idx, p in enumerate(candidates)}, "neutral"

    # Try Supabase pgvector RPC when FastEmbed 384-dim embeddings are active
    client = get_supabase_client()
    if client is not None and embedding_service.is_fastembed_ready():
        try:
            q_vec = embedding_service.embed_query(semantic_query)
            rpc_res = client.rpc(
                "match_pois_semantic",
                {
                    "query_embedding": q_vec,
                    "target_city": canonical_city,
                    "match_count": max(60, len(candidates)),
                    "target_sub_area": None,
                },
            ).execute()
            rows = rpc_res.data or []
            if rows:
                sim_by_id: Dict[Any, float] = {}
                sim_by_ext: Dict[str, float] = {}
                for row in rows:
                    sim_val = _clamp(float(row.get("similarity", 0.5)), 0.0, 1.0)
                    if row.get("id") is not None:
                        sim_by_id[row["id"]] = sim_val
                    if row.get("external_id"):
                        sim_by_ext[str(row["external_id"])] = sim_val

                matched_scores: Dict[Any, float] = {}
                for idx, p in enumerate(candidates):
                    pid = p.get("id", idx)
                    ext = str(p.get("external_id") or "")
                    if pid in sim_by_id:
                        matched_scores[pid] = sim_by_id[pid]
                    elif ext and ext in sim_by_ext:
                        matched_scores[pid] = sim_by_ext[ext]

                if len(matched_scores) >= max(1, int(len(candidates) * 0.6)):
                    # Fill any unmapped candidates with local similarity
                    missing = [p for idx, p in enumerate(candidates) if p.get("id", idx) not in matched_scores]
                    if missing:
                        local_fill = embedding_service.compute_semantic_similarities(semantic_query, missing)
                        matched_scores.update(local_fill)
                    return matched_scores, "pgvector"
        except Exception as exc:
            print(f"[Recommender] pgvector RPC fallback to local similarity: {exc}")

    local_scores = embedding_service.compute_semantic_similarities(semantic_query, candidates)
    return local_scores, embedding_service.backend


# ---------------------------------------------------------------------------
# Stage 2 — Multi-Factor Hybrid Scoring (5 Transparent Components)
# ---------------------------------------------------------------------------


def _compute_content_score(poi: Dict[str, Any], intent: Dict[str, Any]) -> Tuple[float, List[str]]:
    """
    Score POI fit against `travel_style` (tags/category) and `budget_usd / num_days` (price_tier).
    Returns `(score in [0, 1], matched_style_labels_vi)`.
    """
    styles = [str(s).strip().lower() for s in (intent.get("travel_style") or []) if s]
    cat_lower = str(poi.get("category") or "").strip().lower()
    tags_lower = {str(t).strip().lower() for t in (poi.get("tags") or []) if t}
    desc_norm = normalize_place_text(str(poi.get("description_vi") or ""))
    is_meal = bool(poi.get("is_meal_spot"))

    matched_labels: List[str] = []
    if not styles:
        style_score = 0.55
    else:
        per_style_hits: List[float] = []
        for s in styles:
            prof = TRAVEL_STYLE_PROFILES.get(s)
            if prof:
                cat_hit = 1.0 if cat_lower in prof["categories"] else 0.0
                if s in ("street_food", "food") and is_meal:
                    cat_hit = 1.0
                tag_overlap = len(tags_lower & prof["tags"])
                tag_hit = min(1.0, tag_overlap / 2.0)
                s_val = min(1.0, 0.55 * cat_hit + 0.60 * tag_hit)
                if s_val >= 0.45:
                    matched_labels.append(prof["vi_label"])
                per_style_hits.append(s_val)
            else:
                tok = normalize_place_text(s.replace("_", " "))
                hit = 1.0 if (tok in normalize_place_text(cat_lower) or tok in desc_norm or any(tok in t for t in tags_lower)) else 0.0
                if hit > 0:
                    matched_labels.append(s)
                per_style_hits.append(hit)

        # Combine best style match (important since a POI usually specializes in 1-2 styles) with coverage
        best_match = max(per_style_hits)
        avg_match = sum(per_style_hits) / len(per_style_hits)
        style_score = _clamp(0.72 * best_match + 0.28 * avg_match)

    # Budget / price_tier alignment
    num_days = max(1, int(intent.get("num_days") or 2))
    budget_usd = float(intent.get("budget_usd") if intent.get("budget_usd") is not None else 120.0)
    budget_per_day = budget_usd / num_days if budget_usd > 0 else 80.0

    if budget_per_day <= 30.0:
        ideal_tier = 1
    elif budget_per_day <= 75.0:
        ideal_tier = 2
    elif budget_per_day <= 160.0:
        ideal_tier = 3
    else:
        ideal_tier = 4

    cost_usd = float(poi.get("avg_cost_usd") or 0.0)
    raw_tier = poi.get("price_tier")
    if raw_tier is not None:
        try:
            poi_tier = max(1, min(4, int(raw_tier)))
        except (TypeError, ValueError):
            poi_tier = 2
    else:
        poi_tier = 1 if cost_usd <= 3 else (2 if cost_usd <= 12 else (3 if cost_usd <= 28 else 4))

    if poi_tier <= ideal_tier:
        price_fit = 1.0 - 0.06 * max(0, ideal_tier - poi_tier - 1)
    else:
        price_fit = max(0.15, 1.0 - 0.30 * (poi_tier - ideal_tier))

    if budget_per_day > 0 and cost_usd > budget_per_day * 0.45:
        over_ratio = (cost_usd - budget_per_day * 0.45) / max(10.0, budget_per_day)
        price_fit = max(0.10, price_fit - min(0.45, over_ratio))

    total_content = _clamp(0.70 * style_score + 0.30 * price_fit)
    return total_content, matched_labels


def _compute_context_score(
    poi: Dict[str, Any],
    intent: Dict[str, Any],
    weather_context: Optional[Dict[str, Any]],
    target_sub_area: Optional[str],
) -> Tuple[float, Dict[str, bool]]:
    """
    Score contextual suitability: group_type, OWM weather forecast, best_time_slots/pace, and sub_area.
    """
    score = 0.55
    flags = {
        "weather_indoor_boost": False,
        "weather_outdoor_penalty": False,
        "sub_area_match": False,
        "group_match": False,
    }

    cat_lower = str(poi.get("category") or "").strip().lower()
    tags_lower = {str(t).strip().lower() for t in (poi.get("tags") or []) if t}
    io = str(poi.get("indoor_outdoor") or "both").strip().lower()
    slots = {str(s).strip().lower() for s in (poi.get("best_time_slots") or []) if s}

    # 1. Group type affinity
    group_type = str(intent.get("group_type") or "couple").strip().lower()
    g_prof = GROUP_TYPE_AFFINITY.get(group_type)
    if g_prof:
        if cat_lower in g_prof["boost_cats"] or bool(tags_lower & g_prof["boost_tags"]):
            score += 0.14
            flags["group_match"] = True
        if tags_lower & g_prof["penalize_tags"]:
            score -= 0.16

    # 2. Weather context (OWM current or 3h forecast)
    is_bad_weather = False
    if isinstance(weather_context, dict):
        if weather_context.get("is_bad_weather"):
            is_bad_weather = True
        else:
            cond = str(weather_context.get("condition") or "").lower()
            rain_prob = float(
                weather_context.get("rain_probability")
                or weather_context.get("rain_prob")
                or weather_context.get("pop")
                or 0.0
            )
            if cond in ("rain", "thunderstorm", "drizzle", "storm") or rain_prob >= 0.5:
                is_bad_weather = True

    if is_bad_weather:
        if io == "indoor":
            score += 0.26
            flags["weather_indoor_boost"] = True
        elif io == "both":
            score += 0.10
            flags["weather_indoor_boost"] = True
        elif io == "outdoor":
            score -= 0.28
            flags["weather_outdoor_penalty"] = True
    elif isinstance(weather_context, dict):
        # Pleasant weather gives mild lift to scenic outdoor/both attractions
        if io in ("outdoor", "both"):
            score += 0.06

    # 3. Best time slots & pace alignment
    pace = str(intent.get("pace") or "balanced").strip().lower()
    if len(slots) >= 2:
        score += 0.05
    if pace == "relaxed" and (cat_lower in ("amenity=cafe", "park", "resort", "beach") or "relax" in tags_lower or "quiet" in tags_lower):
        score += 0.08
    elif pace == "packed" and (cat_lower in ("historic", "tourism", "museum") or "iconic" in tags_lower):
        score += 0.06

    # 4. Requested sub_area proximity/match
    if target_sub_area:
        norm_target = normalize_place_text(target_sub_area)
        norm_poi_sub = normalize_place_text(str(poi.get("sub_area") or ""))
        if norm_target and norm_poi_sub and (norm_target in norm_poi_sub or norm_poi_sub in norm_target):
            score += 0.15
            flags["sub_area_match"] = True

    return _clamp(score), flags


def _compute_feedback_score(
    poi: Dict[str, Any],
    user_prefs: Dict[str, Any],
) -> Tuple[float, float]:
    """
    Compute personalized feedback score in [0.0, 1.0] with smooth cold-start decay.
    Returns `(feedback_score, confidence in [0.0, 1.0])`.
    """
    interaction_count = int(user_prefs.get("interaction_count") or 0)
    if interaction_count <= 0:
        return 0.5, 0.0

    # Smooth exponential cold-start confidence ramp: 0 -> 0.28 (n=1) -> 0.63 (n=3) -> 0.81 (n=5) -> 1.0
    confidence = 1.0 - math.exp(-interaction_count / 3.0)

    poi_affinities = user_prefs.get("poi_affinities") or {}
    category_scores = user_prefs.get("category_scores") or {}
    tag_scores = user_prefs.get("tag_scores") or {}
    tier_scores = user_prefs.get("price_tier_scores") or {}
    io_scores = user_prefs.get("indoor_outdoor_scores") or {}

    raw_signal = 0.0

    # Direct POI history
    pid_key = str(poi.get("id", ""))
    if pid_key in poi_affinities:
        raw_signal += 1.4 * float(poi_affinities[pid_key])

    # Category affinity
    cat = str(poi.get("category") or "").strip().lower()
    if cat and cat in category_scores:
        raw_signal += 0.9 * float(category_scores[cat])

    # Tag affinities (averaged across matched tags, amplified by match richness)
    tags = [str(t).strip().lower() for t in (poi.get("tags") or []) if t]
    if tags and tag_scores:
        matched_vals = [float(tag_scores[t]) for t in tags if t in tag_scores]
        if matched_vals:
            raw_signal += 1.1 * (sum(matched_vals) / math.sqrt(len(matched_vals)))

    # Price tier affinity
    tier = poi.get("price_tier")
    if tier is not None and str(tier) in tier_scores:
        raw_signal += 0.25 * float(tier_scores[str(tier)])

    # Indoor/outdoor preference
    io = str(poi.get("indoor_outdoor") or "").strip().lower()
    if io and io in io_scores:
        raw_signal += 0.20 * float(io_scores[io])

    # Smooth bounded projection into [0.0, 1.0], centered at 0.5
    feedback_score = 0.5 + 0.5 * confidence * math.tanh(raw_signal / 2.2)
    return _clamp(feedback_score), confidence


def _compute_rating_score(poi: Dict[str, Any]) -> float:
    rating = float(poi.get("rating") or 4.3)
    # Calibrated on typical 3.0..5.0 POI rating range for meaningful discrimination
    return _clamp((rating - 3.0) / 2.0, 0.0, 1.0)


def _compute_stage2_weights(confidence: float, is_explicit_search: bool) -> Dict[str, float]:
    """
    Adaptive cold-start weights summing strictly to 1.0.
    Shifts weight smoothly into `feedback` as user interaction confidence grows.
    """
    if is_explicit_search:
        base = {"semantic": 0.48, "content": 0.18, "context": 0.12, "feedback": 0.10, "rating": 0.12}
        target_fb = 0.10 + 0.12 * confidence
    else:
        base = {"semantic": 0.28, "content": 0.28, "context": 0.18, "feedback": 0.10, "rating": 0.16}
        target_fb = 0.10 + 0.22 * confidence

    other_base_sum = 1.0 - base["feedback"]
    other_target_sum = 1.0 - target_fb
    scale = other_target_sum / other_base_sum

    weights = {
        "semantic": base["semantic"] * scale,
        "content": base["content"] * scale,
        "context": base["context"] * scale,
        "feedback": target_fb,
        "rating": base["rating"] * scale,
    }
    return weights


def _build_quantitative_xai_reason(
    poi: Dict[str, Any],
    breakdown: Dict[str, Any],
    matched_styles: List[str],
    context_flags: Dict[str, bool],
    is_must_visit: bool,
    target_sub_area: Optional[str],
) -> str:
    """
    Synthesize a specific, quantitative Vietnamese XAI explanation directly from `score_breakdown`.
    Used whenever LLM Stage 3 is offline, skipped, or does not return a reason for a POI.
    """
    sem_pct = int(round(breakdown["semantic"] * 100))
    content_pct = int(round(breakdown["content"] * 100))
    fb_pct = int(round(breakdown["feedback"] * 100))
    fb_conf = float(breakdown.get("feedback_confidence", 0.0))
    rating = float(poi.get("rating") or 4.5)
    cost_usd = float(poi.get("avg_cost_usd") or 0.0)
    cost_str = "miễn phí" if cost_usd <= 0.01 else f"~${cost_usd:.0f}"

    if is_must_visit:
        return (
            f"Điểm bắt buộc ghé theo yêu cầu của bạn (khớp ngữ nghĩa {sem_pct}%, "
            f"đánh giá {rating:.1f}★, chi phí {cost_str})."
        )

    reasons: List[str] = []

    if fb_conf >= 0.20 and breakdown["feedback"] >= 0.60:
        reasons.append(f"khớp mạnh sở thích đã học ({fb_pct}%) từ các điểm bạn từng thích")

    if matched_styles:
        style_txt = ", ".join(matched_styles[:2])
        reasons.append(f"đúng gu {style_txt} ({content_pct}%)")

    if sem_pct >= 55:
        reasons.append(f"khớp ngữ nghĩa {sem_pct}% với yêu cầu")

    if context_flags.get("weather_indoor_boost"):
        reasons.append("không gian trong nhà an toàn khi dự báo có mưa")
    elif context_flags.get("sub_area_match") and target_sub_area:
        reasons.append(f"nằm ngay khu vực {target_sub_area}")

    if not reasons:
        reasons.append(f"độ phù hợp tổng hợp {breakdown['stage2_score']:.1f}/10 (ngữ nghĩa {sem_pct}%, nội dung {content_pct}%)")

    joined = "; ".join(reasons[:3])
    joined = joined[0].upper() + joined[1:] if joined else joined
    return f"{joined} — đánh giá {rating:.1f}★, chi phí {cost_str}."


# ---------------------------------------------------------------------------
# Stage 3 — Top-K LLM Structured Reranking (Groq + OpenRouter Fallback)
# ---------------------------------------------------------------------------


def _get_structured_reranker_llm(timeout: float = 15.0):
    """Build Groq -> OpenRouter fallback chain bound with `with_structured_output(ScoredPOIBatch)`."""
    has_fallback = bool(settings.OPENROUTER_API_KEY)
    primary = None
    if settings.GROQ_API_KEY:
        try:
            primary = ChatGroq(
                model=settings.GROQ_MODEL,
                temperature=0.15,
                api_key=settings.GROQ_API_KEY,
                timeout=timeout,
                max_retries=0 if has_fallback else 1,
            ).with_structured_output(ScoredPOIBatch)
        except Exception:
            primary = None

    fallback = None
    if settings.OPENROUTER_API_KEY:
        try:
            fallback = ChatOpenAI(
                base_url="https://openrouter.ai/api/v1",
                model=settings.OPENROUTER_MODEL,
                api_key=settings.OPENROUTER_API_KEY,
                temperature=0.15,
                timeout=timeout,
                max_retries=0,
            ).with_structured_output(ScoredPOIBatch)
        except Exception:
            fallback = None

    if primary and fallback:
        return primary.with_fallbacks([fallback])
    return primary or fallback


def _run_stage3_llm_rerank(
    top_candidates: List[Dict[str, Any]],
    intent: Dict[str, Any],
    user_prefs: Dict[str, Any],
    weather_context: Optional[Dict[str, Any]],
    timeout: float = 15.0,
) -> Dict[int, ScoredPOIItem]:
    """
    Invoke Groq/OpenRouter LLM with structured output `ScoredPOIBatch` on Top-K candidates.
    Returns `{poi_id: ScoredPOIItem}` or empty dict if offline / unconfigured / error.
    """
    if not top_candidates:
        return {}
    if not (settings.GROQ_API_KEY or settings.OPENROUTER_API_KEY):
        return {}

    llm = _get_structured_reranker_llm(timeout=timeout)
    if llm is None:
        return {}

    compact_candidates = [
        {
            "id": int(p["id"]),
            "name": p.get("name"),
            "category": p.get("category"),
            "sub_area": p.get("sub_area"),
            "indoor_outdoor": p.get("indoor_outdoor", "both"),
            "avg_cost_usd": p.get("avg_cost_usd", 0),
            "rating": p.get("rating", 4.5),
            "tags": (p.get("tags") or [])[:5],
            "stage2_score": p["score_breakdown"]["stage2_score"],
            "is_must_visit": bool(p.get("is_must_visit")),
            "breakdown": {
                k: p["score_breakdown"][k]
                for k in ("semantic", "content", "context", "feedback", "rating")
            },
        }
        for p in top_candidates
        if p.get("id") is not None
    ]

    weather_summary = "Thời tiết thuận lợi"
    if isinstance(weather_context, dict):
        weather_summary = (
            f"{weather_context.get('description', 'N/A')}, {weather_context.get('temperature_c', 27)}°C "
            f"({'mưa/thời tiết xấu' if weather_context.get('is_bad_weather') else 'thuận lợi'})"
        )

    system_msg = (
        "Bạn là chuyên gia gợi ý du lịch thông minh ARIA. "
        "Nhiệm vụ của bạn là tinh chỉnh điểm phù hợp (0.0–10.0) và viết ĐÚNG 1 câu lý do cá nhân hóa "
        "bằng tiếng Việt cho từng ứng viên POI trong danh sách Top-K, bám sát sở thích, ngân sách, "
        "nhóm khách, thời tiết và lịch sử sở thích đã học. Giữ điểm >= 9.5 cho các điểm is_must_visit=true."
    )

    user_msg = (
        f"Thông tin chuyến đi:\n"
        f"- Điểm đến: {intent.get('city', '')} (khu vực ưu tiên: {intent.get('sub_area') or 'toàn tỉnh'})\n"
        f"- Số ngày: {intent.get('num_days', 2)} ngày | Ngân sách: ${intent.get('budget_usd', 120)} | Nhóm: {intent.get('group_type', 'couple')}\n"
        f"- Phong cách: {intent.get('travel_style', [])}\n"
        f"- Thời tiết: {weather_summary}\n"
        f"- Sở thích đã học của người dùng: top_tags={user_prefs.get('top_tags', [])}, top_categories={user_prefs.get('top_categories', [])}\n"
        f"- Yêu cầu bổ sung: {intent.get('summary', '')}\n\n"
        f"Ứng viên Top-{len(compact_candidates)} (kèm điểm Stage 2):\n"
        f"{json.dumps(compact_candidates, ensure_ascii=False)}"
    )

    try:
        batch_result = llm.invoke([SystemMessage(content=system_msg), HumanMessage(content=user_msg)])
        if isinstance(batch_result, ScoredPOIBatch):
            return {int(item.id): item for item in batch_result.items}
        if isinstance(batch_result, dict) and isinstance(batch_result.get("items"), list):
            parsed = ScoredPOIBatch(**batch_result)
            return {int(item.id): item for item in parsed.items}
    except Exception as exc:
        print(f"[Recommender] Stage 3 LLM structured rerank fallback: {exc}")

    return {}


# ---------------------------------------------------------------------------
# Public 3-Stage Hybrid Recommender Entry Point
# ---------------------------------------------------------------------------


def recommend_pois(
    city: str,
    intent: Optional[Dict[str, Any]] = None,
    candidate_pois: Optional[List[Dict[str, Any]]] = None,
    user_id: Optional[str] = None,
    weather_context: Optional[Dict[str, Any]] = None,
    query_override: Optional[str] = None,
    sub_area: Optional[str] = None,
    indoor_only: bool = False,
    max_cost_usd: Optional[float] = None,
    category_filter: Optional[str] = None,
    exclude_ids: Optional[Iterable[int]] = None,
    top_k_rerank: int = 25,
    use_llm_rerank: bool = True,
    limit: Optional[int] = None,
    embedding_service: Optional[EmbeddingService] = None,
) -> List[Dict[str, Any]]:
    """
    Execute the full 3-Stage Hybrid Intelligent Recommender pipeline:
      Stage 1: Hard filtering (city/sub_area/avoid/must_visit/indoor/cost) + Semantic Retrieval
      Stage 2: 5-factor hybrid scoring (`semantic`, `content`, `context`, `feedback`, `rating`)
      Stage 3: Top-K Groq/OpenRouter structured LLM reranking with quantitative offline XAI fallback

    Returns ranked POI dicts enriched with `ai_score`, `ai_reason`, `is_must_visit`,
    and transparent `score_breakdown`.
    """
    eff_intent = dict(intent or {})
    resolved = resolve_province(city) if city else None
    canonical_city = resolved["city"] if resolved else (city or eff_intent.get("city") or "").strip()
    target_sub_area = (
        sub_area
        or eff_intent.get("sub_area")
        or (resolved.get("sub_area") if resolved else None)
    )
    default_center = (
        (float(resolved["province"]["center_lat"]), float(resolved["province"]["center_lon"]))
        if resolved
        else (16.0544, 108.2022)
    )

    eff_intent.setdefault("city", canonical_city)
    if target_sub_area:
        eff_intent["sub_area"] = target_sub_area

    # ---- Stage 1: Candidate Acquisition & Hard Filtering ----
    if candidate_pois is not None:
        raw_pool = [dict(p) for p in candidate_pois]
        if canonical_city:
            norm_city = normalize_place_text(canonical_city)
            city_scoped = [
                p for p in raw_pool
                if not p.get("city") or normalize_place_text(str(p.get("city", ""))) == norm_city
            ]
            raw_pool = city_scoped
    else:
        if not canonical_city:
            return []
        raw_pool = _fetch_stage1_pois_from_db_or_local(canonical_city, target_sub_area, default_center)

    if not raw_pool:
        return []

    exclude_set = {int(x) for x in (exclude_ids or []) if x is not None}
    avoid_list = eff_intent.get("avoid") or []
    must_visit_list = eff_intent.get("must_visit") or []

    filtered_pool: List[Dict[str, Any]] = []
    for poi in raw_pool:
        pid = poi.get("id")
        if pid is not None and int(pid) in exclude_set:
            continue

        # Hard `avoid` exclusion (strictly removed, never silently re-added)
        if avoid_list and _matches_poi_constraint(poi, avoid_list, match_tags=True):
            continue

        # Optional search filters (for /api/pois/recommendations & RAG)
        if indoor_only:
            io = str(poi.get("indoor_outdoor") or "both").strip().lower()
            if io not in ("indoor", "both"):
                continue

        if max_cost_usd is not None:
            cost = float(poi.get("avg_cost_usd") or 0.0)
            if cost > float(max_cost_usd) + 1e-6:
                continue

        if category_filter and category_filter.strip():
            if not _matches_category_filter(poi, category_filter):
                continue

        is_must = bool(must_visit_list) and _matches_poi_constraint(poi, must_visit_list, match_tags=False)
        poi_copy = dict(poi)
        poi_copy["is_must_visit"] = is_must
        filtered_pool.append(poi_copy)

    if not filtered_pool:
        return []

    # ---- Stage 1B: Semantic Retrieval (pgvector or Local FastEmbed/TF-IDF) ----
    emb_svc = embedding_service or get_embedding_service()
    semantic_query = build_semantic_query(eff_intent, query_override=query_override)
    raw_sem_scores, retrieval_source = _retrieve_semantic_scores(
        semantic_query=semantic_query,
        canonical_city=canonical_city,
        candidates=filtered_pool,
        embedding_service=emb_svc,
    )

    # Calibrate semantic scores across candidate pool for healthy contrast while preserving raw similarity
    sem_values = [raw_sem_scores.get(p.get("id", idx), 0.5) for idx, p in enumerate(filtered_pool)]
    sem_min = min(sem_values) if sem_values else 0.0
    sem_max = max(sem_values) if sem_values else 1.0
    sem_span = sem_max - sem_min

    # ---- Stage 2: Multi-Factor Hybrid Scoring ----
    user_prefs = get_user_preference_profile(user_id)
    is_explicit_search = bool(query_override and query_override.strip())

    stage2_scored: List[Dict[str, Any]] = []
    for idx, poi in enumerate(filtered_pool):
        pid = poi.get("id", idx)
        raw_sem = float(raw_sem_scores.get(pid, 0.5))
        if sem_span > 0.02:
            norm_sem = (raw_sem - sem_min) / sem_span
            s_semantic = _clamp(0.45 * raw_sem + 0.55 * norm_sem)
        else:
            s_semantic = _clamp(raw_sem)

        s_content, matched_styles = _compute_content_score(poi, eff_intent)
        s_context, ctx_flags = _compute_context_score(poi, eff_intent, weather_context, target_sub_area)
        s_feedback, fb_confidence = _compute_feedback_score(poi, user_prefs)
        s_rating = _compute_rating_score(poi)

        weights = _compute_stage2_weights(fb_confidence, is_explicit_search=is_explicit_search)

        weighted_01 = (
            weights["semantic"] * s_semantic
            + weights["content"] * s_content
            + weights["context"] * s_context
            + weights["feedback"] * s_feedback
            + weights["rating"] * s_rating
        )
        stage2_score = round(_clamp(weighted_01 * 10.0, 0.0, 10.0), 2)

        is_must = bool(poi.get("is_must_visit"))
        if is_must:
            stage2_score = round(max(9.6, min(10.0, stage2_score + 1.5)), 2)

        breakdown = {
            "semantic": round(s_semantic, 4),
            "content": round(s_content, 4),
            "context": round(s_context, 4),
            "feedback": round(s_feedback, 4),
            "rating": round(s_rating, 4),
            "raw_semantic": round(raw_sem, 4),
            "weights": {k: round(v, 4) for k, v in weights.items()},
            "stage2_score": stage2_score,
            "feedback_confidence": round(fb_confidence, 4),
            "retrieval_source": retrieval_source,
            "is_must_visit": is_must,
            "llm_reranked": False,
        }

        offline_reason = _build_quantitative_xai_reason(
            poi=poi,
            breakdown=breakdown,
            matched_styles=matched_styles,
            context_flags=ctx_flags,
            is_must_visit=is_must,
            target_sub_area=target_sub_area,
        )

        poi["ai_score"] = stage2_score
        poi["ai_reason"] = offline_reason
        poi["score_breakdown"] = breakdown
        stage2_scored.append(poi)

    # Sort descending by (is_must_visit, stage2_score, rating)
    stage2_scored.sort(
        key=lambda p: (
            1 if p.get("is_must_visit") else 0,
            float(p["ai_score"]),
            float(p.get("rating") or 0.0),
        ),
        reverse=True,
    )

    # ---- Stage 3: Top-K LLM Structured Reranking ----
    if use_llm_rerank and top_k_rerank > 0:
        top_k = stage2_scored[:top_k_rerank]
        llm_results = _run_stage3_llm_rerank(
            top_candidates=top_k,
            intent=eff_intent,
            user_prefs=user_prefs,
            weather_context=weather_context,
            timeout=15.0,
        )
        if llm_results:
            for poi in top_k:
                pid = poi.get("id")
                if pid is not None and int(pid) in llm_results:
                    item = llm_results[int(pid)]
                    s2 = float(poi["score_breakdown"]["stage2_score"])
                    blended = round(_clamp(0.60 * s2 + 0.40 * float(item.score), 0.0, 10.0), 2)
                    if poi.get("is_must_visit"):
                        blended = max(9.6, blended)
                    poi["ai_score"] = blended
                    poi["ai_reason"] = item.reason.strip()
                    poi["score_breakdown"]["llm_reranked"] = True
                    poi["score_breakdown"]["llm_score"] = round(float(item.score), 2)

            stage2_scored.sort(
                key=lambda p: (
                    1 if p.get("is_must_visit") else 0,
                    float(p["ai_score"]),
                    float(p.get("rating") or 0.0),
                ),
                reverse=True,
            )

    if limit is not None and limit > 0:
        return stage2_scored[:limit]
    return stage2_scored
