"""
P3 Verification Tests — Real-time Adaptive Multi-Objective Re-planning & Live Monitor:
- OpenWeatherMap 5-day / 3-hour Forecast + 15-min caching + get_slot_weather_risk()
- Fixed is_outdoor_poi() (indoor_outdoor + tags + keyword fallback)
- Midnight-safe traffic_delay (no 00:00 wraparound)
- Live State Aware (strict freezing of visited & is_locked items + current_time_minutes/current_gps)
- Cross-Day Swap for weather_rain + Jaccard Stability + zero cross-day duplicates + preserved day IDs
- End-to-end API: Preview -> Apply -> History -> Undo + SSE Stream & Simulate Event
"""

import copy
from fastapi.testclient import TestClient

from app.main import app
from app.routers.monitor import clear_monitor_state
from app.services.fallback_store import (
    DATA_DIR as FALLBACK_TRIPS_DIR,
    FALLBACK_TRIPS,
    clear_local_replan_events,
    get_curated_pois_for_city,
)
from app.services.optimizer import parse_time_to_minutes
from app.services.replanner import is_outdoor_poi, replan_trip_itinerary
from app.services.weather import (
    clear_weather_cache,
    get_slot_weather_risk,
    get_weather_forecast,
)

client = TestClient(app)


def _make_sample_two_day_trip():
    """Build a deterministic 2-day itinerary with clear outdoor & indoor POIs and day IDs."""
    dn_pois = get_curated_pois_for_city("TP. Đà Nẵng")
    outdoors = [p for p in dn_pois if p.get("indoor_outdoor") == "outdoor"]
    indoors = [p for p in dn_pois if p.get("indoor_outdoor") == "indoor"]
    assert len(outdoors) >= 3 and len(indoors) >= 4

    day1 = {
        "id": 1001,
        "day_number": 1,
        "items": [
            {
                "id": 11,
                "poi_id": indoors[0]["id"],
                "poi": indoors[0],
                "visit_order": 1,
                "planned_start": "08:30",
                "planned_end": "09:45",
                "travel_time_to_prev_minutes": 0,
                "status": "visited",
                "is_locked": False,
                "ai_score": 8.8,
            },
            {
                "id": 12,
                "poi_id": outdoors[0]["id"],
                "poi": outdoors[0],
                "visit_order": 2,
                "planned_start": "10:15",
                "planned_end": "11:45",
                "travel_time_to_prev_minutes": 15,
                "status": "planned",
                "is_locked": True,  # Locked outdoor item — MUST remain frozen!
                "ai_score": 9.1,
            },
            {
                "id": 13,
                "poi_id": outdoors[1]["id"],
                "poi": outdoors[1],
                "visit_order": 3,
                "planned_start": "14:00",
                "planned_end": "15:30",
                "travel_time_to_prev_minutes": 20,
                "status": "planned",
                "is_locked": False,  # Unfrozen outdoor item — eligible for Cross-Day Swap!
                "ai_score": 8.6,
            },
            {
                "id": 14,
                "poi_id": indoors[1]["id"],
                "poi": indoors[1],
                "visit_order": 4,
                "planned_start": "21:30",
                "planned_end": "22:25",
                "travel_time_to_prev_minutes": 15,
                "status": "planned",
                "is_locked": False,
                "ai_score": 8.2,
            },
        ],
    }

    day2 = {
        "id": 1002,
        "day_number": 2,
        "items": [
            {
                "id": 21,
                "poi_id": indoors[2]["id"],
                "poi": indoors[2],
                "visit_order": 1,
                "planned_start": "09:00",
                "planned_end": "10:30",
                "travel_time_to_prev_minutes": 0,
                "status": "planned",
                "is_locked": False,  # Dry Day 2 indoor POI available to swap with Day 1 outdoor!
                "ai_score": 8.7,
            },
            {
                "id": 22,
                "poi_id": indoors[3]["id"],
                "poi": indoors[3],
                "visit_order": 2,
                "planned_start": "11:00",
                "planned_end": "12:15",
                "travel_time_to_prev_minutes": 12,
                "status": "planned",
                "is_locked": False,
                "ai_score": 8.4,
            },
            {
                "id": 23,
                "poi_id": outdoors[2]["id"],
                "poi": outdoors[2],
                "visit_order": 3,
                "planned_start": "14:30",
                "planned_end": "16:00",
                "travel_time_to_prev_minutes": 18,
                "status": "planned",
                "is_locked": False,
                "ai_score": 8.9,
            },
        ],
    }
    return [day1, day2], dn_pois


def test_weather_5day_3h_forecast_cache_and_slot_risk():
    clear_weather_cache()
    fc1 = get_weather_forecast("TP. Đà Nẵng")
    assert fc1["canonical_city"] == "TP. Đà Nẵng"
    assert isinstance(fc1["slots"], list) and len(fc1["slots"]) >= 6
    assert isinstance(fc1["slot_risks"], dict) and 0 in fc1["slot_risks"]
    assert isinstance(fc1["daily_summary"], list) and len(fc1["daily_summary"]) >= 1

    # Second call within 15 min hits cache
    fc2 = get_weather_forecast("Đà Nẵng")
    assert fc2["cached"] is True

    # Synthetic forecast slot risk accuracy
    synth_fc = {
        "slots": [
            {
                "day_offset": 0,
                "start_minute": 480,
                "end_minute": 660,
                "pop": 0.05,
                "rain_3h_mm": 0.0,
                "temperature_c": 27.0,
                "condition": "Clear",
                "description": "Nắng nhẹ",
                "risk_score": 0.05,
            },
            {
                "day_offset": 0,
                "start_minute": 840,
                "end_minute": 1020,
                "pop": 0.92,
                "rain_3h_mm": 9.5,
                "temperature_c": 24.0,
                "condition": "Rain",
                "description": "Mưa rào to",
                "risk_score": 0.90,
            },
        ]
    }
    morning_risk = get_slot_weather_risk(synth_fc, day_offset=0, start_minute=510, end_minute=600)
    afternoon_risk = get_slot_weather_risk(synth_fc, day_offset=0, start_minute=870, end_minute=960)
    assert morning_risk["is_high_risk"] is False
    assert morning_risk["risk_score"] < 0.2
    assert afternoon_risk["is_high_risk"] is True
    assert afternoon_risk["risk_score"] >= 0.85
    assert afternoon_risk["rain_3h_mm"] == 9.5

    # REST endpoint check
    res = client.get("/api/weather/Đà Lạt/forecast")
    assert res.status_code == 200
    body = res.json()
    assert body["canonical_city"] == "Lâm Đồng"
    assert len(body["slots"]) >= 6


def test_is_outdoor_poi_uses_standardized_column_and_tags():
    assert is_outdoor_poi({"name": "Bảo tàng", "indoor_outdoor": "outdoor"}) is True
    assert is_outdoor_poi({"name": "Bãi biển Mỹ Khê", "indoor_outdoor": "indoor"}) is False
    assert is_outdoor_poi({"name": "Phố cổ Hội An", "indoor_outdoor": "both"}) is False
    assert is_outdoor_poi({"name": "Điểm A", "tags": ["waterfall", "hiking"]}) is True
    assert is_outdoor_poi({"name": "Điểm B", "tags": ["museum", "indoor"]}) is False
    assert is_outdoor_poi({"name": "Rừng dừa Bảy Mẫu", "category": "tourism"}) is True


def test_replanner_cross_day_swap_and_strict_freezing():
    days, all_pois = _make_sample_two_day_trip()
    frozen_visited_id = days[0]["items"][0]["poi_id"]
    frozen_locked_id = days[0]["items"][1]["poi_id"]
    unfrozen_outdoor_id = days[0]["items"][2]["poi_id"]

    # Day 1 is rainy, Day 2 is dry -> should trigger Cross-Day Swap!
    forecast = {
        "slot_risks": {
            0: {"morning": 0.85, "noon": 0.90, "afternoon": 0.95, "evening": 0.80},
            1: {"morning": 0.08, "noon": 0.10, "afternoon": 0.12, "evening": 0.08},
        }
    }

    res = replan_trip_itinerary(
        current_days=days,
        all_candidate_pois=all_pois,
        trigger_type="weather_rain",
        target_day_number=1,
        weather_forecast=forecast,
        mode="preview",
        compute_osrm_geometry=False,
    )

    new_days = res["days"]
    diff = res["diff_summary"]

    # 1. Preserve day IDs
    assert new_days[0]["id"] == 1001
    assert new_days[1]["id"] == 1002

    # 2. Zero cross-day duplicate POIs
    all_new_ids = [it["poi_id"] for d in new_days for it in d["items"]]
    assert len(all_new_ids) == len(set(all_new_ids)), f"Duplicate POIs after replan: {all_new_ids}"

    # 3. Frozen items (visited + is_locked) stayed untouched on Day 1 at exact times
    d1_by_poi = {it["poi_id"]: it for it in new_days[0]["items"]}
    assert frozen_visited_id in d1_by_poi
    assert d1_by_poi[frozen_visited_id]["planned_start"] == "08:30"
    assert d1_by_poi[frozen_visited_id]["planned_end"] == "09:45"

    assert frozen_locked_id in d1_by_poi
    assert d1_by_poi[frozen_locked_id]["planned_start"] == "10:15"
    assert d1_by_poi[frozen_locked_id]["planned_end"] == "11:45"

    # 4. Cross-Day Swap occurred: unfrozen Day 1 outdoor moved to dry Day 2
    assert len(diff["swapped_cross_day"]) >= 1
    d2_ids = {it["poi_id"] for it in new_days[1]["items"]}
    assert unfrozen_outdoor_id in d2_ids
    assert unfrozen_outdoor_id not in d1_by_poi
    assert diff["stability_pct"] >= 80.0
    assert diff["risk_reduction_pct"] > 0.0
    assert diff["frozen_count"] == 2
    assert "hoán đổi chéo ngày" in diff["xai_explanation"].lower()


def test_replanner_rain_external_fallback_when_all_days_rainy():
    days, all_pois = _make_sample_two_day_trip()
    all_rainy_fc = {
        "slot_risks": {
            0: {"morning": 0.90, "noon": 0.90, "afternoon": 0.90, "evening": 0.85},
            1: {"morning": 0.85, "noon": 0.85, "afternoon": 0.85, "evening": 0.80},
        }
    }
    res = replan_trip_itinerary(
        current_days=days,
        all_candidate_pois=all_pois,
        trigger_type="weather_rain",
        target_day_number=1,
        weather_forecast=all_rainy_fc,
        mode="preview",
        compute_osrm_geometry=False,
    )
    diff = res["diff_summary"]
    assert len(diff["swapped_cross_day"]) == 0
    assert len(diff["added_pois"]) >= 1
    all_new_ids = [it["poi_id"] for d in res["days"] for it in d["items"]]
    assert len(all_new_ids) == len(set(all_new_ids))


def test_replanner_traffic_delay_no_midnight_wrap_and_respects_frozen():
    days, all_pois = _make_sample_two_day_trip()
    late_item_poi_id = days[0]["items"][3]["poi_id"]  # 21:30-22:25

    # Shift by +150 minutes -> old % 24 bug would wrap 21:30+150m to 00:00!
    res = replan_trip_itinerary(
        current_days=days,
        all_candidate_pois=all_pois,
        trigger_type="traffic_delay",
        target_day_number=1,
        delay_minutes=150,
        mode="preview",
        compute_osrm_geometry=False,
    )

    d1_items = res["days"][0]["items"]
    d1_ids = [it["poi_id"] for it in d1_items]

    # Late item MUST be trimmed (never wrapped to 00:xx!)
    assert late_item_poi_id not in d1_ids
    for it in d1_items:
        st_m = parse_time_to_minutes(it["planned_start"])
        en_m = parse_time_to_minutes(it["planned_end"])
        assert 480 <= st_m < en_m <= 1350, f"Invalid shifted time: {it['planned_start']}-{it['planned_end']}"

    # Frozen items kept at exact original times
    assert d1_items[0]["planned_start"] == "08:30"
    assert d1_items[1]["planned_start"] == "10:15"


def test_replanner_poi_closed_replaces_without_duplicates():
    days, all_pois = _make_sample_two_day_trip()
    target_close_id = days[0]["items"][2]["poi_id"]

    res = replan_trip_itinerary(
        current_days=days,
        all_candidate_pois=all_pois,
        trigger_type="poi_closed",
        target_day_number=1,
        closed_poi_id=target_close_id,
        mode="preview",
        compute_osrm_geometry=False,
    )

    all_new_ids = [it["poi_id"] for d in res["days"] for it in d["items"]]
    assert target_close_id not in all_new_ids
    assert len(all_new_ids) == len(set(all_new_ids))
    assert len(res["diff_summary"]["added_pois"]) == 1
    assert res["diff_summary"]["removed_pois"][0]["id"] == target_close_id


def test_api_replan_preview_apply_undo_and_sse_simulator():
    # 1. Create a 2-day trip
    plan_res = client.post(
        "/api/trips/plan",
        json={
            "city": "TP. Đà Nẵng",
            "num_days": 2,
            "budget_usd": 120,
            "group_type": "couple",
            "travel_style": ["beach", "heritage", "street_food"],
            "use_llm_rerank": False,
        },
    )
    assert plan_res.status_code == 200, plan_res.text
    planned = plan_res.json()
    trip_id = planned["trip_id"]
    orig_day1_poi_ids = [it["poi_id"] for it in planned["days"][0]["items"]]

    try:
        # 2. Preview replan (poi_closed on first item of Day 1) -> MUST NOT mutate stored trip
        target_poi_id = orig_day1_poi_ids[0]
        prev_res = client.put(
            f"/api/trips/{trip_id}/replan",
            json={
                "trigger_type": "poi_closed",
                "day_number": 1,
                "closed_poi_id": target_poi_id,
                "mode": "preview",
            },
        )
        assert prev_res.status_code == 200, prev_res.text
        prev_body = prev_res.json()
        assert prev_body["mode"] == "preview"
        proposal_id = prev_body["proposal_id"]
        assert proposal_id
        for key in ("delta_km", "delta_minutes", "delta_cost_usd", "delta_utility", "stability_pct", "xai_explanation"):
            assert key in prev_body["diff_summary"]

        # Verify trip in store is STILL untouched after preview
        before_apply = client.get(f"/api/trips/{trip_id}").json()
        assert [it["poi_id"] for it in before_apply["days"][0]["items"]] == orig_day1_poi_ids

        # 3. Apply proposal
        apply_res = client.post(
            f"/api/trips/{trip_id}/replan/apply",
            json={"proposal_id": proposal_id},
        )
        assert apply_res.status_code == 200, apply_res.text
        apply_body = apply_res.json()
        assert apply_body["status"] == "applied"
        assert apply_body["can_undo"] is True
        applied_day1_ids = [it["poi_id"] for it in apply_body["days"][0]["items"]]
        assert target_poi_id not in applied_day1_ids

        # Re-applying same proposal should return 404
        dup_apply = client.post(
            f"/api/trips/{trip_id}/replan/apply",
            json={"proposal_id": proposal_id},
        )
        assert dup_apply.status_code == 404

        # 4. History endpoint shows undoable event
        hist_res = client.get(f"/api/trips/{trip_id}/replan/history")
        assert hist_res.status_code == 200
        assert hist_res.json()["can_undo"] is True

        # 5. Undo restores EXACT original itinerary
        undo_res = client.post(f"/api/trips/{trip_id}/replan/undo", json={})
        assert undo_res.status_code == 200, undo_res.text
        undo_body = undo_res.json()
        assert undo_body["status"] == "undone"
        restored_day1_ids = [it["poi_id"] for it in undo_body["days"][0]["items"]]
        assert restored_day1_ids == orig_day1_poi_ids

        # Reload via GET confirms restoration persisted
        reloaded = client.get(f"/api/trips/{trip_id}").json()
        assert [it["poi_id"] for it in reloaded["days"][0]["items"]] == orig_day1_poi_ids

        # Second undo with empty stack returns 404
        empty_undo = client.post(f"/api/trips/{trip_id}/replan/undo", json={})
        assert empty_undo.status_code == 404

        # 6. Simulate Event + SSE stream (`once=true`)
        bad_sim = client.post(
            f"/api/trips/{trip_id}/simulate-event",
            json={"trigger_type": "meteor_strike", "day_number": 1},
        )
        assert bad_sim.status_code == 400

        sim_res = client.post(
            f"/api/trips/{trip_id}/simulate-event",
            json={
                "trigger_type": "weather_rain",
                "day_number": 1,
                "rain_slot": "afternoon",
                "rain_prob": 0.92,
            },
        )
        assert sim_res.status_code == 200, sim_res.text
        sim_body = sim_res.json()
        assert sim_body["status"] == "dispatched"
        assert sim_body["alert"]["trigger_type"] == "weather_rain"
        assert sim_body["alert"]["recommended_replan_payload"]["mode"] == "preview"

        with client.stream("GET", f"/api/trips/{trip_id}/stream", params={"once": "true", "day_number": 1}) as stream_res:
            assert stream_res.status_code == 200
            assert "text/event-stream" in stream_res.headers.get("content-type", "")
            raw_stream = "".join(stream_res.iter_text())
            assert "event: connected" in raw_stream
            assert "event: proactive_alert" in raw_stream
            assert "weather_rain" in raw_stream
    finally:
        clear_local_replan_events(trip_id)
        clear_monitor_state(trip_id)
        FALLBACK_TRIPS.pop(trip_id, None)
        fp = FALLBACK_TRIPS_DIR / f"{trip_id}.json"
        if fp.exists():
            fp.unlink()


def test_replanner_frozen_id_no_poi_id_collision_and_skipped_preserved():
    from app.routers.trips import _persist_itinerary_days
    from app.services.replanner import _is_item_frozen

    hn_pois = get_curated_pois_for_city("TP. Hà Nội")
    assert hn_pois[0]["id"] == 1

    # Locking item id=1 must NOT accidentally freeze an unrelated item whose poi_id=1
    unrelated_item = {"id": 99, "poi_id": hn_pois[0]["id"], "status": "planned", "is_locked": False}
    assert _is_item_frozen(unrelated_item, visited_ids=set(), locked_ids={1}) is False
    # Exact match on item id=99 DOES freeze it
    assert _is_item_frozen(unrelated_item, visited_ids=set(), locked_ids={99}) is True

    # Skipped items must NOT resurrect as planned during replan
    dn_pois = get_curated_pois_for_city("TP. Đà Nẵng")
    days_sk = [
        {
            "id": 501,
            "day_number": 1,
            "items": [
                {
                    "id": 1,
                    "poi_id": dn_pois[0]["id"],
                    "poi": dn_pois[0],
                    "visit_order": 1,
                    "planned_start": "08:30",
                    "planned_end": "09:30",
                    "status": "skipped",
                    "is_locked": False,
                },
                {
                    "id": 2,
                    "poi_id": dn_pois[1]["id"],
                    "poi": dn_pois[1],
                    "visit_order": 2,
                    "planned_start": "10:00",
                    "planned_end": "11:30",
                    "status": "planned",
                    "is_locked": False,
                },
            ],
        }
    ]
    res_sk = replan_trip_itinerary(
        days_sk,
        dn_pois,
        "poi_closed",
        target_day_number=1,
        closed_poi_id=dn_pois[1]["id"],
        mode="preview",
        compute_osrm_geometry=False,
    )
    by_pid = {it["poi_id"]: it for it in res_sk["days"][0]["items"]}
    assert by_pid[dn_pois[0]["id"]]["status"] == "skipped"

    # _persist_itinerary_days assigns collision-free item IDs when frozen id=1 coexists with id=None
    days_persist = [
        {
            "day_number": 1,
            "items": [
                {"id": None, "poi_id": dn_pois[0]["id"], "visit_order": 1, "planned_start": "08:30", "planned_end": "09:30"},
                {"id": 1, "poi_id": dn_pois[1]["id"], "visit_order": 2, "planned_start": "10:00", "planned_end": "11:00"},
            ],
        }
    ]
    _persist_itinerary_days(None, "fake-collision-check", [], days_persist, None)
    assigned = [it["id"] for it in days_persist[0]["items"]]
    assert len(assigned) == len(set(assigned))


def test_replanner_traffic_delay_respects_live_clock_and_locked_travel_buffers():
    dn = get_curated_pois_for_city("TP. Đà Nẵng")
    days_td = [
        {
            "id": 601,
            "day_number": 1,
            "items": [
                {
                    "id": 1,
                    "poi_id": dn[0]["id"],
                    "poi": dn[0],
                    "visit_order": 1,
                    "planned_start": "08:30",
                    "planned_end": "09:30",
                    "travel_time_to_prev_minutes": 0,
                    "status": "planned",
                    "is_locked": False,
                },
                {
                    "id": 2,
                    "poi_id": dn[1]["id"],
                    "poi": dn[1],
                    "visit_order": 2,
                    "planned_start": "10:00",
                    "planned_end": "11:30",
                    "travel_time_to_prev_minutes": 15,
                    "status": "planned",
                    "is_locked": False,
                },
                {
                    "id": 3,
                    "poi_id": dn[2]["id"],
                    "poi": dn[2],
                    "visit_order": 3,
                    "planned_start": "12:00",
                    "planned_end": "13:00",
                    "travel_time_to_prev_minutes": 15,
                    "status": "planned",
                    "is_locked": True,
                },
                {
                    "id": 4,
                    "poi_id": dn[3]["id"],
                    "poi": dn[3],
                    "visit_order": 4,
                    "planned_start": "13:15",
                    "planned_end": "14:30",
                    "travel_time_to_prev_minutes": 15,
                    "status": "planned",
                    "is_locked": False,
                },
            ],
        }
    ]
    res = replan_trip_itinerary(
        days_td,
        dn,
        "traffic_delay",
        target_day_number=1,
        delay_minutes=30,
        current_time_minutes=660,  # 11:00
        mode="preview",
        compute_osrm_geometry=False,
    )
    items = res["days"][0]["items"]
    by_id = {it["id"]: it for it in items}

    # Locked item 3 stays untouched at 12:00-13:00
    assert by_id[3]["planned_start"] == "12:00"
    assert by_id[3]["planned_end"] == "13:00"

    # Upcoming unfrozen items (2 and 4 if retained) must NEVER start in the past (< 11:00)
    for iid in (2, 4):
        if iid in by_id:
            assert parse_time_to_minutes(by_id[iid]["planned_start"]) >= 660

    # Every consecutive pair after 11:00 must have non-overlapping, physically feasible travel gaps
    for prev_it, cur_it in zip(items, items[1:]):
        prev_en = parse_time_to_minutes(prev_it["planned_end"])
        cur_st = parse_time_to_minutes(cur_it["planned_start"])
        assert cur_st >= prev_en, f"Overlap between {prev_it['id']} and {cur_it['id']}"
        if prev_en >= 660:
            assert (cur_st - prev_en) >= cur_it["travel_time_to_prev_minutes"] - 5


def test_replanner_cross_day_swap_feasibility_and_rain_slot_awareness():
    dn = get_curated_pois_for_city("TP. Đà Nẵng")
    outdoors = [p for p in dn if p.get("indoor_outdoor") == "outdoor"]
    indoors = [p for p in dn if p.get("indoor_outdoor") == "indoor"]
    early_indoor = next(p for p in indoors if "17:00" in str(p.get("opening_hours")))

    # A. Late afternoon (16:30): must NOT commit infeasible Cross-Day Swap with 17:00-closing museum
    days_late = [
        {
            "id": 701,
            "day_number": 1,
            "items": [
                {
                    "id": 1,
                    "poi_id": outdoors[0]["id"],
                    "poi": outdoors[0],
                    "visit_order": 1,
                    "planned_start": "16:15",
                    "planned_end": "17:45",
                    "status": "planned",
                    "is_locked": False,
                },
            ],
        },
        {
            "id": 702,
            "day_number": 2,
            "items": [
                {
                    "id": 2,
                    "poi_id": early_indoor["id"],
                    "poi": early_indoor,
                    "visit_order": 1,
                    "planned_start": "09:00",
                    "planned_end": "10:30",
                    "status": "planned",
                    "is_locked": False,
                },
            ],
        },
    ]
    fc_late = {
        "slot_risks": {
            0: {"morning": 0.9, "noon": 0.9, "afternoon": 0.9, "evening": 0.9},
            1: {"morning": 0.1, "noon": 0.1, "afternoon": 0.1, "evening": 0.1},
        }
    }
    res_late = replan_trip_itinerary(
        days_late,
        dn,
        "weather_rain",
        target_day_number=1,
        current_time_minutes=990,  # 16:30
        weather_forecast=fc_late,
        mode="preview",
        compute_osrm_geometry=False,
    )
    # Day 1 must NOT become empty, and early_indoor must remain on Day 2 (no ghost swap!)
    assert len(res_late["days"][0]["items"]) >= 1
    assert any(it["poi_id"] == early_indoor["id"] for it in res_late["days"][1]["items"])
    assert len(res_late["diff_summary"]["swapped_cross_day"]) == 0

    # B. Afternoon-only rain: sunny-morning outdoor POI must stay in the morning, NOT move into rainy afternoon
    days_pm = [
        {
            "id": 801,
            "day_number": 1,
            "items": [
                {
                    "id": 1,
                    "poi_id": outdoors[0]["id"],
                    "poi": outdoors[0],
                    "visit_order": 1,
                    "planned_start": "08:30",
                    "planned_end": "10:00",
                    "status": "planned",
                    "is_locked": False,
                },
                {
                    "id": 2,
                    "poi_id": indoors[0]["id"],
                    "poi": indoors[0],
                    "visit_order": 2,
                    "planned_start": "10:30",
                    "planned_end": "12:00",
                    "status": "planned",
                    "is_locked": False,
                },
                {
                    "id": 3,
                    "poi_id": outdoors[1]["id"],
                    "poi": outdoors[1],
                    "visit_order": 3,
                    "planned_start": "14:00",
                    "planned_end": "15:30",
                    "status": "planned",
                    "is_locked": False,
                },
            ],
        }
    ]
    fc_pm = {"slot_risks": {0: {"morning": 0.05, "noon": 0.10, "afternoon": 0.95, "evening": 0.10}}}
    res_pm = replan_trip_itinerary(
        days_pm,
        dn,
        "weather_rain",
        target_day_number=1,
        weather_forecast=fc_pm,
        simulation_overrides={"rain_slot": "afternoon", "rain_prob": 0.95},
        mode="preview",
        compute_osrm_geometry=False,
    )
    out0_item = next(it for it in res_pm["days"][0]["items"] if it["poi_id"] == outdoors[0]["id"])
    assert parse_time_to_minutes(out0_item["planned_end"]) <= 780, (
        f"Morning outdoor POI was wrongly moved into rainy afternoon: {out0_item['planned_start']}-{out0_item['planned_end']}"
    )
    assert res_pm["diff_summary"]["risk_reduction_pct"] >= 40.0
