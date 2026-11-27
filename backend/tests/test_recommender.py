"""
P2 Verification Tests — 3-Stage Hybrid Intelligent Recommender:
- EmbeddingService (384-dim L2-normalized, E5 prefixes, TF-IDF cosine fallback)
- Stage 1 Hard Filtering & Semantic Retrieval
- Stage 2 Multi-Factor Scoring (semantic, content, context/weather, feedback cold-start, rating)
- Stage 3 Structured LLM Rerank (mocked) & Offline Quantitative XAI fallback
- FastAPI Endpoints: POST/GET /api/pois/interactions, GET /api/pois/recommendations, POST /api/trips/plan
"""

import math
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.services.embedding_service import (
    EMBEDDING_DIM,
    EmbeddingService,
    format_poi_passage,
    format_query_text,
)
from app.services.fallback_store import (
    DATA_DIR as FALLBACK_TRIPS_DIR,
    FALLBACK_TRIPS,
    clear_local_user_interactions,
    get_curated_pois_for_city,
    record_local_interaction,
)
from app.services.recommender import ScoredPOIItem, recommend_pois

client = TestClient(app)


def test_embedding_service_dimensions_prefixes_and_tfidf_fallback():
    svc = EmbeddingService(allow_download=False)
    svc.force_fallback("unit_test_offline")

    assert svc.backend == "tfidf_fallback"
    assert format_query_text("quán cà phê yên tĩnh").startswith("query: ")

    pois = get_curated_pois_for_city("TP. Đà Nẵng")
    assert len(pois) == 30

    passage = format_poi_passage(pois[0], use_e5_prefix=True)
    assert passage.startswith("passage: ")
    assert pois[0]["name"] in passage

    # 384-dim L2-normalized vectors
    q_vec = svc.embed_query("bảo tàng lịch sử văn hóa trong nhà")
    assert len(q_vec) == EMBEDDING_DIM
    norm = math.sqrt(sum(v * v for v in q_vec))
    assert abs(norm - 1.0) < 1e-4

    # Empty query returns zero vector safely
    assert svc.embed_query("   ") == [0.0] * EMBEDDING_DIM

    p_vecs = svc.embed_pois(pois[:5], use_cache=True)
    assert len(p_vecs) == 5
    assert all(len(v) == EMBEDDING_DIM for v in p_vecs)

    # Vietnamese semantic similarity (diacritic & non-diacritic)
    sims_cafe = svc.compute_semantic_similarities("quán cà phê chill đồ uống", pois)
    sims_beach = svc.compute_semantic_similarities("bai bien tam bien hoang hon", pois)

    top_cafe_id = max(sims_cafe, key=sims_cafe.get)
    top_beach_id = max(sims_beach, key=sims_beach.get)
    by_id = {p["id"]: p for p in pois}

    assert (
        "cafe" in str(by_id[top_cafe_id].get("category", "")).lower()
        or "cà phê" in by_id[top_cafe_id]["name"].lower()
        or "cafe" in [t.lower() for t in by_id[top_cafe_id].get("tags", [])]
    )
    assert (
        "beach" in str(by_id[top_beach_id].get("category", "")).lower()
        or "biển" in by_id[top_beach_id]["name"].lower()
        or "beach" in [t.lower() for t in by_id[top_beach_id].get("tags", [])]
    )


def test_stage1_hard_filtering_and_must_visit_constraints():
    svc = EmbeddingService(allow_download=False)
    svc.force_fallback("unit_test_offline")

    dn_pois = get_curated_pois_for_city("TP. Đà Nẵng")
    hn_pois = get_curated_pois_for_city("TP. Hà Nội")
    mixed_pool = dn_pois + hn_pois[:5]

    must_target = dn_pois[3]
    avoid_target = dn_pois[0]
    excluded_target = dn_pois[1]

    ranked = recommend_pois(
        city="TP. Đà Nẵng",
        intent={
            "travel_style": ["heritage", "street_food"],
            "must_visit": [must_target["name"]],
            "avoid": [avoid_target["name"]],
            "budget_usd": 120.0,
            "num_days": 2,
        },
        candidate_pois=mixed_pool,
        exclude_ids=[excluded_target["id"]],
        use_llm_rerank=False,
        embedding_service=svc,
    )

    returned_ids = {p["id"] for p in ranked}
    # Strict province scoping: zero Hanoi POIs
    assert all(p["city"] == "TP. Đà Nẵng" for p in ranked)
    # Hard avoid & exclude removed
    assert avoid_target["id"] not in returned_ids
    assert excluded_target["id"] not in returned_ids
    # Hard must_visit pinned at top with >= 9.6 score
    assert ranked[0]["id"] == must_target["id"]
    assert ranked[0]["is_must_visit"] is True
    assert ranked[0]["ai_score"] >= 9.6

    # indoor_only + max_cost_usd filters
    indoor_cheap = recommend_pois(
        city="TP. Đà Nẵng",
        candidate_pois=dn_pois,
        indoor_only=True,
        max_cost_usd=5.0,
        use_llm_rerank=False,
        embedding_service=svc,
    )
    assert len(indoor_cheap) > 0
    for p in indoor_cheap:
        assert str(p.get("indoor_outdoor", "both")).lower() in ("indoor", "both")
        assert float(p.get("avg_cost_usd") or 0.0) <= 5.0 + 1e-6


def test_stage2_weather_context_and_feedback_personalization():
    svc = EmbeddingService(allow_download=False)
    svc.force_fallback("unit_test_offline")

    pois = get_curated_pois_for_city("TP. Đà Nẵng")

    # 1. Weather context sensitivity: bad weather boosts indoor and penalizes outdoor
    sunny_ranked = recommend_pois(
        city="TP. Đà Nẵng",
        candidate_pois=pois,
        weather_context={"is_bad_weather": False, "condition": "Clear"},
        use_llm_rerank=False,
        embedding_service=svc,
    )
    rainy_ranked = recommend_pois(
        city="TP. Đà Nẵng",
        candidate_pois=pois,
        weather_context={"is_bad_weather": True, "condition": "Rain", "rain_probability": 0.9},
        use_llm_rerank=False,
        embedding_service=svc,
    )

    sunny_ctx = {p["id"]: p["score_breakdown"]["context"] for p in sunny_ranked}
    rainy_ctx = {p["id"]: p["score_breakdown"]["context"] for p in rainy_ranked}

    indoor_poi = next(p for p in pois if p.get("indoor_outdoor") == "indoor")
    outdoor_poi = next(p for p in pois if p.get("indoor_outdoor") == "outdoor")

    assert rainy_ctx[indoor_poi["id"]] > sunny_ctx[indoor_poi["id"]]
    assert rainy_ctx[outdoor_poi["id"]] < sunny_ctx[outdoor_poi["id"]]

    # 2. Feedback personalization with cold-start decay
    test_uid = "test-guest-feedback-p2"
    clear_local_user_interactions(test_uid)
    try:
        # Cold-start: feedback = 0.5, confidence = 0.0
        cold_ranked = recommend_pois(
            city="TP. Đà Nẵng",
            candidate_pois=pois,
            user_id=test_uid,
            use_llm_rerank=False,
            embedding_service=svc,
        )
        assert all(p["score_breakdown"]["feedback"] == 0.5 for p in cold_ranked)
        assert all(p["score_breakdown"]["feedback_confidence"] == 0.0 for p in cold_ranked)

        # User likes 3 cafes/restaurants and removes 2 outdoor nature spots
        food_cafes = [p for p in pois if p.get("category") in ("amenity=cafe", "amenity=restaurant")][:3]
        outdoors = [p for p in pois if p.get("indoor_outdoor") == "outdoor"][:2]

        for fp in food_cafes:
            record_local_interaction(test_uid, fp["id"], "liked", poi=fp)
        for op in outdoors:
            record_local_interaction(test_uid, op["id"], "removed", poi=op)

        warm_ranked = recommend_pois(
            city="TP. Đà Nẵng",
            candidate_pois=pois,
            user_id=test_uid,
            use_llm_rerank=False,
            embedding_service=svc,
        )
        warm_by_id = {p["id"]: p for p in warm_ranked}

        assert warm_by_id[food_cafes[0]["id"]]["score_breakdown"]["feedback_confidence"] > 0.7
        assert warm_by_id[food_cafes[0]["id"]]["score_breakdown"]["feedback"] > 0.65
        assert warm_by_id[outdoors[0]["id"]]["score_breakdown"]["feedback"] < 0.45
    finally:
        clear_local_user_interactions(test_uid)


def test_stage3_structured_llm_rerank_mocked_and_offline_xai():
    svc = EmbeddingService(allow_download=False)
    svc.force_fallback("unit_test_offline")
    pois = get_curated_pois_for_city("Lâm Đồng")
    target_poi = pois[4]

    mocked_llm_output = {
        int(target_poi["id"]): ScoredPOIItem(
            id=int(target_poi["id"]),
            score=9.8,
            reason="Lý do cá nhân hóa từ Groq LLM: phù hợp tuyệt đối với phong cách nghỉ dưỡng Đà Lạt.",
        )
    }

    with patch("app.services.recommender._run_stage3_llm_rerank", return_value=mocked_llm_output):
        ranked = recommend_pois(
            city="Đà Lạt",
            intent={"travel_style": ["cafe_chill", "nature"], "group_type": "couple"},
            candidate_pois=pois,
            use_llm_rerank=True,
            top_k_rerank=25,
            embedding_service=svc,
        )

    matched = next(p for p in ranked if p["id"] == target_poi["id"])
    assert matched["score_breakdown"]["llm_reranked"] is True
    assert matched["score_breakdown"]["llm_score"] == 9.8
    assert "Groq LLM" in matched["ai_reason"]

    # Non-reranked candidates still have quantitative Vietnamese XAI reason
    other = next(p for p in ranked if p["id"] != target_poi["id"])
    assert other["ai_reason"] and "★" in other["ai_reason"]


def test_api_interactions_recommendations_and_plan_integration():
    uid = "test-api-user-p2"
    clear_local_user_interactions(uid)
    pois = get_curated_pois_for_city("TP. Đà Nẵng")
    liked_poi = pois[2]
    trip_id = None

    try:
        # 1. Invalid action returns 400
        bad_res = client.post(
            "/api/pois/interactions",
            json={"user_id": uid, "poi_id": liked_poi["id"], "action": "invalid_action"},
        )
        assert bad_res.status_code == 400

        # 2. Valid POST /api/pois/interactions
        post_res = client.post(
            "/api/pois/interactions",
            json={"user_id": uid, "poi_id": liked_poi["id"], "action": "liked"},
        )
        assert post_res.status_code == 200, post_res.text
        body = post_res.json()
        assert body["status"] == "success"
        assert liked_poi["id"] in body["preferences"]["liked_poi_ids"]

        # 3. GET /api/pois/interactions
        get_res = client.get("/api/pois/interactions", params={"user_id": uid})
        assert get_res.status_code == 200
        get_body = get_res.json()
        assert get_body["count"] >= 1
        assert liked_poi["id"] in get_body["preferences"]["liked_poi_ids"]

        # 4. GET /api/pois/recommendations (semantic query + filters + feedback)
        rec_res = client.get(
            "/api/pois/recommendations",
            params={
                "city": "Hội An",
                "q": "quán ăn đặc sản trong nhà",
                "user_id": uid,
                "indoor_only": True,
                "use_llm_rerank": False,
                "limit": 8,
            },
        )
        assert rec_res.status_code == 200, rec_res.text
        rec_body = rec_res.json()
        assert rec_body["resolved_city"] == "TP. Đà Nẵng"
        assert rec_body["resolved_sub_area"] == "Hội An"
        assert 1 <= rec_body["count"] <= 8
        assert all("score_breakdown" in p and "ai_reason" in p for p in rec_body["data"])

        # 5. POST /api/trips/plan uses 3-stage recommender (score_breakdown attached)
        plan_res = client.post(
            "/api/trips/plan",
            json={
                "city": "Đà Lạt",
                "num_days": 2,
                "budget_usd": 100,
                "group_type": "couple",
                "travel_style": ["cafe_chill", "nature"],
                "user_id": uid,
                "use_llm_rerank": False,
            },
        )
        assert plan_res.status_code == 200, plan_res.text
        planned = plan_res.json()
        trip_id = planned["trip_id"]
        assert planned["city"] == "Lâm Đồng"
        assert len(planned["recommended_pois"]) > 0
        assert "score_breakdown" in planned["recommended_pois"][0]
        assert "semantic" in planned["recommended_pois"][0]["score_breakdown"]
    finally:
        clear_local_user_interactions(uid)
        if trip_id:
            FALLBACK_TRIPS.pop(trip_id, None)
            fp = FALLBACK_TRIPS_DIR / f"{trip_id}.json"
            if fp.exists():
                fp.unlink()


def test_unlike_clears_liked_poi_ids_and_rain_prob_weather_key():
    svc = EmbeddingService(allow_download=False)
    svc.force_fallback("unit_test_offline")
    pois = get_curated_pois_for_city("TP. Đà Nẵng")

    # 1. Like followed by Unlike (skipped OR removed) must clear liked_poi_ids
    uid = "test-unlike-regression-p2"
    clear_local_user_interactions(uid)
    try:
        target = pois[0]
        r1 = record_local_interaction(uid, target["id"], "liked", poi=target)
        assert target["id"] in r1["preferences"]["liked_poi_ids"]

        r2 = record_local_interaction(uid, target["id"], "skipped", poi=target)
        assert target["id"] not in r2["preferences"]["liked_poi_ids"]

        # Re-liking then removing also clears cleanly
        r3 = record_local_interaction(uid, target["id"], "liked", poi=target)
        assert target["id"] in r3["preferences"]["liked_poi_ids"]
        r4 = record_local_interaction(uid, target["id"], "removed", poi=target)
        assert target["id"] not in r4["preferences"]["liked_poi_ids"]
    finally:
        clear_local_user_interactions(uid)

    # 2. Forecast-style `rain_prob` key (without `is_bad_weather=True`) triggers indoor boost / outdoor penalty
    dry_ranked = recommend_pois(
        city="TP. Đà Nẵng",
        candidate_pois=pois,
        weather_context={"condition": "Clouds", "rain_prob": 0.10, "is_bad_weather": False},
        use_llm_rerank=False,
        embedding_service=svc,
    )
    wet_ranked = recommend_pois(
        city="TP. Đà Nẵng",
        candidate_pois=pois,
        weather_context={"condition": "Clouds", "rain_prob": 0.80, "is_bad_weather": False},
        use_llm_rerank=False,
        embedding_service=svc,
    )
    dry_ctx = {p["id"]: p["score_breakdown"]["context"] for p in dry_ranked}
    wet_ctx = {p["id"]: p["score_breakdown"]["context"] for p in wet_ranked}
    indoor_poi = next(p for p in pois if p.get("indoor_outdoor") == "indoor")
    outdoor_poi = next(p for p in pois if p.get("indoor_outdoor") == "outdoor")
    assert wet_ctx[indoor_poi["id"]] > dry_ctx[indoor_poi["id"]]
    assert wet_ctx[outdoor_poi["id"]] < dry_ctx[outdoor_poi["id"]]
