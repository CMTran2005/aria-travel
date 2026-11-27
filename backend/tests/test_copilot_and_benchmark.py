"""
Automated Unit & Integration Tests for P4 (AI Travel Copilot + RAG + Quantitative XAI)
and P5 (4-Algorithm Benchmark Engine + 3-Scenario Replanning Benchmark).
"""

import copy
import uuid
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.services.ai_agent import generate_quantitative_xai
from app.services.benchmark import (
    benchmark_greedy_vs_ortools,
    compute_total_route_metrics,
    run_comprehensive_benchmark,
)
from app.services.copilot_agent import (
    explain_pareto_tradeoffs_tool,
    get_trip_weather_forecast,
    propose_replan_tool,
    reoptimize_pareto_tool,
    run_copilot_chat,
    search_pois_rag,
    swap_or_modify_poi_tool,
)
from app.services.fallback_store import (
    FALLBACK_TRIPS,
    clear_local_copilot_messages,
    clear_local_replan_events,
    get_curated_pois_for_city,
    get_fallback_trip,
    save_fallback_trip,
)
from app.services.mo_optimizer import optimize_trip_mo_nsga2

client = TestClient(app)


def _create_isolated_local_trip(city: str = "TP. Đà Nẵng", num_days: int = 2) -> str:
    """Create a realistic local-only multi-day Pareto trip (never touches production Supabase)."""
    trip_id = f"test-copilot-{uuid.uuid4().hex[:10]}"
    pois = get_curated_pois_for_city(city)
    for p in pois:
        p["ai_score"] = round(min(10.0, float(p.get("rating") or 4.5) * 2.0), 1)
    mo_res = optimize_trip_mo_nsga2(
        candidate_pois=pois,
        num_days=num_days,
        budget_usd=140.0,
        pace="balanced",
        use_osrm=False,
        pop_size=28,
        generations=16,
        seed=42,
    )
    trip_data = {
        "id": trip_id,
        "title": f"Test Trip {city}",
        "city": city,
        "budget_usd": 140.0,
        "preferences": {
            "city": city,
            "num_days": num_days,
            "budget_usd": 140.0,
            "travel_style": ["heritage", "street_food"],
            "group_type": "couple",
            "pace": "balanced",
        },
        "pareto_solutions": mo_res["pareto_solutions"],
        "selected_solution_id": mo_res["selected_solution_id"],
        "objective_weights": mo_res["objective_weights"],
        "objective_metrics": mo_res["objective_metrics"],
        "hypervolume": mo_res["hypervolume"],
        "days": mo_res["days"],
    }
    save_fallback_trip(trip_id, trip_data)
    return trip_id


def _cleanup_isolated_trip(trip_id: str) -> None:
    from app.services.fallback_store import DATA_DIR

    FALLBACK_TRIPS.pop(trip_id, None)
    fp = DATA_DIR / f"{trip_id}.json"
    if fp.exists():
        fp.unlink()
    clear_local_copilot_messages(trip_id)
    clear_local_replan_events(trip_id)


# ---------------------------------------------------------------------------
# P4 Tests: Quantitative XAI + All 6 Copilot Tools + Human-in-the-Loop Flow
# ---------------------------------------------------------------------------


def test_quantitative_xai_replan_and_pareto():
    replan_xai = generate_quantitative_xai(
        delta_km=-2.4,
        delta_minutes=-12,
        delta_cost_usd=-5.5,
        delta_utility=1.2,
        stability_pct=85.5,
        rain_prob=0.88,
        risk_reduction_pct=72.0,
        context_type="replan",
        extra_context={"trigger_type": "weather_rain", "day_number": 1},
        use_llm=False,
    )
    assert "-2.4 km" in replan_xai["summary"]
    assert "-12 phút" in replan_xai["summary"]
    assert "85.5%" in replan_xai["summary"]
    assert "72.0%" in replan_xai["summary"]
    assert len(replan_xai["key_tradeoffs"]) >= 3

    pareto_xai = generate_quantitative_xai(
        rain_prob=0.65,
        context_type="pareto",
        extra_context={
            "hypervolume": 0.612,
            "current_solution": {
                "solution_id": "knee_balanced",
                "label": "Cân bằng tối ưu",
                "metrics": {
                    "total_pois": 8,
                    "total_distance_km": 18.5,
                    "total_travel_minutes": 48,
                    "total_cost_usd": 62.0,
                    "utility_score": 76.4,
                    "weather_risk": 0.42,
                },
            },
            "alternatives": [
                {
                    "solution_id": "min_cost",
                    "label": "Tiết kiệm tối đa",
                    "delta_km": 1.2,
                    "delta_cost_usd": 14.0,
                    "delta_utility": 6.5,
                    "delta_weather_risk": 0.05,
                }
            ],
        },
        use_llm=False,
    )
    assert "0.612" in pareto_xai["summary"]
    assert "18.5 km" in pareto_xai["summary"]
    assert "Tiết kiệm tối đa" in pareto_xai["summary"]
    assert len(pareto_xai["key_tradeoffs"]) >= 1


def test_copilot_all_six_tools_grounded_and_safe():
    trip_id = _create_isolated_local_trip("TP. Đà Nẵng", num_days=2)
    try:
        orig_trip = copy.deepcopy(get_fallback_trip(trip_id))

        # Tool 1: search_pois_rag (strict indoor_only & max_cost_usd grounding)
        rag_res = search_pois_rag(
            query="quán ăn đặc sản ngon rẻ",
            city="TP. Đà Nẵng",
            indoor_only=True,
            max_cost_usd=6.0,
            limit=5,
        )
        assert rag_res["status"] == "ok"
        assert rag_res["count"] >= 1
        for p in rag_res["pois"]:
            assert p["avg_cost_usd"] <= 6.0 + 1e-6
            assert p["indoor_outdoor"] in ("indoor", "both")
            assert p["opening_hours"] is not None
            assert len(p["description_vi"]) > 0

        # Tool 2: get_trip_weather_forecast
        w_res = get_trip_weather_forecast(trip_id, day_number=1)
        assert w_res["status"] == "ok"
        assert w_res["day_number"] == 1
        assert len(w_res["slots_3h"]) >= 1
        assert 0.0 <= w_res["max_rain_prob"] <= 1.0

        # Tool 3: propose_replan_tool (preview must NOT mutate saved trip)
        rep_res = propose_replan_tool(trip_id, trigger_type="weather_rain", day_number=1)
        assert rep_res["status"] == "preview"
        assert rep_res["proposal_id"]
        assert "delta_km" in rep_res["proposed_diff"]["diff_summary"]
        assert "stability_pct" in rep_res["proposed_diff"]["diff_summary"]
        assert get_fallback_trip(trip_id)["days"] == orig_trip["days"]

        # Tool 4: reoptimize_pareto_tool (preview)
        par_res = reoptimize_pareto_tool(trip_id, preference_focus="travel")
        assert par_res["status"] == "preview"
        assert par_res["proposal_id"]
        assert par_res["preference_focus"] == "travel"
        assert par_res["proposed_diff"]["action_type"] == "reoptimize_pareto"

        # Tool 5: swap_or_modify_poi_tool (RAG swap under 150k VND = $6, no duplicates, respects locked)
        swap_res = swap_or_modify_poi_tool(
            trip_id=trip_id,
            day_number=1,
            add_poi_query="đổi quán ăn trưa rẻ hơn",
            max_cost_usd=6.0,
        )
        assert swap_res["status"] == "preview"
        assert swap_res["proposal_id"]
        assert len(swap_res["rag_sources"]) >= 1
        added_poi = swap_res["proposed_diff"]["added_poi"]
        assert added_poi["avg_cost_usd"] <= 6.0 + 1e-6
        # Check zero duplicate POI IDs across all days in proposed itinerary
        new_ids = [
            int(it["poi_id"])
            for d in swap_res["proposed_diff"]["new_itinerary"]
            for it in d["items"]
        ]
        assert len(new_ids) == len(set(new_ids))

        # Verify frozen/locked protection when explicitly trying to swap a locked item
        locked_trip = get_fallback_trip(trip_id)
        locked_name = locked_trip["days"][0]["items"][0]["poi"]["name"]
        locked_trip["days"][0]["items"][0]["is_locked"] = True
        save_fallback_trip(trip_id, locked_trip)
        blocked = swap_or_modify_poi_tool(
            trip_id=trip_id,
            day_number=1,
            remove_poi_name=locked_name,
            add_poi_query="quán cà phê",
        )
        assert blocked["status"] == "blocked_frozen"

        # Tool 6: explain_pareto_tradeoffs_tool
        exp_res = explain_pareto_tradeoffs_tool(trip_id)
        assert exp_res["status"] == "ok"
        assert exp_res["hypervolume"] > 0
        assert len(exp_res["comparisons"]) >= 1
        assert "Pareto" in exp_res["explanation"]
    finally:
        _cleanup_isolated_trip(trip_id)


def test_copilot_api_chat_history_apply_reject_and_undo():
    trip_id = _create_isolated_local_trip("Lâm Đồng", num_days=2)
    try:
        orig_days = copy.deepcopy(get_fallback_trip(trip_id)["days"])

        # 1. Chat: Explain Pareto (read-only info)
        r_exp = client.post(
            "/api/copilot/chat",
            json={
                "trip_id": trip_id,
                "message": "Giải thích vì sao chọn lộ trình này",
                "day_number": 1,
                "use_llm": False,
            },
        )
        assert r_exp.status_code == 200
        d_exp = r_exp.json()
        assert d_exp["status"] == "info"
        assert d_exp["proposal_id"] is None
        assert any(tc["name"] == "explain_pareto_tradeoffs_tool" for tc in d_exp["tool_calls"])

        # 2. Chat: Rain replan -> Preview Action Card -> Reject
        r_rain = client.post(
            "/api/copilot/chat",
            json={
                "trip_id": trip_id,
                "message": "Trời mưa rồi, đổi điểm ngoài trời giúp mình",
                "day_number": 1,
                "use_llm": False,
            },
        )
        assert r_rain.status_code == 200
        d_rain = r_rain.json()
        assert d_rain["status"] == "pending"
        rain_pid = d_rain["proposal_id"]
        assert rain_pid
        assert d_rain["proposed_diff"]["diff_summary"]["stability_pct"] >= 0

        r_rej = client.post(f"/api/copilot/reject/{rain_pid}")
        assert r_rej.status_code == 200
        assert r_rej.json()["status"] == "rejected"
        # Trip must remain unchanged after reject
        assert get_fallback_trip(trip_id)["days"] == orig_days

        # 3. Chat: Swap lunch cheaper < 150k -> Preview Action Card -> Apply -> Undo
        r_swap = client.post(
            "/api/copilot/chat",
            json={
                "trip_id": trip_id,
                "message": "Đổi quán ăn trưa rẻ hơn dưới 150k",
                "day_number": 1,
                "use_llm": False,
            },
        )
        assert r_swap.status_code == 200
        d_swap = r_swap.json()
        assert d_swap["status"] == "pending"
        swap_pid = d_swap["proposal_id"]
        assert swap_pid
        assert len(d_swap["rag_sources"]) >= 1

        r_app = client.post(f"/api/copilot/apply/{swap_pid}")
        assert r_app.status_code == 200
        d_app = r_app.json()
        assert d_app["status"] == "applied"
        assert d_app["can_undo"] is True

        # Double-apply must fail cleanly with 404
        r_app2 = client.post(f"/api/copilot/apply/{swap_pid}")
        assert r_app2.status_code == 404

        # Undo via P3 endpoint must restore original itinerary
        r_undo = client.post(f"/api/trips/{trip_id}/replan/undo")
        assert r_undo.status_code == 200
        assert r_undo.json()["status"] == "undone"
        restored_ids = [
            it["poi_id"] for d in get_fallback_trip(trip_id)["days"] for it in d["items"]
        ]
        orig_ids = [it["poi_id"] for d in orig_days for it in d["items"]]
        assert restored_ids == orig_ids

        # 4. History endpoint returns persisted messages with updated statuses
        r_hist = client.get(f"/api/copilot/history/{trip_id}")
        assert r_hist.status_code == 200
        hist = r_hist.json()["messages"]
        assert len(hist) >= 6
        statuses = {m.get("proposal_id"): m.get("status") for m in hist if m.get("proposal_id")}
        assert statuses.get(rain_pid) == "rejected"
        assert statuses.get(swap_pid) == "applied"

        # 5. Edge cases: unknown trip & unknown proposal
        assert client.post("/api/copilot/chat", json={"trip_id": "non-existent-trip-xyz", "message": "hello", "use_llm": False}).status_code == 404
        assert client.post("/api/copilot/reject/non-existent-proposal").status_code == 404
    finally:
        _cleanup_isolated_trip(trip_id)


def test_copilot_langchain_tool_calling_loop_mocked():
    """Verify the real LangChain `llm.bind_tools(...)` tool-execution loop works end-to-end."""
    trip_id = _create_isolated_local_trip("TP. Hà Nội", num_days=2)
    try:
        first_msg = MagicMock()
        first_msg.tool_calls = [
            {
                "id": "call_mock_1",
                "name": "explain_pareto_tradeoffs_tool",
                "args": {},
            }
        ]
        first_msg.content = ""

        second_msg = MagicMock()
        second_msg.tool_calls = []
        second_msg.content = "Dựa trên kết quả tool XAI Biên Pareto, lộ trình hiện tại cân bằng tối ưu giữa trải nghiệm và quãng đường."

        mock_bound = MagicMock()
        mock_bound.invoke.side_effect = [first_msg, second_msg]

        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = mock_bound

        with patch("app.services.copilot_agent.get_llm", return_value=mock_llm):
            res = run_copilot_chat(
                trip_id=trip_id,
                message="Giải thích phương án Pareto giúp mình",
                day_number=1,
                use_llm=True,
            )

        assert mock_llm.bind_tools.called
        assert len(res["tool_calls"]) == 1
        assert res["tool_calls"][0]["name"] == "explain_pareto_tradeoffs_tool"
        assert "Pareto" in res["assistant_message"]
    finally:
        _cleanup_isolated_trip(trip_id)


# ---------------------------------------------------------------------------
# P5 Tests: Fixed Depot Metrics + 4-Algorithm Benchmark + Replanning Benchmark
# ---------------------------------------------------------------------------


def test_fixed_day2_depot_distance_and_legacy_benchmark():
    pois = get_curated_pois_for_city("TP. Đà Nẵng")[:14]
    for p in pois:
        p["ai_score"] = round(min(10.0, float(p.get("rating") or 4.5) * 2.0), 1)

    # Pure open-path metrics without depot teleport
    sample_items = [
        {"poi": pois[0], "planned_start": "08:30", "travel_time_to_prev_minutes": 0},
        {"poi": pois[1], "planned_start": "10:00", "travel_time_to_prev_minutes": 12},
    ]
    d_open, t_open = compute_total_route_metrics(sample_items, start_pos=None)
    assert d_open >= 0.0
    assert t_open == 12

    legacy = benchmark_greedy_vs_ortools(pois, num_days=2, city_center=(16.0544, 108.2022))
    assert legacy["greedy_baseline"]["pois_visited"] > 0
    assert legacy["ortools_optimization"]["pois_visited"] > 0
    assert legacy["greedy_baseline"]["total_distance_km"] >= 0
    assert legacy["ortools_optimization"]["total_distance_km"] >= 0


def test_benchmark_api_four_algorithms_hypervolume_and_replanning():
    res = client.post(
        "/api/benchmark/run",
        json={
            "city": "TP. Đà Nẵng",
            "num_days": 3,
            "budget_usd": 150.0,
            "pace": "balanced",
            "use_osrm": False,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok"
    assert data["config"]["city"] == "TP. Đà Nẵng"
    assert data["config"]["num_days"] == 3

    algos = data["algorithms"]
    assert len(algos) == 4
    algo_map = {a["algorithm_id"]: a for a in algos}
    assert set(algo_map.keys()) == {
        "greedy_nn",
        "ortools_tsptw",
        "weighted_sum_ortools",
        "hybrid_nsga2",
    }

    for a in algos:
        assert a["hypervolume"] > 0.0
        assert a["pareto_size"] >= 1
        assert a["utility_diversity"] > 0.0
        assert a["total_distance_km"] >= 0.0
        assert a["total_cost_usd"] >= 0.0
        assert isinstance(a["budget_feasible"], bool)
        assert a["time_window_feasible_pct"] >= 90.0
        assert a["runtime_ms"] > 0.0
        assert len(a["pareto_points"]) >= 1

    # Hybrid NSGA-II must generate a multi-point Pareto front with strong Hypervolume
    nsga = algo_map["hybrid_nsga2"]
    greedy = algo_map["greedy_nn"]
    assert nsga["pareto_size"] >= 2
    assert nsga["hypervolume"] >= greedy["hypervolume"]
    assert len(data["pareto_scatter"]) >= 4

    # 3-Scenario Replanning Benchmark
    rep_bench = data["replanning_benchmark"]
    assert len(rep_bench) == 3
    scen_ids = {r["scenario_id"] for r in rep_bench}
    assert scen_ids == {"rain_forecast", "poi_closed", "traffic_delay_45m"}
    for sc in rep_bench:
        assert sc["replan_latency_ms"] >= 0.0
        assert 0.0 <= sc["stability_pct"] <= 100.0
        assert isinstance(sc["risk_reduction_pct"], float)
        assert len(sc["xai_explanation"]) > 10

    # Markdown report ready for thesis export
    md = data["markdown_report"]
    assert "Hybrid NSGA-II" in md
    assert "Hypervolume (HV)" in md
    assert "Dự báo Mưa lớn" in md


def test_benchmark_merged_province_and_validation_edge_cases():
    # Alias resolution: "Đà Lạt" -> "Lâm Đồng"
    res = run_comprehensive_benchmark(city="Đà Lạt", num_days=2, budget_usd=120.0, use_osrm=False)
    assert res["config"]["city"] == "Lâm Đồng"
    assert len(res["algorithms"]) == 4
    assert res["algorithms"][3]["hypervolume"] > 0

    # Unknown province -> 400
    bad_city = client.post("/api/benchmark/run", json={"city": "Atlantis XYZ", "num_days": 3, "budget_usd": 100})
    assert bad_city.status_code == 400

    # Out-of-range num_days -> 422
    bad_days = client.post("/api/benchmark/run", json={"city": "TP. Đà Nẵng", "num_days": 9, "budget_usd": 100})
    assert bad_days.status_code == 422


def test_reoptimize_pareto_preserves_visited_and_locked_items_and_disk_proposal():
    """Regression: reoptimize_pareto_tool must NEVER overwrite visited/locked items and proposals survive cache clear."""
    from app.services.fallback_store import (
        PENDING_REPLAN_PROPOSALS,
        delete_replan_proposal,
        get_replan_proposal,
    )

    trip_id = _create_isolated_local_trip("TP. Đà Nẵng", num_days=2)
    try:
        trip = get_fallback_trip(trip_id)
        assert len(trip["days"][0]["items"]) >= 2
        trip["days"][0]["items"][0]["status"] = "visited"
        trip["days"][0]["items"][1]["is_locked"] = True
        visited_id = int(trip["days"][0]["items"][0]["poi_id"])
        locked_id = int(trip["days"][0]["items"][1]["poi_id"])
        save_fallback_trip(trip_id, trip)

        res = reoptimize_pareto_tool(trip_id, preference_focus="travel")
        assert res["status"] == "preview"
        new_days = res["proposed_diff"]["new_itinerary"]
        d1_ids = [int(it["poi_id"]) for it in new_days[0]["items"]]
        all_ids = [int(it["poi_id"]) for d in new_days for it in d["items"]]

        assert visited_id in d1_ids
        assert locked_id in d1_ids
        assert len(all_ids) == len(set(all_ids))
        assert res["proposed_diff"]["diff_summary"]["frozen_count"] == 2

        # Proposal must survive in-memory cache eviction (disk persistence)
        pid = res["proposal_id"]
        PENDING_REPLAN_PROPOSALS.pop(pid, None)
        reloaded = get_replan_proposal(pid)
        assert reloaded is not None
        assert reloaded["proposal_id"] == pid
        delete_replan_proposal(pid)
        assert get_replan_proposal(pid) is None
    finally:
        _cleanup_isolated_trip(trip_id)


def test_swap_proximity_and_vietnamese_comma_formatting():
    """Regression: lunch swap stays near day cluster (no 25km cross-city jump) and XAI preserves Vietnamese commas."""
    from app.services.fallback_store import delete_replan_proposal

    trip_id = _create_isolated_local_trip("TP. Đà Nẵng", num_days=2)
    try:
        swap_res = swap_or_modify_poi_tool(
            trip_id=trip_id,
            day_number=1,
            add_poi_query="Đổi quán ăn trưa rẻ hơn dưới 150k",
            max_cost_usd=6.0,
        )
        assert swap_res["status"] == "preview"
        # Must NOT introduce a huge cross-province detour (> 12 km)
        assert swap_res["proposed_diff"]["diff_summary"]["delta_km"] < 12.0
        # Punctuation check: comma after VND price must NOT be turned into a period
        assert "đ, ★" in swap_res["explanation"]
        assert "đ. ★" not in swap_res["explanation"]
        delete_replan_proposal(swap_res["proposal_id"])

        exp_res = explain_pareto_tradeoffs_tool(trip_id)
        assert "điểm dừng, tổng quãng đường" in exp_res["explanation"]
        assert "điểm dừng. tổng quãng đường" not in exp_res["explanation"]
    finally:
        _cleanup_isolated_trip(trip_id)


def test_benchmark_full_pareto_front_hv_beats_baselines_across_paces():
    """Regression: Hybrid NSGA-II HV is computed over its full non-dominated front and respects pace fairly."""
    res = run_comprehensive_benchmark(
        city="TP. Hà Nội",
        num_days=2,
        budget_usd=80.0,
        pace="relaxed",
        use_osrm=False,
    )
    algo_map = {a["algorithm_id"]: a for a in res["algorithms"]}
    nsga = algo_map["hybrid_nsga2"]
    greedy = algo_map["greedy_nn"]
    ortools = algo_map["ortools_tsptw"]
    assert nsga["pareto_size"] >= 5
    assert len(nsga["pareto_points"]) >= 5
    assert nsga["hypervolume"] >= greedy["hypervolume"]
    assert nsga["hypervolume"] >= ortools["hypervolume"]
