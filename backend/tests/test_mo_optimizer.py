"""
P1 Verification Tests — Multi-Objective Optimization (MO-TOPTW / Hybrid NSGA-II),
Capacity-Balanced Clustering, Fixed Open-Path OR-Tools TSPTW & Pareto API Endpoints.
"""

import time

from fastapi.testclient import TestClient

from app.main import app
from app.services.clusterer import cluster_pois_by_day
from app.services.fallback_store import (
    DATA_DIR as FALLBACK_TRIPS_DIR,
    FALLBACK_TRIPS,
    get_curated_pois_for_city,
)
from app.services.mo_optimizer import (
    DINNER_END,
    DINNER_START,
    LUNCH_END,
    LUNCH_START,
    _is_evening_only,
    _is_meal_poi,
    compute_hypervolume_4d,
    optimize_trip_mo_nsga2,
    select_by_weights,
)
from app.services.optimizer import (
    get_poi_open_close_minutes,
    parse_time_to_minutes,
    schedule_multi_day_trip,
    solve_day_tsptw_ortools,
)

client = TestClient(app)


def _assert_all_hard_constraints(
    pareto_solutions,
    day_start: int = 480,
    day_end: int = 1320,
    avoid_ids=None,
    must_visit_ids=None,
):
    avoid_ids = set(avoid_ids or [])
    must_visit_ids = set(must_visit_ids or [])

    for sol in pareto_solutions:
        sid = sol["solution_id"]
        seen_across_days = set()

        for day in sol["days"]:
            prev_was_meal = False
            prev_end = day_start
            lunch_meals = 0
            dinner_meals = 0

            for it in day["items"]:
                poi = it["poi"]
                pid = it["poi_id"]

                # 1. Zero cross-day duplicate POIs
                assert pid not in seen_across_days, f"[{sid}] Duplicate POI {pid} across days"
                seen_across_days.add(pid)

                # 2. Hard avoid exclusion
                assert pid not in avoid_ids, f"[{sid}] Avoided POI {pid} ({poi['name']}) leaked into solution"

                # 3. Arrival & Departure Time Windows
                start_m = parse_time_to_minutes(it["planned_start"])
                end_m = parse_time_to_minutes(it["planned_end"])
                dur_m = max(15, int(poi.get("avg_duration_minutes") or 60))
                open_m, close_m = get_poi_open_close_minutes(poi, day_start, day_end)

                assert end_m - start_m == dur_m, (
                    f"[{sid}] Duration mismatch for {poi['name']}: {start_m}..{end_m} vs {dur_m}"
                )
                assert start_m >= open_m and start_m >= day_start, (
                    f"[{sid}] Arrival violation for {poi['name']}: start={it['planned_start']} < open={open_m}"
                )
                assert end_m <= close_m and end_m <= day_end, (
                    f"[{sid}] Departure violation for {poi['name']}: end={it['planned_end']} > close={close_m}"
                )
                assert start_m >= prev_end, (
                    f"[{sid}] Overlapping schedule in day {day['day_number']}: {start_m} < prev_end {prev_end}"
                )
                prev_end = end_m

                # 4. Evening-only (Chợ đêm) NEVER scheduled in morning/noon
                if _is_evening_only(poi, day_start, day_end):
                    assert start_m >= 1020, (
                        f"[{sid}] Evening-only POI '{poi['name']}' scheduled too early at {it['planned_start']}"
                    )

                # 5. Meal slot constraints: NO 2 consecutive meal spots, max 1 lunch & max 1 dinner
                curr_is_meal = _is_meal_poi(poi)
                if curr_is_meal:
                    assert not prev_was_meal, (
                        f"[{sid}] Two consecutive meal spots scheduled in day {day['day_number']}: {poi['name']}"
                    )
                    if LUNCH_START <= start_m <= LUNCH_END:
                        lunch_meals += 1
                    if DINNER_START <= start_m <= DINNER_END:
                        dinner_meals += 1
                prev_was_meal = curr_is_meal

            assert lunch_meals <= 1, f"[{sid}] Multiple lunch meal spots ({lunch_meals}) in day {day['day_number']}"
            assert dinner_meals <= 1, f"[{sid}] Multiple dinner meal spots ({dinner_meals}) in day {day['day_number']}"

        # 6. Hard must_visit inclusion
        for m_id in must_visit_ids:
            assert m_id in seen_across_days, f"[{sid}] Hard must_visit POI {m_id} missing from solution"


def test_capacity_balanced_clustering():
    pois = get_curated_pois_for_city("TP. Đà Nẵng")
    assert len(pois) == 30

    for num_days in (1, 2, 3, 5, 7):
        clusters = cluster_pois_by_day(pois, num_days)
        assert len(clusters) == num_days
        sizes = [len(clusters[d]) for d in range(num_days)]
        assert sum(sizes) == 30
        assert max(sizes) - min(sizes) <= 1, f"Imbalanced clusters for {num_days} days: {sizes}"

        # No duplicate POI across clusters
        all_ids = [p["id"] for d in range(num_days) for p in clusters[d]]
        assert len(all_ids) == len(set(all_ids))

    # Edge cases: empty, fewer POIs than days, identical coordinates
    assert cluster_pois_by_day([], 3) == {0: [], 1: [], 2: []}
    few = cluster_pois_by_day(pois[:2], 4)
    assert sum(len(v) for v in few.values()) == 2
    same_coord = [{**p, "latitude": 16.05, "longitude": 108.20} for p in pois[:6]]
    same_clusters = cluster_pois_by_day(same_coord, 3)
    assert [len(same_clusters[d]) for d in range(3)] == [2, 2, 2]


def test_ortools_open_path_departure_tw_fast_and_no_duplicates():
    # Synthetic tight-window POIs + one impossible POI (window shorter than duration)
    tight_pois = [
        {
            "id": 101,
            "name": "Early Window Spot",
            "category": "historic",
            "latitude": 16.0544,
            "longitude": 108.2022,
            "avg_duration_minutes": 90,
            "opening_hours": {"Mon": ["08:00", "10:00"]},
            "rating": 4.8,
        },
        {
            "id": 102,
            "name": "Midday Museum",
            "category": "tourism",
            "latitude": 16.0600,
            "longitude": 108.2100,
            "avg_duration_minutes": 60,
            "opening_hours": {"Mon": ["10:00", "16:00"]},
            "rating": 4.7,
        },
        {
            "id": 103,
            "name": "Evening Night Market",
            "category": "amenity=marketplace",
            "latitude": 16.0620,
            "longitude": 108.2200,
            "avg_duration_minutes": 90,
            "opening_hours": {"Mon": ["17:30", "22:30"]},
            "best_time_slots": ["evening"],
            "rating": 4.9,
        },
        {
            "id": 104,
            "name": "Impossible Narrow Window",
            "category": "leisure",
            "latitude": 16.0550,
            "longitude": 108.2050,
            "avg_duration_minutes": 120,
            "opening_hours": {"Mon": ["09:00", "10:00"]},  # 60m window < 120m duration
            "rating": 4.5,
        },
    ]

    t0 = time.perf_counter()
    items = solve_day_tsptw_ortools(
        pois=tight_pois,
        start_pos=(16.0544, 108.2022),
        day_start_minutes=480,
        day_end_minutes=1320,
        time_limit_seconds=1,
        use_osrm=False,
    )
    elapsed = time.perf_counter() - t0

    assert items is not None
    assert elapsed < 2.0, f"OR-Tools burned too much time: {elapsed:.2f}s"
    ids = [it["poi_id"] for it in items]
    assert 104 not in ids  # Impossible POI safely filtered out
    assert set(ids) == {101, 102, 103}

    # Verify strict arrival + departure time windows on every returned item
    for it in items:
        p = it["poi"]
        st = parse_time_to_minutes(it["planned_start"])
        en = parse_time_to_minutes(it["planned_end"])
        op, cl = get_poi_open_close_minutes(p, 480, 1320)
        assert st >= op, f"{p['name']} arrived before open"
        assert en <= cl and en <= 1320, f"{p['name']} departed after close"

    # Multi-day test with scarce POIs (4 POIs across 3 days) -> ZERO cross-day duplicates!
    dn_pois = get_curated_pois_for_city("TP. Đà Nẵng")[:4]
    days = schedule_multi_day_trip(dn_pois, num_days=3, city_center=(16.0544, 108.2022))
    scheduled_ids = [it["poi_id"] for d in days for it in d["items"]]
    assert len(scheduled_ids) == len(set(scheduled_ids)), f"Duplicate POIs found: {scheduled_ids}"


def test_mo_nsga2_hard_constraints_and_pareto_quality():
    for city_name in ("TP. Đà Nẵng", "TP. Hà Nội", "Lâm Đồng"):
        pois = get_curated_pois_for_city(city_name)
        res = optimize_trip_mo_nsga2(
            candidate_pois=pois,
            num_days=3,
            budget_usd=100.0,
            pace="balanced",
            use_osrm=False,
        )
        assert res["hypervolume"] > 0.0, f"Hypervolume should be > 0 for {city_name}"
        assert 3 <= len(res["pareto_solutions"]) <= 5, (
            f"Expected 3-5 Pareto representatives for {city_name}, got {len(res['pareto_solutions'])}"
        )
        assert res["selected_solution_id"] == "knee_balanced"
        _assert_all_hard_constraints(res["pareto_solutions"])


def test_mo_nsga2_hard_must_visit_avoid_and_night_market():
    pois = get_curated_pois_for_city("TP. Đà Nẵng")
    night_market = next(p for p in pois if "chợ đêm" in p["name"].lower())
    daytime_landmark = next(p for p in pois if not _is_evening_only(p) and not _is_meal_poi(p))
    avoid_poi = next(p for p in pois if p["id"] not in (night_market["id"], daytime_landmark["id"]))

    res = optimize_trip_mo_nsga2(
        candidate_pois=pois,
        num_days=3,
        budget_usd=110.0,
        must_visit=[night_market["name"], daytime_landmark["name"]],
        avoid=[avoid_poi["name"]],
        use_osrm=False,
    )

    assert res["hypervolume"] > 0.0
    _assert_all_hard_constraints(
        res["pareto_solutions"],
        avoid_ids=[avoid_poi["id"]],
        must_visit_ids=[night_market["id"], daytime_landmark["id"]],
    )


def test_mo_nsga2_weights_topsis_and_weather_sensitivity():
    pois = get_curated_pois_for_city("TP. Đà Nẵng")
    res = optimize_trip_mo_nsga2(
        candidate_pois=pois,
        num_days=3,
        budget_usd=100.0,
        weather_forecast={"is_bad_weather": True, "rain_prob": 0.9, "condition": "Rain"},
        use_osrm=False,
    )
    sols = res["pareto_solutions"]
    assert len(sols) >= 3

    # Extreme weight vectors should pick matching Pareto solutions via TOPSIS
    pick_exp = select_by_weights(sols, {"experience": 1.0, "travel": 0.0, "cost": 0.0, "comfort": 0.0})
    pick_cost = select_by_weights(sols, {"experience": 0.0, "travel": 0.0, "cost": 1.0, "comfort": 0.0})
    pick_travel = select_by_weights(sols, {"experience": 0.0, "travel": 1.0, "cost": 0.0, "comfort": 0.0})
    pick_comfort = select_by_weights(sols, {"experience": 0.0, "travel": 0.0, "cost": 0.0, "comfort": 1.0})

    assert pick_exp is not None and pick_cost is not None and pick_travel is not None and pick_comfort is not None
    assert pick_exp["metrics"]["utility_score"] >= pick_cost["metrics"]["utility_score"]
    assert pick_cost["metrics"]["total_cost_usd"] <= pick_exp["metrics"]["total_cost_usd"]
    assert pick_travel["metrics"]["total_distance_km"] <= pick_exp["metrics"]["total_distance_km"]

    # Weather-safe preference under heavy rain should not exceed max_experience weather risk
    assert pick_comfort["metrics"]["weather_risk"] <= pick_exp["metrics"]["weather_risk"]


def test_mo_nsga2_edge_cases_and_exact_hypervolume():
    # 1. Exact 4D Hypervolume on known unit hypercube corners
    hv_single = compute_hypervolume_4d([(0.0, 0.0, 0.0, 0.0)])
    assert 0.0 < hv_single <= 1.0

    hv_two = compute_hypervolume_4d([(0.0, 1.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0)])
    assert 0.0 < hv_two <= 1.0
    assert compute_hypervolume_4d([]) == 0.0

    # 2. Empty POI list
    empty_res = optimize_trip_mo_nsga2([], num_days=2, use_osrm=False)
    assert empty_res["hypervolume"] == 0.0
    assert len(empty_res["days"]) == 2
    assert all(len(d["items"]) == 0 for d in empty_res["days"])

    # 3. Single POI across 3 days (no crash, no duplicate)
    one_poi = get_curated_pois_for_city("TP. Hà Nội")[:1]
    single_res = optimize_trip_mo_nsga2(one_poi, num_days=3, use_osrm=False)
    assert len(single_res["days"]) == 3
    total_items = sum(len(d["items"]) for d in single_res["days"])
    assert total_items == 1


def test_api_plan_pareto_and_select_pareto_persistence():
    plan_res = client.post(
        "/api/trips/plan",
        json={
            "city": "TP. Đà Nẵng",
            "num_days": 3,
            "budget_vnd": 6_000_000,
            "group_type": "couple",
            "travel_style": ["heritage", "street_food"],
            "pace": "balanced",
        },
    )
    assert plan_res.status_code == 200, plan_res.text
    planned = plan_res.json()
    trip_id = planned["trip_id"]
    try:
        assert trip_id is not None
        assert planned["hypervolume"] > 0.0
        assert 3 <= len(planned["pareto_solutions"]) <= 5
        assert planned["selected_solution_id"] == "knee_balanced"
        assert "utility_score" in planned["objective_metrics"]
        _assert_all_hard_constraints(planned["pareto_solutions"])

        # Pick an alternative Pareto solution by explicit solution_id
        alt_sol = next(
            s for s in planned["pareto_solutions"]
            if s["solution_id"] != planned["selected_solution_id"]
        )
        sel_res = client.post(
            f"/api/trips/{trip_id}/select-pareto",
            json={"solution_id": alt_sol["solution_id"]},
        )
        assert sel_res.status_code == 200, sel_res.text
        sel_body = sel_res.json()
        assert sel_body["selected_solution_id"] == alt_sol["solution_id"]
        assert len(sel_body["days"]) == 3

        # Reload via GET /api/trips/{trip_id} and verify persistence
        reloaded = client.get(f"/api/trips/{trip_id}")
        assert reloaded.status_code == 200
        reloaded_json = reloaded.json()
        assert reloaded_json["selected_solution_id"] == alt_sol["solution_id"]
        expected_first_poi = alt_sol["days"][0]["items"][0]["poi_id"]
        assert reloaded_json["days"][0]["items"][0]["poi_id"] == expected_first_poi

        # Switch using priority weights (TOPSIS)
        w_res = client.post(
            f"/api/trips/{trip_id}/select-pareto",
            json={
                "weights": {
                    "experience": 0.05,
                    "travel": 0.10,
                    "cost": 0.80,
                    "comfort": 0.05,
                }
            },
        )
        assert w_res.status_code == 200, w_res.text
        w_body = w_res.json()
        assert w_body["objective_weights"]["cost"] >= 0.75

        reloaded_w = client.get(f"/api/trips/{trip_id}").json()
        assert reloaded_w["selected_solution_id"] == w_body["selected_solution_id"]
        assert reloaded_w["objective_weights"]["cost"] >= 0.75

        # Error paths
        assert client.post(f"/api/trips/{trip_id}/select-pareto", json={}).status_code == 400
        assert client.post(
            f"/api/trips/{trip_id}/select-pareto",
            json={"solution_id": "nonexistent_plan"},
        ).status_code == 404
        assert client.post(
            "/api/trips/nonexistent-trip-id/select-pareto",
            json={"solution_id": "knee_balanced"},
        ).status_code == 404
    finally:
        if trip_id:
            FALLBACK_TRIPS.pop(trip_id, None)
            trip_file = FALLBACK_TRIPS_DIR / f"{trip_id}.json"
            if trip_file.exists():
                trip_file.unlink()


def test_mo_nsga2_tight_must_visit_and_avoid_conflict_and_topsis_scale():
    # 1. Tight overlapping morning/afternoon must_visit POIs on 1-day relaxed trip
    synth = [
        {
            "id": 1, "name": "Must Morning 1", "category": "museum",
            "latitude": 16.05, "longitude": 108.20, "avg_duration_minutes": 90,
            "opening_hours": {"Mon": ["08:00", "10:30"]}, "avg_cost_usd": 5, "rating": 4.8,
        },
        {
            "id": 2, "name": "Must Morning 2", "category": "historic",
            "latitude": 16.06, "longitude": 108.21, "avg_duration_minutes": 60,
            "opening_hours": {"Mon": ["09:30", "11:30"]}, "avg_cost_usd": 5, "rating": 4.8,
        },
        {
            "id": 3, "name": "Must Afternoon", "category": "park",
            "latitude": 16.07, "longitude": 108.22, "avg_duration_minutes": 60,
            "opening_hours": {"Mon": ["13:00", "16:00"]}, "avg_cost_usd": 0, "rating": 4.5,
        },
        {
            "id": 4, "name": "Filler 1", "category": "cafe",
            "latitude": 16.055, "longitude": 108.205, "avg_duration_minutes": 60,
            "opening_hours": {"Mon": ["08:00", "20:00"]}, "avg_cost_usd": 3, "rating": 4.9,
        },
        {
            "id": 5, "name": "Filler 2", "category": "viewpoint",
            "latitude": 16.058, "longitude": 108.208, "avg_duration_minutes": 60,
            "opening_hours": {"Mon": ["08:00", "20:00"]}, "avg_cost_usd": 2, "rating": 4.9,
        },
        {
            "id": 6, "name": "Filler 3", "category": "temple",
            "latitude": 16.052, "longitude": 108.202, "avg_duration_minutes": 60,
            "opening_hours": {"Mon": ["08:00", "20:00"]}, "avg_cost_usd": 1, "rating": 4.9,
        },
    ]
    res = optimize_trip_mo_nsga2(
        candidate_pois=synth,
        num_days=1,
        pace="relaxed",
        must_visit=["Must Morning 1", "Must Morning 2", "Must Afternoon"],
        use_osrm=False,
    )
    _assert_all_hard_constraints(res["pareto_solutions"], must_visit_ids=[1, 2, 3])

    # 2. Same POI in both must_visit and avoid -> avoid takes strict precedence, other must_visit kept
    res_conflict = optimize_trip_mo_nsga2(
        candidate_pois=synth,
        num_days=1,
        must_visit=["Must Morning 1", "Must Afternoon"],
        avoid=["Must Morning 1"],
        use_osrm=False,
    )
    _assert_all_hard_constraints(
        res_conflict["pareto_solutions"],
        avoid_ids=[1],
        must_visit_ids=[3],
    )

    # 3. select_by_weights 0..100 scale boundary (1.0 must mean 1%, NOT 100%)
    fake_front = [
        {"solution_id": "bad_exp", "normalized_scores": {"experience": 1.0, "travel": 50.0, "cost": 50.0, "comfort": 50.0}},
        {"solution_id": "good_exp", "normalized_scores": {"experience": 95.0, "travel": 50.0, "cost": 50.0, "comfort": 50.0}},
    ]
    picked = select_by_weights(fake_front, {"experience": 1.0, "travel": 0.0, "cost": 0.0, "comfort": 0.0})
    assert picked is not None and picked["solution_id"] == "good_exp"


def test_pareto_representatives_label_consistency_and_ortools_infeasible_cluster():
    # 1. Across multiple provinces (including TP. Đà Nẵng, Thanh Hóa, Nghệ An),
    #    every representative card's label must be truthful relative to all other cards
    for city in ("TP. Đà Nẵng", "Thanh Hóa", "Nghệ An", "Lâm Đồng"):
        pois = get_curated_pois_for_city(city)
        res = optimize_trip_mo_nsga2(pois, num_days=3, budget_usd=100.0, use_osrm=False)
        sols = res["pareto_solutions"]
        assert 3 <= len(sols) <= 5
        by_id = {s["solution_id"]: s for s in sols}
        assert "knee_balanced" in by_id

        if "max_experience" in by_id:
            mx = by_id["max_experience"]["objectives"]["f1_utility"]
            assert all(mx >= s["objectives"]["f1_utility"] - 1e-6 for s in sols), f"{city}: max_experience not highest f1"
        if "min_travel" in by_id:
            mt_km = by_id["min_travel"]["metrics"]["total_distance_km"]
            assert all(mt_km <= s["metrics"]["total_distance_km"] + 0.05 for s in sols), f"{city}: min_travel > another km"
        if "min_cost" in by_id:
            mc = by_id["min_cost"]["metrics"]["total_cost_usd"]
            assert all(mc <= s["metrics"]["total_cost_usd"] + 0.05 for s in sols), f"{city}: min_cost > another cost"
        if "weather_safe" in by_id:
            wf4 = by_id["weather_safe"]["objectives"]["f4_risk_fatigue"]
            assert all(wf4 <= s["objectives"]["f4_risk_fatigue"] + 1e-6 for s in sols), f"{city}: weather_safe not lowest f4"

    # 2. schedule_multi_day_trip must pre-filter infeasible POIs so no day is left empty unnecessarily
    pois_mixed = [
        {
            "id": 1, "name": "Imp A", "category": "museum",
            "latitude": 16.00, "longitude": 108.00, "avg_duration_minutes": 120,
            "opening_hours": {"Mon": ["09:00", "10:00"]}, "rating": 4.9,
        },
        {
            "id": 2, "name": "Imp B", "category": "museum",
            "latitude": 16.001, "longitude": 108.001, "avg_duration_minutes": 120,
            "opening_hours": {"Mon": ["09:00", "10:00"]}, "rating": 4.9,
        },
        {
            "id": 3, "name": "Valid 1", "category": "park",
            "latitude": 16.50, "longitude": 108.50, "avg_duration_minutes": 60,
            "opening_hours": {"Mon": ["08:00", "18:00"]}, "rating": 4.5,
        },
        {
            "id": 4, "name": "Valid 2", "category": "park",
            "latitude": 16.501, "longitude": 108.501, "avg_duration_minutes": 60,
            "opening_hours": {"Mon": ["08:00", "18:00"]}, "rating": 4.5,
        },
    ]
    days = schedule_multi_day_trip(pois_mixed, num_days=2, city_center=(16.00, 108.00))
    assert len(days[0]["items"]) == 1 and len(days[1]["items"]) == 1
    scheduled_ids = [it["poi_id"] for d in days for it in d["items"]]
    assert set(scheduled_ids) == {3, 4}
