"""
P0 Foundation Verification Tests:
- 34 Vietnam Provinces (Resolution 202/2025/QH15) & alias resolution
- 1,020 POIs dataset integrity (34 x 30)
- Routing matrix cache + time-of-day traffic multiplier
- Offline-safe Supabase client & Fallback store (zero cross-city leakage)
- FastAPI endpoints: /health, /api/pois/provinces, /api/pois/, /api/trips/plan (structured + freetext),
  PUT /api/trips/{id}/days, PATCH /api/trips/{id}/items/{item_id}, CORS
"""

from fastapi.testclient import TestClient
import pytest

from app.data.vietnam_provinces_2025 import (
    VIETNAM_PROVINCES_2025,
    normalize_place_text,
    resolve_province,
)
from app.main import app
from app.services.fallback_store import (
    DATA_DIR as FALLBACK_TRIPS_DIR,
    FALLBACK_TRIPS,
    get_all_local_pois,
    get_curated_pois_for_city,
    save_fallback_trip,
)
from app.services.routing import (
    _MATRIX_MEM_CACHE,
    get_distance_and_duration_matrix,
    get_traffic_multiplier,
)
from app.services.weather import _resolve_weather_coords

client = TestClient(app)


def test_exact_34_provinces_and_resolution():
    assert len(VIETNAM_PROVINCES_2025) == 34
    cities = [p for p in VIETNAM_PROVINCES_2025 if p["type"] == "city"]
    provinces = [p for p in VIETNAM_PROVINCES_2025 if p["type"] == "province"]
    assert len(cities) == 6
    assert len(provinces) == 28

    # Canonical names & pre-2025 merged aliases
    cases = [
        ("Hội An", "TP. Đà Nẵng", "Hội An"),
        ("Quảng Nam", "TP. Đà Nẵng", "Hội An"),
        ("Đà Lạt", "Lâm Đồng", "Đà Lạt"),
        ("Mũi Né", "Lâm Đồng", "Mũi Né - Phan Thiết"),
        ("Bình Thuận", "Lâm Đồng", "Mũi Né - Phan Thiết"),
        ("Phú Quốc", "An Giang", "Phú Quốc"),
        ("Kiên Giang", "An Giang", "Phú Quốc"),
        ("Sa Pa", "Lào Cai", "Sa Pa"),
        ("Mù Cang Chải", "Lào Cai", "Mù Cang Chải"),
        ("Vũng Tàu", "TP. Hồ Chí Minh", "Vũng Tàu"),
        ("Bình Dương", "TP. Hồ Chí Minh", "Bình Dương"),
        ("Quy Nhơn", "Gia Lai", "Quy Nhơn"),
        ("Bình Định", "Gia Lai", "Quy Nhơn"),
        ("Hà Giang", "Tuyên Quang", "Hà Giang"),
        ("Phong Nha", "Quảng Trị", "Phong Nha - Kẻ Bàng"),
        ("Phú Yên", "Đắk Lắk", "Tuy Hòa - Phú Yên"),
        ("Cát Bà", "TP. Hải Phòng", "Cát Bà"),
        ("Bạc Liêu", "Cà Mau", "Bạc Liêu"),
        ("TP. Hà Nội", "TP. Hà Nội", None),
        ("ha noi", "TP. Hà Nội", None),
    ]
    for query, expected_city, expected_sub in cases:
        res = resolve_province(query)
        assert res is not None, f"Failed to resolve '{query}'"
        assert res["city"] == expected_city, f"'{query}' -> {res['city']} != {expected_city}"
        if expected_sub is not None:
            assert res["sub_area"] == expected_sub, f"'{query}' sub_area -> {res['sub_area']} != {expected_sub}"

    # Unknown/empty inputs return None cleanly
    assert resolve_province("") is None
    assert resolve_province(None) is None
    assert resolve_province("Atlantis Wonderland") is None


def test_1020_pois_and_no_cross_city_fallback():
    all_pois = get_all_local_pois()
    assert len(all_pois) == 1020

    # Alias lookup returns correct city & prioritizes sub_area
    hoi_an_pois = get_curated_pois_for_city("Hội An")
    assert len(hoi_an_pois) == 30
    assert all(p["city"] == "TP. Đà Nẵng" for p in hoi_an_pois)
    assert hoi_an_pois[0]["sub_area"] == "Hội An"

    # Unknown city MUST return empty list (never silently return Hội An!)
    unknown = get_curated_pois_for_city("Thành phố Không Tồn Tại XYZ")
    assert unknown == []


def test_routing_traffic_multiplier_and_matrix():
    assert get_traffic_multiplier(None) == 1.0
    assert get_traffic_multiplier(480) == 1.35   # 08:00 morning rush
    assert get_traffic_multiplier(720) == 1.20   # 12:00 lunch rush
    assert get_traffic_multiplier(1080) == 1.45  # 18:00 evening rush
    assert get_traffic_multiplier(600) == 1.00   # 10:00 off-peak

    coords = [(15.8770, 108.3261), (15.9125, 108.3405), (16.0598, 108.2465)]
    base = get_distance_and_duration_matrix(coords, use_osrm=False)
    rush = get_distance_and_duration_matrix(coords, departure_minute=1080, use_osrm=False)
    assert len(base["distances"]) == 3
    assert base["distances"][0][0] == 0.0
    assert base["distances"][0][1] > 0.0
    assert rush["traffic_multiplier"] == 1.45
    assert rush["durations"][0][1] > base["durations"][0][1]

    # Empty & single point boundary cases
    assert get_distance_and_duration_matrix([])["distances"] == []
    assert get_distance_and_duration_matrix([(21.0285, 105.8542)])["distances"] == [[0.0]]


def test_health_and_provinces_endpoints():
    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["provinces_count"] == 34
    assert body["dataset_pois_count"] == 1020
    assert body["fastembed"] == "installed"
    assert body["ortools"] == "installed"

    provs = client.get("/api/pois/provinces")
    assert provs.status_code == 200
    assert provs.json()["count"] == 34

    search = client.get("/api/pois/provinces", params={"q": "Phú Quốc"})
    assert search.status_code == 200
    s_json = search.json()
    assert s_json["resolved"]["city"] == "An Giang"
    assert s_json["resolved"]["sub_area"] == "Phú Quốc"
    assert any(p["code"] == "an-giang" for p in s_json["data"])


def test_pois_endpoint_alias_and_unknown_city():
    res = client.get("/api/pois/", params={"city": "Đà Lạt"})
    assert res.status_code == 200
    data = res.json()
    assert data["resolved_city"] == "Lâm Đồng"
    assert data["count"] == 30
    assert data["data"][0]["sub_area"] == "Đà Lạt"

    res_unknown = client.get("/api/pois/", params={"city": "Mars Colony"})
    assert res_unknown.status_code == 200
    assert res_unknown.json()["count"] == 0


def test_plan_structured_and_persist_days_and_patch_item():
    # 1. Validation: num_days > 7 rejected
    bad = client.post("/api/trips/plan", json={"city": "Lâm Đồng", "num_days": 10})
    assert bad.status_code == 422

    # 2. Validation: empty payload rejected
    empty = client.post("/api/trips/plan", json={})
    assert empty.status_code == 400

    # 3. Unknown city returns 404 (no cross-city Hội An leak)
    unknown = client.post("/api/trips/plan", json={"city": "Atlantis", "num_days": 2})
    assert unknown.status_code == 404

    # 4. Structured payload plan for alias "Hội An" -> resolves to TP. Đà Nẵng
    plan_res = client.post(
        "/api/trips/plan",
        json={
            "city": "Hội An",
            "num_days": 2,
            "budget_vnd": 6_000_000,
            "group_type": "couple",
            "travel_style": ["heritage", "street_food"],
        },
    )
    assert plan_res.status_code == 200, plan_res.text
    planned = plan_res.json()
    trip_id = planned["trip_id"]
    try:
        assert trip_id is not None
        assert planned["city"] == "TP. Đà Nẵng"
        assert planned["sub_area"] == "Hội An"
        assert planned["num_days"] == 2
        assert len(planned["days"]) >= 1
        first_item = planned["days"][0]["items"][0]
        assert first_item["poi"]["city"] == "TP. Đà Nẵng"

        # 5. GET trip detail works cleanly from fallback store
        detail = client.get(f"/api/trips/{trip_id}")
        assert detail.status_code == 200
        assert detail.json()["id"] == trip_id

        # 6. PATCH single item (check-in visited + lock)
        item_id = first_item["id"]
        patch_res = client.patch(
            f"/api/trips/{trip_id}/items/{item_id}",
            json={"status": "visited", "is_locked": True, "actual_start": "08:45"},
        )
        assert patch_res.status_code == 200, patch_res.text
        assert patch_res.json()["item"]["status"] == "visited"
        assert patch_res.json()["item"]["is_locked"] is True

        # Invalid status rejected
        bad_status = client.patch(
            f"/api/trips/{trip_id}/items/{item_id}",
            json={"status": "teleporting"},
        )
        assert bad_status.status_code == 400

        # 7. PUT /days persists manual reorder
        days_payload = planned["days"]
        if len(days_payload[0]["items"]) >= 2:
            days_payload[0]["items"] = list(reversed(days_payload[0]["items"]))
        put_res = client.put(f"/api/trips/{trip_id}/days", json={"days": days_payload})
        assert put_res.status_code == 200, put_res.text
        assert put_res.json()["status"] == "success"

        # Verify persistence after reload
        reloaded = client.get(f"/api/trips/{trip_id}").json()
        assert reloaded["days"][0]["items"][0]["poi_id"] == days_payload[0]["items"][0]["poi_id"]
    finally:
        if trip_id:
            FALLBACK_TRIPS.pop(trip_id, None)
            trip_file = FALLBACK_TRIPS_DIR / f"{trip_id}.json"
            if trip_file.exists():
                trip_file.unlink()


def test_cors_uses_explicit_origin():
    res = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert res.status_code == 200
    assert res.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert res.headers.get("access-control-allow-credentials") == "true"


def test_all_63_merged_provinces_and_sub_areas_match_dataset():
    all_pois = get_all_local_pois()
    pois_by_city = {}
    for p in all_pois:
        pois_by_city.setdefault(p["city"], []).append(p)

    merged_names = []
    for prov in VIETNAM_PROVINCES_2025:
        city = prov["name"]
        for old_name in prov["merged_from"]:
            merged_names.append(old_name)
            res = resolve_province(old_name)
            assert res is not None and res["city"] == city, f"Old province '{old_name}' failed to map to '{city}'"

        # Every configured sub_area mapping must match >= 1 POI in the 1,020-POI dataset
        for alias_key, sub_val in prov.get("sub_areas", {}).items():
            norm_sub = normalize_place_text(sub_val)
            matched = [
                p for p in pois_by_city[city]
                if normalize_place_text(p.get("sub_area", ""))
                and (norm_sub in normalize_place_text(p["sub_area"]) or normalize_place_text(p["sub_area"]) in norm_sub)
            ]
            assert matched, f"Broken sub_area mapping: {city} / {alias_key} -> '{sub_val}'"

    assert len(merged_names) == 63
    assert len(set(merged_names)) == 63


def test_freetext_plan_offline_no_hoian_leak():
    # Free-text mentioning Đà Lạt 4 ngày must resolve to Lâm Đồng / Đà Lạt / 4 days (NOT Hội An / 2 days)
    res_dalat = client.post(
        "/api/trips/plan",
        json={"user_prompt": "Du lịch Đà Lạt 4 ngày, thích chụp ảnh và ăn ngon"},
    )
    assert res_dalat.status_code == 200, res_dalat.text
    body = res_dalat.json()
    tid = body.get("trip_id")
    try:
        assert body["city"] == "Lâm Đồng"
        assert body["sub_area"] == "Đà Lạt"
        assert body["num_days"] == 4
    finally:
        if tid:
            FALLBACK_TRIPS.pop(tid, None)
            f = FALLBACK_TRIPS_DIR / f"{tid}.json"
            if f.exists():
                f.unlink()

    # Free-text mentioning a foreign/unknown city MUST fail with 400/404, never silently return Hội An
    res_foreign = client.post(
        "/api/trips/plan",
        json={"user_prompt": "Du lịch Tokyo Nhật Bản 3 ngày"},
    )
    assert res_foreign.status_code in (400, 404), f"Expected 400/404 for foreign city, got {res_foreign.status_code}: {res_foreign.text}"


def test_routing_cache_no_haversine_poisoning_and_mutation_safe():
    _MATRIX_MEM_CACHE.clear()
    coords = [(15.8770, 108.3261), (15.9125, 108.3405)]
    res_off = get_distance_and_duration_matrix(coords, use_osrm=False)
    assert res_off["source"] == "haversine"
    # use_osrm=False must NOT poison _MATRIX_MEM_CACHE
    assert len(_MATRIX_MEM_CACHE) == 0

    # Inject a synthetic OSRM entry and confirm caller mutations cannot corrupt cache
    from app.services.routing import _coords_cache_key
    key = _coords_cache_key("matrix", coords)
    _MATRIX_MEM_CACHE[key] = {
        "distances": [[0.0, 4200.0], [4200.0, 0.0]],
        "durations": [[0.0, 500.0], [500.0, 0.0]],
        "source": "osrm",
    }
    res_cached = get_distance_and_duration_matrix(coords, departure_minute=None, use_osrm=True)
    assert res_cached["source"] == "osrm"
    res_cached["distances"][0][1] = -1.0
    assert _MATRIX_MEM_CACHE[key]["distances"][0][1] == 4200.0
    _MATRIX_MEM_CACHE.clear()


def test_put_days_hydrates_poi_and_patch_item_no_poi_id_collision():
    trip_id = "test-p0-collision-trip"
    sample_pois = get_curated_pois_for_city("TP. Hà Nội")[:2]
    assert len(sample_pois) == 2

    # Construct deliberate id vs poi_id collision: item[0] has id=1, poi_id=2; item[1] has id=2, poi_id=999
    poi_a = {**sample_pois[0], "id": 2}
    poi_b = {**sample_pois[1], "id": 999}
    trip_obj = {
        "id": trip_id,
        "title": "Test Collision Trip",
        "city": "TP. Hà Nội",
        "days": [
            {
                "day_number": 1,
                "items": [
                    {
                        "id": 1,
                        "poi_id": 2,
                        "poi": poi_a,
                        "visit_order": 1,
                        "planned_start": "08:30",
                        "planned_end": "10:00",
                        "travel_time_to_prev_minutes": 0,
                        "status": "planned",
                        "is_locked": False,
                    },
                    {
                        "id": 2,
                        "poi_id": 999,
                        "poi": poi_b,
                        "visit_order": 2,
                        "planned_start": "10:30",
                        "planned_end": "12:00",
                        "travel_time_to_prev_minutes": 15,
                        "status": "planned",
                        "is_locked": False,
                    },
                ],
                "route_geometry": [],
            }
        ],
    }
    save_fallback_trip(trip_id, trip_obj)
    try:
        # PATCH item_id=2 MUST update item with id=2 (poi_id=999), NOT item with id=1 (poi_id=2)!
        patch_res = client.patch(
            f"/api/trips/{trip_id}/items/2",
            json={"status": "visited", "is_locked": True},
        )
        assert patch_res.status_code == 200, patch_res.text
        reloaded = client.get(f"/api/trips/{trip_id}").json()
        assert reloaded["days"][0]["items"][0]["status"] == "planned"
        assert reloaded["days"][0]["items"][1]["status"] == "visited"
        assert reloaded["days"][0]["items"][1]["is_locked"] is True

        # PUT /days with slim items (omitting poi blob) + mixed id/None must hydrate poi & avoid duplicate IDs
        slim_put = client.put(
            f"/api/trips/{trip_id}/days",
            json={
                "days": [
                    {
                        "day_number": 1,
                        "items": [
                            {"id": 1, "poi_id": 2, "visit_order": 1, "planned_start": "08:30", "planned_end": "10:00"},
                            {"id": None, "poi_id": sample_pois[0]["id"], "visit_order": 2, "planned_start": "10:15", "planned_end": "11:30"},
                            {"id": 2, "poi_id": 999, "visit_order": 3, "planned_start": "13:00", "planned_end": "14:30"},
                        ],
                    }
                ]
            },
        )
        assert slim_put.status_code == 200, slim_put.text
        put_days = slim_put.json()["days"]
        item_ids = [it["id"] for it in put_days[0]["items"]]
        assert len(item_ids) == len(set(item_ids)), f"Duplicate item IDs generated: {item_ids}"
        assert all(isinstance(it.get("poi"), dict) and it["poi"].get("latitude") for it in put_days[0]["items"])
        assert len(put_days[0]["route_geometry"]) >= 2
    finally:
        FALLBACK_TRIPS.pop(trip_id, None)
        f = FALLBACK_TRIPS_DIR / f"{trip_id}.json"
        if f.exists():
            f.unlink()


def test_weather_resolves_34_provinces_coords():
    hn = _resolve_weather_coords("TP. Hà Nội")
    ld = _resolve_weather_coords("Lâm Đồng")
    ag = _resolve_weather_coords("An Giang")
    assert hn["lat"] > 20.5  # Hanoi is in the North, NOT Hoi An (15.88)
    assert 11.0 < ld["lat"] < 12.5
    assert 9.5 < ag["lat"] < 11.0
