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
    get_city_query_variants,
    normalize_place_text,
    resolve_province,
)
from app.main import app
from app.services.fallback_store import (
    DATA_DIR as FALLBACK_TRIPS_DIR,
    FALLBACK_TRIPS,
    enrich_poi_with_v2_metadata,
    get_all_local_pois,
    get_curated_pois_for_city,
    get_fallback_trip,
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


def test_city_query_variants_bidirectional_v1_v2():
    assert get_city_query_variants("TP. Hà Nội") == ["TP. Hà Nội", "Hà Nội"]
    assert get_city_query_variants("Hà Nội") == ["TP. Hà Nội", "Hà Nội"]
    assert get_city_query_variants("TP. Đà Nẵng") == ["TP. Đà Nẵng", "Đà Nẵng"]
    assert get_city_query_variants("Đà Nẵng") == ["TP. Đà Nẵng", "Đà Nẵng"]
    assert get_city_query_variants("Hội An") == ["TP. Đà Nẵng", "Đà Nẵng"]
    assert get_city_query_variants("TP. Huế") == ["TP. Huế", "Huế"]
    assert get_city_query_variants("TP. Hải Phòng") == ["TP. Hải Phòng", "Hải Phòng"]
    assert get_city_query_variants("TP. Cần Thơ") == ["TP. Cần Thơ", "Cần Thơ"]
    assert "TP. Hồ Chí Minh" in get_city_query_variants("TP. Hồ Chí Minh")
    assert "Hồ Chí Minh" in get_city_query_variants("TP. Hồ Chí Minh")
    assert get_city_query_variants("Lâm Đồng") == ["Lâm Đồng"]
    assert get_city_query_variants("Đà Lạt") == ["Lâm Đồng"]
    assert get_city_query_variants("") == []
    assert get_city_query_variants(None) == []


def test_smart_enrich_poi_v1_missing_metadata():
    # 1. Night market (not in catalog) -> evening-only 17:30-22:30, outdoor
    night_market = enrich_poi_with_v2_metadata(
        {
            "id": 9001,
            "name": "Chợ đêm Bạch Đằng Độc Lập XYZ",
            "category": "amenity=marketplace",
            "city": "Đà Nẵng",
            "address": "Ven sông Hàn, Đà Nẵng",
            "avg_cost_usd": 5.0,
            "opening_hours": None,
            "tags": None,
        }
    )
    assert night_market["opening_hours"]["Mon"] == ["17:30", "22:30"]
    assert night_market["best_time_slots"] == ["evening"]
    assert night_market["indoor_outdoor"] == "outdoor"
    assert night_market["is_meal_spot"] is False
    assert isinstance(night_market["tags"], list) and len(night_market["tags"]) >= 2

    # 2. Beach -> outdoor
    beach = enrich_poi_with_v2_metadata(
        {
            "id": 9002,
            "name": "Bãi biển Hoàng Hôn Bí Mật XYZ",
            "category": "leisure",
            "city": "Đà Nẵng",
            "address": "Sơn Trà, Đà Nẵng",
            "avg_cost_usd": 0.0,
            "opening_hours": None,
            "tags": None,
        }
    )
    assert beach["indoor_outdoor"] == "outdoor"
    assert "beach" in beach["tags"]
    assert "Mon" in beach["opening_hours"]

    # 3. Museum & Pagoda -> indoor
    museum = enrich_poi_with_v2_metadata(
        {
            "id": 9003,
            "name": "Bảo tàng Nghệ thuật Hiện đại XYZ",
            "category": "tourism",
            "city": "Hà Nội",
            "address": "Ba Đình, Hà Nội",
            "avg_cost_usd": 2.0,
            "opening_hours": None,
            "tags": None,
        }
    )
    assert museum["indoor_outdoor"] == "indoor"
    assert museum["opening_hours"]["Mon"] == ["07:30", "17:00"]
    assert "museum" in museum["tags"]

    pagoda = enrich_poi_with_v2_metadata(
        {
            "id": 9004,
            "name": "Chùa Cổ Bình An XYZ",
            "category": "tourism",
            "city": "Huế",
            "address": "TP. Huế",
            "avg_cost_usd": 0.0,
            "opening_hours": None,
            "tags": None,
        }
    )
    assert pagoda["indoor_outdoor"] == "indoor"
    assert "heritage" in pagoda["tags"]

    # 4. Meal spot ('Phở') vs Old Town ('Phố cổ') — accent-aware discrimination
    pho = enrich_poi_with_v2_metadata(
        {
            "id": 9005,
            "name": "Quán Phở Gia Truyền XYZ",
            "category": "tourism",
            "city": "Hà Nội",
            "address": "Hoàn Kiếm, Hà Nội",
            "avg_cost_usd": 3.0,
            "opening_hours": None,
            "tags": None,
        }
    )
    assert pho["is_meal_spot"] is True
    assert pho["indoor_outdoor"] == "indoor"

    old_town = enrich_poi_with_v2_metadata(
        {
            "id": 9006,
            "name": "Phố cổ Lịch sử XYZ",
            "category": "tourism",
            "city": "Hà Nội",
            "address": "Hoàn Kiếm, Hà Nội",
            "avg_cost_usd": 0.0,
            "opening_hours": None,
            "tags": None,
        }
    )
    assert old_town["is_meal_spot"] is False
    assert old_town["indoor_outdoor"] == "outdoor"

    # 5. Existing v2 values are strictly preserved
    preserved = enrich_poi_with_v2_metadata(
        {
            "id": 9007,
            "name": "Bãi biển Tùy chỉnh",
            "category": "leisure",
            "city": "Đà Nẵng",
            "indoor_outdoor": "indoor",
            "is_meal_spot": True,
            "tags": ["custom_tag"],
            "best_time_slots": ["morning"],
            "opening_hours": {"Mon": ["09:00", "12:00"]},
            "price_tier": 3,
            "sub_area": "Custom Sub",
            "description_vi": "Custom desc",
        }
    )
    assert preserved["indoor_outdoor"] == "indoor"
    assert preserved["is_meal_spot"] is True
    assert preserved["tags"] == ["custom_tag"]


class _FakeResponse:
    def __init__(self, data=None, count=None):
        self.data = data if data is not None else []
        self.count = count


class _FakeTableQuery:
    def __init__(self, client, table_name):
        self.client = client
        self.table_name = table_name
        self._op = "select"
        self._select = "*"
        self._payload = None
        self._filters = []
        self._limit = None
        self._count = None
        self._single = False

    def select(self, _cols="*", count=None):
        self._op = "select"
        self._select = _cols
        self._count = count
        return self

    def insert(self, payload):
        self._op = "insert"
        self._payload = payload
        return self

    def update(self, payload):
        self._op = "update"
        self._payload = payload
        return self

    def delete(self):
        self._op = "delete"
        return self

    def upsert(self, payload, on_conflict=None):
        self._op = "upsert"
        self._payload = payload
        return self

    def eq(self, col, val):
        self._filters.append(("eq", col, val))
        return self

    def in_(self, col, vals):
        self._filters.append(("in", col, list(vals)))
        return self

    def is_(self, col, val):
        self._filters.append(("is", col, val))
        return self

    def order(self, _col, desc=False):
        return self

    def limit(self, n):
        self._limit = n
        return self

    def range(self, start, end):
        self._filters.append(("range", start, end))
        return self

    def single(self):
        self._single = True
        return self

    def execute(self):
        return self.client._execute(self)


class _FakeSupabaseClient:
    """In-memory Supabase stub supporting v1 schema errors & fault injection."""

    def __init__(
        self,
        pois=None,
        profiles=None,
        v1_schema=False,
        fail_itinerary_items_insert=False,
    ):
        self.tables = {
            "pois": list(pois or []),
            "profiles": list(profiles or []),
            "trips": [],
            "itinerary_days": [],
            "itinerary_items": [],
        }
        self.v1_schema = v1_schema
        self.fail_itinerary_items_insert = fail_itinerary_items_insert
        self.ops_log = []
        self._next_day_id = 1
        self._next_item_id = 1

    def table(self, name):
        return _FakeTableQuery(self, name)

    def _match(self, row, filters):
        for kind, col, val in filters:
            if kind == "eq" and row.get(col) != val:
                return False
            if kind == "in" and row.get(col) not in val:
                return False
            if kind == "is" and val == "null" and row.get(col) is not None:
                return False
        return True

    def _execute(self, q: _FakeTableQuery):
        self.ops_log.append((q.table_name, q._op, q._payload, list(q._filters)))
        rows = self.tables.setdefault(q.table_name, [])

        if q._op == "select":
            matched = [dict(r) for r in rows if self._match(r, q._filters)]
            # Hydrate joined pois(*) on itinerary_items select and nested itinerary_items on itinerary_days
            if q.table_name == "itinerary_items":
                poi_by_id = {p["id"]: p for p in self.tables["pois"]}
                for r in matched:
                    r["pois"] = dict(poi_by_id.get(r.get("poi_id"), {}))
            elif q.table_name == "itinerary_days" and "itinerary_items" in (q._select or ""):
                poi_by_id = {p["id"]: p for p in self.tables["pois"]}
                for d in matched:
                    day_items = []
                    for it in self.tables["itinerary_items"]:
                        if it.get("day_id") == d.get("id"):
                            it_copy = dict(it)
                            it_copy["pois"] = dict(poi_by_id.get(it.get("poi_id"), {}))
                            day_items.append(it_copy)
                    d["itinerary_items"] = day_items
            total_count = len(matched)
            for kind, start, end in [f for f in q._filters if f[0] == "range"]:
                matched = matched[start : end + 1]
            if q._limit is not None:
                matched = matched[: q._limit]
            if q._single:
                return _FakeResponse(matched[0] if matched else None, count=total_count)
            return _FakeResponse(matched, count=total_count if q._count == "exact" else None)

        if q._op == "insert":
            if q.table_name == "trips":
                rec = dict(q._payload)
                if self.v1_schema and any(
                    k in rec for k in ("pareto_solutions", "selected_solution_id", "objective_weights", "objective_metrics")
                ):
                    raise RuntimeError('{"code":"42703","message":"column \\"pareto_solutions\\" of relation \\"trips\\" does not exist"}')
                if rec.get("user_id") is not None:
                    if not any(p.get("id") == rec["user_id"] for p in self.tables["profiles"]):
                        raise RuntimeError('{"code":"23503","message":"insert violates foreign key constraint trips_user_id_fkey on profiles"}')
                rec.setdefault("id", "11111111-1111-4111-8111-111111111111")
                rows.append(rec)
                return _FakeResponse([dict(rec)])

            if q.table_name == "itinerary_days":
                rec = dict(q._payload)
                rec["id"] = self._next_day_id
                self._next_day_id += 1
                rows.append(rec)
                return _FakeResponse([dict(rec)])

            if q.table_name == "itinerary_items":
                if self.fail_itinerary_items_insert:
                    raise RuntimeError("Simulated DB failure inserting itinerary_items")
                payloads = q._payload if isinstance(q._payload, list) else [q._payload]
                if self.v1_schema and any(
                    any(k in r for k in ("is_locked", "ai_score", "ai_reason", "travel_distance_meters"))
                    for r in payloads
                ):
                    raise RuntimeError('{"code":"42703","message":"column \\"is_locked\\" of relation \\"itinerary_items\\" does not exist"}')
                inserted = []
                for p in payloads:
                    rec = dict(p)
                    rec["id"] = self._next_item_id
                    self._next_item_id += 1
                    rows.append(rec)
                    inserted.append(dict(rec))
                return _FakeResponse(inserted)

        if q._op == "update":
            if q.table_name == "trips" and self.v1_schema and any(
                k in q._payload for k in ("pareto_solutions", "selected_solution_id", "objective_weights", "objective_metrics")
            ):
                raise RuntimeError('{"code":"42703","message":"column \\"pareto_solutions\\" does not exist"}')
            if q.table_name == "itinerary_items" and self.v1_schema and any(
                k in q._payload for k in ("is_locked", "actual_start", "actual_end", "ai_score", "ai_reason", "travel_distance_meters")
            ):
                raise RuntimeError('{"code":"42703","message":"column \\"is_locked\\" of relation \\"itinerary_items\\" does not exist"}')
            updated = []
            for r in rows:
                if self._match(r, q._filters):
                    r.update(q._payload)
                    updated.append(dict(r))
            return _FakeResponse(updated)

        if q._op == "delete":
            kept = []
            deleted = []
            for r in rows:
                if self._match(r, q._filters):
                    deleted.append(r)
                else:
                    kept.append(r)
            self.tables[q.table_name] = kept
            return _FakeResponse(deleted)

        if q._op == "upsert":
            return _FakeResponse(list(q._payload or []))

        return _FakeResponse([])


def test_pois_data_source_and_patch_location_guards(monkeypatch):
    from app.routers import pois as pois_router

    # 1. Offline GET tags _data_source == "local"
    local_res = client.get("/api/pois/", params={"city": "TP. Hà Nội"})
    assert local_res.status_code == 200
    body = local_res.json()
    assert body["data_source"] == "local"
    assert all(p.get("_data_source") == "local" for p in body["data"])

    # 2. PATCH rejects local source with 409 immediately
    local_patch = client.patch(
        "/api/pois/1/location",
        json={"latitude": 21.03, "longitude": 105.85, "data_source": "local"},
    )
    assert local_patch.status_code == 409

    # 3. Invalid coordinates rejected with 422
    bad_coords = client.patch(
        "/api/pois/1/location",
        json={"latitude": 99.0, "longitude": 105.85},
    )
    assert bad_coords.status_code == 422

    # 4. Mocked Supabase: short city name 'Hà Nội' matches query 'TP. Hà Nội',
    #    and PATCH validates existence (404), name guard (409), and returns updated_poi (200)
    fake_sb = _FakeSupabaseClient(
        pois=[
            {
                "id": 77,
                "name": "Hồ Hoàn Kiếm",
                "category": "tourism",
                "city": "Hà Nội",
                "address": "Hoàn Kiếm, Hà Nội",
                "location": None,
                "opening_hours": None,
                "tags": None,
                "avg_duration_minutes": 60,
                "avg_cost_usd": 0.0,
                "rating": 4.8,
            }
        ]
    )
    monkeypatch.setattr(pois_router, "get_supabase_client", lambda: fake_sb)

    sb_res = client.get("/api/pois/", params={"city": "TP. Hà Nội"})
    assert sb_res.status_code == 200
    sb_body = sb_res.json()
    assert sb_body["count"] == 1
    assert sb_body["data"][0]["id"] == 77
    assert sb_body["data"][0]["_data_source"] == "supabase"
    assert sb_body["data"][0]["opening_hours"]
    assert sb_body["data"][0]["indoor_outdoor"] in ("indoor", "outdoor", "both")
    assert sb_body["data"][0]["tags"]

    missing_res = client.patch(
        "/api/pois/9999/location",
        json={"latitude": 21.03, "longitude": 105.85, "data_source": "supabase"},
    )
    assert missing_res.status_code == 404

    mismatch_res = client.patch(
        "/api/pois/77/location",
        json={
            "latitude": 21.03,
            "longitude": 105.85,
            "data_source": "supabase",
            "expected_name": "Chợ Bến Thành",
        },
    )
    assert mismatch_res.status_code == 409

    ok_res = client.patch(
        "/api/pois/77/location",
        json={
            "latitude": 21.031,
            "longitude": 105.853,
            "data_source": "supabase",
            "expected_name": "Hồ Hoàn Kiếm",
        },
    )
    assert ok_res.status_code == 200, ok_res.text
    ok_body = ok_res.json()
    assert ok_body["updated_poi"]["id"] == 77
    assert ok_body["updated_poi"]["_data_source"] == "supabase"
    assert ok_body["updated_poi"]["latitude"] == 21.031


def test_trips_guard_local_pois_and_v1_schema_and_orphan_cleanup(monkeypatch):
    from app.routers import trips as trips_router

    # Scenario A: Supabase connected but empty for 'TP. Hà Nội' -> falls back to local POIs.
    # MUST NOT insert trips/itinerary_items into Supabase!
    empty_sb = _FakeSupabaseClient(pois=[])
    monkeypatch.setattr(trips_router, "get_supabase_client", lambda: empty_sb)

    res_local = client.post(
        "/api/trips/plan",
        json={"city": "TP. Hà Nội", "num_days": 1, "use_llm_rerank": False},
    )
    assert res_local.status_code == 200, res_local.text
    tid_local = res_local.json()["trip_id"]
    try:
        assert empty_sb.tables["trips"] == []
        assert empty_sb.tables["itinerary_items"] == []
    finally:
        FALLBACK_TRIPS.pop(tid_local, None)
        fp = FALLBACK_TRIPS_DIR / f"{tid_local}.json"
        if fp.exists():
            fp.unlink()

    # Scenario B: Supabase on v1 schema (short city 'Hà Nội', no v2 columns, missing user profile)
    v1_pois = [
        {
            "id": 500 + idx,
            "name": name,
            "category": cat,
            "city": "Hà Nội",
            "address": "Hoàn Kiếm, Hà Nội",
            "location": None,
            "opening_hours": None,
            "tags": None,
            "avg_duration_minutes": 60,
            "avg_cost_usd": cost,
            "rating": 4.7,
        }
        for idx, (name, cat, cost) in enumerate(
            [
                ("Hồ Hoàn Kiếm", "tourism", 0.0),
                ("Văn Miếu - Quốc Tử Giám", "tourism", 2.0),
                ("Bảo tàng Lịch sử Quốc gia", "tourism", 2.0),
                ("Quán Phở Bát Đàn", "amenity=restaurant", 3.0),
                ("Chợ Đồng Xuân", "amenity=marketplace", 5.0),
                ("Cà phê Giảng", "amenity=cafe", 2.5),
            ],
            start=1,
        )
    ]
    v1_sb = _FakeSupabaseClient(pois=v1_pois, profiles=[], v1_schema=True)
    monkeypatch.setattr(trips_router, "get_supabase_client", lambda: v1_sb)

    res_v1 = client.post(
        "/api/trips/plan",
        json={
            "city": "TP. Hà Nội",
            "num_days": 1,
            "user_id": "not-a-valid-uuid",
            "use_llm_rerank": False,
        },
    )
    assert res_v1.status_code == 200, res_v1.text
    tid_v1 = res_v1.json()["trip_id"]
    try:
        assert len(v1_sb.tables["trips"]) == 1
        assert "pareto_solutions" not in v1_sb.tables["trips"][0]
        assert "user_id" not in v1_sb.tables["trips"][0]
        assert len(v1_sb.tables["itinerary_items"]) >= 1
        # Local cache stores v2 Pareto fields under the exact same trip_id
        cached = get_fallback_trip(tid_v1)
        assert cached is not None and cached["pareto_solutions"]

        # GET /api/trips/{trip_id} merges v2 fields cleanly from local cache
        detail_res = client.get(f"/api/trips/{tid_v1}")
        assert detail_res.status_code == 200
        detail_body = detail_res.json()
        assert detail_body["pareto_solutions"]
        assert detail_body["selected_solution_id"]
    finally:
        FALLBACK_TRIPS.pop(tid_v1, None)
        fp = FALLBACK_TRIPS_DIR / f"{tid_v1}.json"
        if fp.exists():
            fp.unlink()

    # Scenario C: Orphan trip cleanup when itinerary_items insert fails
    faulty_sb = _FakeSupabaseClient(pois=v1_pois, v1_schema=True, fail_itinerary_items_insert=True)
    monkeypatch.setattr(trips_router, "get_supabase_client", lambda: faulty_sb)

    res_fault = client.post(
        "/api/trips/plan",
        json={"city": "TP. Hà Nội", "num_days": 1, "use_llm_rerank": False},
    )
    assert res_fault.status_code == 200, res_fault.text
    tid_fault = res_fault.json()["trip_id"]
    try:
        # Orphan trip row MUST have been deleted from Supabase
        assert faulty_sb.tables["trips"] == []
        # Trip is still cleanly persisted in local fallback store
        assert get_fallback_trip(tid_fault) is not None
    finally:
        FALLBACK_TRIPS.pop(tid_fault, None)
        fp = FALLBACK_TRIPS_DIR / f"{tid_fault}.json"
        if fp.exists():
            fp.unlink()


def test_seed_script_duplicate_guard_and_backup(tmp_path):
    from scripts.build_vietnam_34_pois import backup_existing_pois, seed_supabase

    legacy_sb = _FakeSupabaseClient(
        pois=[
            {
                "id": 1,
                "name": "Hồ Hoàn Kiếm",
                "city": "Hà Nội",
                "external_id": None,
                "location": None,
            }
        ]
    )

    # Duplicate protection aborts safely before any upsert
    seeded = seed_supabase(client=legacy_sb, exit_on_guard=False)
    assert seeded is False
    assert not any(op == "upsert" for _, op, _, _ in legacy_sb.ops_log)

    # Backup writes valid JSON containing all rows
    backup_file = tmp_path / "pois_backup.json"
    count = backup_existing_pois(backup_file, client=legacy_sb)
    assert count == 1
    assert backup_file.exists()
    import json

    saved = json.loads(backup_file.read_text(encoding="utf-8"))
    assert len(saved) == 1 and saved[0]["name"] == "Hồ Hoàn Kiếm"


def test_smart_enrich_vietnamese_homograph_and_precedence_guards():
    """
    Regression test for Vietnamese accent homograph collisions on live v1 POIs:
    - 'Nhà hàng ...' ('hàng' != 'hang' cave) -> indoor, NOT outdoor/nature
    - 'Điện Biên', 'Trần Hưng Đạo', 'Vĩnh Nghiêm', 'Trà Vinh', 'Tam Đảo' -> NOT beach
    - 'Chợ trung tâm', 'Chợ Đồng Quang', 'Đền Hai Bà Trưng', 'Chùa Thạch Long' -> NOT outdoor nature
    """
    restaurant = enrich_poi_with_v2_metadata(
        {
            "id": 9101,
            "name": "Nhà hàng Lẩu mắm Dạ Lý",
            "category": "amenity=restaurant",
            "city": "Cần Thơ",
            "address": "Ninh Kiều, Cần Thơ",
            "opening_hours": None,
            "tags": None,
        }
    )
    assert restaurant["indoor_outdoor"] == "indoor"
    assert restaurant["is_meal_spot"] is True
    assert "nature" not in restaurant["tags"]
    assert "outdoor" not in restaurant["tags"]

    for name, city, cat in [
        ("Sở Chỉ huy chiến dịch Điện Biên Phủ", "Điện Biên", "tourism"),
        ("Đền Trần Hưng Đạo - Miếu Vua Bà", "Quảng Ninh", "tourism"),
        ("Chùa Vĩnh Nghiêm - Chùa Đức La", "Bắc Ninh", "tourism"),
        ("Chợ Trà Vinh - Điểm trải nghiệm ẩm thực", "Vĩnh Long", "amenity=marketplace"),
        ("Chợ Tam Đảo", "Phú Thọ", "amenity=marketplace"),
    ]:
        e = enrich_poi_with_v2_metadata(
            {"id": 9102, "name": name, "category": cat, "city": city, "opening_hours": None, "tags": None}
        )
        assert "beach" not in e["tags"], f"False beach tag on {name}: {e['tags']}"

    for name, city, cat in [
        ("Chợ trung tâm Pleiku", "Gia Lai", "amenity=marketplace"),
        ("Chợ Đồng Quang", "Thái Nguyên", "amenity=marketplace"),
        ("Đền Hai Bà Trưng Mê Linh", "Hà Nội", "tourism"),
        ("Chùa Thạch Long", "Thái Nguyên", "tourism"),
    ]:
        e = enrich_poi_with_v2_metadata(
            {"id": 9103, "name": name, "category": cat, "city": city, "opening_hours": None, "tags": None}
        )
        assert e["indoor_outdoor"] in ("indoor", "both"), f"False outdoor on {name}: {e}"
        assert "nature" not in e["tags"], f"False nature tag on {name}: {e['tags']}"


def test_get_pois_sub_area_prioritized_before_limit(monkeypatch):
    """Regression: GET /api/pois/?city=Hội An&limit=5 must return Hội An POIs even when their IDs come after ID 10."""
    from app.routers import pois as pois_router

    dn_rows = [
        {
            "id": 480 + i,
            "name": f"Điểm Sơn Trà {i}",
            "category": "tourism",
            "city": "Đà Nẵng",
            "address": "Quận Sơn Trà, Đà Nẵng",
            "location": None,
            "opening_hours": None,
            "tags": None,
        }
        for i in range(1, 11)
    ] + [
        {
            "id": 495 + i,
            "name": f"Điểm Phố cổ Hội An {i}",
            "category": "tourism",
            "city": "Đà Nẵng",
            "address": "Phường Hội An, Đà Nẵng",
            "location": None,
            "opening_hours": None,
            "tags": None,
        }
        for i in range(1, 6)
    ]
    fake_sb = _FakeSupabaseClient(pois=dn_rows)
    monkeypatch.setattr(pois_router, "get_supabase_client", lambda: fake_sb)

    res = client.get("/api/pois/", params={"city": "Hội An", "limit": 5})
    assert res.status_code == 200
    body = res.json()
    assert body["count"] == 5
    assert body["resolved_sub_area"] == "Hội An"
    assert all(p["sub_area"] == "Hội An" for p in body["data"])


def test_v1_patch_item_v2_only_fields_and_slim_put_days_supabase_hydration(monkeypatch):
    """
    Regression tests for Supabase v1 schema edge cases:
    1. PATCH /api/trips/{id}/items/{item_id} with ONLY v2 fields (`is_locked`, `actual_start`)
       on a v1 DB trip WITHOUT a pre-existing local cache must succeed (200) and persist across GET.
    2. Slim PUT /api/trips/{id}/days (omitting `poi` blob) on a DB trip must hydrate POIs from
       Supabase (NOT local fallback) and persist cleanly to DB (`persisted_to_db=True`).
    """
    from app.routers import trips as trips_router

    v1_pois = [
        {
            "id": 601,
            "name": "Hồ Hoàn Kiếm",
            "category": "tourism",
            "city": "Hà Nội",
            "address": "Hoàn Kiếm, Hà Nội",
            "location": None,
            "opening_hours": None,
            "tags": None,
            "avg_duration_minutes": 60,
            "avg_cost_usd": 0.0,
            "rating": 4.8,
        },
        {
            "id": 602,
            "name": "Văn Miếu - Quốc Tử Giám",
            "category": "tourism",
            "city": "Hà Nội",
            "address": "Đống Đa, Hà Nội",
            "location": None,
            "opening_hours": None,
            "tags": None,
            "avg_duration_minutes": 75,
            "avg_cost_usd": 2.0,
            "rating": 4.8,
        },
    ]
    v1_sb = _FakeSupabaseClient(pois=v1_pois, v1_schema=True)
    trip_id = "22222222-2222-4222-8222-222222222222"
    v1_sb.tables["trips"].append({"id": trip_id, "title": "V1 Trip", "city": "TP. Hà Nội", "status": "planned"})
    v1_sb.tables["itinerary_days"].append({"id": 10, "trip_id": trip_id, "day_number": 1})
    v1_sb.tables["itinerary_items"].append(
        {
            "id": 100,
            "day_id": 10,
            "poi_id": 601,
            "visit_order": 1,
            "planned_start": "08:30",
            "planned_end": "09:30",
            "travel_time_to_prev_minutes": 0,
            "status": "planned",
        }
    )
    monkeypatch.setattr(trips_router, "get_supabase_client", lambda: v1_sb)

    try:
        # 1. No local fallback file exists yet; patch ONLY v2 fields (`is_locked`, `actual_start`)
        assert get_fallback_trip(trip_id) is None
        patch_res = client.patch(
            f"/api/trips/{trip_id}/items/100",
            json={"is_locked": True, "actual_start": "08:40"},
        )
        assert patch_res.status_code == 200, patch_res.text
        assert patch_res.json()["item"]["is_locked"] is True
        assert patch_res.json()["item"]["actual_start"] == "08:40"

        # Subsequent GET merges v2 fields from local cache seamlessly
        get_res = client.get(f"/api/trips/{trip_id}")
        assert get_res.status_code == 200, get_res.text
        item0 = get_res.json()["days"][0]["items"][0]
        assert item0["is_locked"] is True
        assert item0["actual_start"] == "08:40"

        # 2. Remove local cache and send slim PUT /days omitting `poi` blob for POI #602
        FALLBACK_TRIPS.pop(trip_id, None)
        fp = FALLBACK_TRIPS_DIR / f"{trip_id}.json"
        if fp.exists():
            fp.unlink()

        put_res = client.put(
            f"/api/trips/{trip_id}/days",
            json={
                "days": [
                    {
                        "id": 10,
                        "day_number": 1,
                        "items": [
                            {"poi_id": 601, "visit_order": 1, "planned_start": "08:30", "planned_end": "09:30"},
                            {"poi_id": 602, "visit_order": 2, "planned_start": "10:00", "planned_end": "11:15"},
                        ],
                    }
                ]
            },
        )
        assert put_res.status_code == 200, put_res.text
        put_body = put_res.json()
        assert put_body["persisted_to_db"] is True
        assert len(v1_sb.tables["itinerary_items"]) == 2
        assert all(it["poi"]["_data_source"] == "supabase" for it in put_body["days"][0]["items"])
    finally:
        FALLBACK_TRIPS.pop(trip_id, None)
        fp = FALLBACK_TRIPS_DIR / f"{trip_id}.json"
        if fp.exists():
            fp.unlink()
