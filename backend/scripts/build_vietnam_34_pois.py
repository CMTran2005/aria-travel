#!/usr/bin/env python3
"""
ETL Pipeline for Vietnam 34 Provinces (2025 Resolution 202/2025/QH15) — 1,020 POIs Dataset.

Usage:
  python scripts/build_vietnam_34_pois.py                   # Build JSON dataset
  python scripts/build_vietnam_34_pois.py --verify          # Verify dataset integrity
  python scripts/build_vietnam_34_pois.py --enrich-osm      # Optional Overpass/OSM cross-check
  python scripts/build_vietnam_34_pois.py --backup-existing backup_pois.json  # Backup existing Supabase pois table
  python scripts/build_vietnam_34_pois.py --seed-supabase   # Upsert all 1,020 POIs to Supabase (guarded against legacy duplicates)
  python scripts/build_vietnam_34_pois.py --seed-supabase --with-embeddings
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Ensure backend root is importable when invoked as `python scripts/build_vietnam_34_pois.py`
BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.data.vietnam_provinces_2025 import (  # noqa: E402
    VIETNAM_PROVINCES_2025,
    get_province_by_code,
)
from scripts.poi_catalog.central_north_provinces import CENTRAL_NORTH_PROVINCES_POIS  # noqa: E402
from scripts.poi_catalog.central_south_provinces import CENTRAL_SOUTH_PROVINCES_POIS  # noqa: E402
from scripts.poi_catalog.north_delta_provinces import NORTH_DELTA_PROVINCES_POIS  # noqa: E402
from scripts.poi_catalog.north_midland_provinces import NORTH_MIDLAND_PROVINCES_POIS  # noqa: E402
from scripts.poi_catalog.north_mountain_provinces import NORTH_MOUNTAIN_PROVINCES_POIS  # noqa: E402
from scripts.poi_catalog.south_provinces import SOUTH_PROVINCES_POIS  # noqa: E402

OUTPUT_JSON_PATH = BACKEND_ROOT / "data" / "vietnam_34_provinces_pois.json"

DAYS_OF_WEEK = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# Realistic opening hours & best time slots per venue profile
HOURS_PROFILES: Dict[str, Tuple[List[str], List[str]]] = {
    "museum": (["07:30", "17:00"], ["morning", "afternoon"]),
    "heritage": (["07:00", "17:30"], ["morning", "afternoon"]),
    "pagoda": (["06:00", "18:00"], ["morning", "afternoon"]),
    "nature": (["06:00", "17:30"], ["morning", "afternoon"]),
    "beach": (["05:30", "18:30"], ["morning", "afternoon"]),
    "park": (["06:00", "21:00"], ["morning", "afternoon", "evening"]),
    "sunset": (["06:00", "19:00"], ["afternoon", "evening"]),
    "morning_food": (["06:00", "13:30"], ["morning", "noon"]),
    "meal": (["10:00", "21:30"], ["noon", "evening"]),
    "all_day_food": (["06:30", "21:30"], ["morning", "noon", "evening"]),
    "seafood": (["10:00", "22:00"], ["noon", "evening"]),
    "cafe": (["07:00", "22:00"], ["morning", "afternoon", "evening"]),
    "market_day": (["06:00", "18:00"], ["morning", "afternoon"]),
    "night_market": (["17:30", "22:30"], ["evening"]),
    "nightlife": (["17:00", "23:00"], ["evening"]),
    "craft": (["08:00", "17:30"], ["morning", "afternoon"]),
    "resort": (["07:30", "20:00"], ["morning", "afternoon", "evening"]),
}


def _compute_price_tier(cost_usd: float) -> int:
    if cost_usd <= 3.0:
        return 1
    if cost_usd <= 12.0:
        return 2
    if cost_usd <= 28.0:
        return 3
    return 4


def _build_opening_hours(profile: str) -> Tuple[Dict[str, List[str]], List[str]]:
    if profile in HOURS_PROFILES:
        hours_pair, best_slots = HOURS_PROFILES[profile]
    elif "-" in profile and len(profile) == 11:
        start_s, end_s = profile.split("-", 1)
        hours_pair = [start_s, end_s]
        best_slots = ["morning", "afternoon"]
    else:
        hours_pair = ["07:30", "18:00"]
        best_slots = ["morning", "afternoon"]

    oh = {day: list(hours_pair) for day in DAYS_OF_WEEK}
    return oh, list(best_slots)


def _merge_all_catalogs() -> Dict[str, List[Tuple[Any, ...]]]:
    merged: Dict[str, List[Tuple[Any, ...]]] = {}
    for module_dict in (
        NORTH_DELTA_PROVINCES_POIS,
        NORTH_MIDLAND_PROVINCES_POIS,
        NORTH_MOUNTAIN_PROVINCES_POIS,
        CENTRAL_NORTH_PROVINCES_POIS,
        CENTRAL_SOUTH_PROVINCES_POIS,
        SOUTH_PROVINCES_POIS,
    ):
        for code, entries in module_dict.items():
            if code in merged:
                raise ValueError(f"Duplicate province code across catalog modules: {code}")
            merged[code] = entries
    return merged


def build_dataset(enrich_osm: bool = False) -> List[Dict[str, Any]]:
    catalog = _merge_all_catalogs()
    all_pois: List[Dict[str, Any]] = []
    running_id = 1

    osm_lookup: Dict[str, Dict[str, Tuple[float, float]]] = {}
    if enrich_osm:
        from app.services.osm_fetcher import fetch_pois_osm

        print("[ETL] Running optional OSM enrichment check...")
        for prov in VIETNAM_PROVINCES_2025[:6]:
            try:
                osm_rows = fetch_pois_osm(city=prov["short_name"], category="tourism")
                osm_lookup[prov["code"]] = {
                    (r.get("name") or "").strip().lower(): (float(r["latitude"]), float(r["longitude"]))
                    for r in osm_rows
                    if r.get("name") and r.get("latitude") and r.get("longitude")
                }
            except Exception as exc:
                print(f"  - OSM skip for {prov['name']}: {exc}")

    for prov in VIETNAM_PROVINCES_2025:
        code = prov["code"]
        city_name = prov["name"]
        entries = catalog.get(code, [])
        if not entries:
            raise ValueError(f"Missing catalog entries for province: {code} ({city_name})")

        prov_osm = osm_lookup.get(code, {})
        for idx, row in enumerate(entries, start=1):
            (
                name,
                sub_area,
                category,
                lat,
                lon,
                indoor_outdoor,
                hours_profile,
                dur_min,
                cost_usd,
                rating,
                tags,
                description_vi,
            ) = row

            # Optional coordinate cross-check with OSM if exact name matches
            osm_match = prov_osm.get(name.strip().lower())
            if osm_match:
                min_lat, min_lon, max_lat, max_lon = prov["bbox"]
                if min_lat <= osm_match[0] <= max_lat and min_lon <= osm_match[1] <= max_lon:
                    lat, lon = osm_match

            opening_hours, best_time_slots = _build_opening_hours(hours_profile)
            is_meal_spot = category == "amenity=restaurant"
            price_tier = _compute_price_tier(float(cost_usd))
            external_id = f"vn2025_{code}_{idx:02d}"

            address = f"{sub_area}, {city_name}" if sub_area.lower() not in city_name.lower() else city_name

            all_pois.append(
                {
                    "id": running_id,
                    "external_id": external_id,
                    "name": name,
                    "category": category,
                    "city": city_name,
                    "province_code": code,
                    "sub_area": sub_area,
                    "address": address,
                    "latitude": round(float(lat), 6),
                    "longitude": round(float(lon), 6),
                    "opening_hours": opening_hours,
                    "avg_duration_minutes": int(dur_min),
                    "avg_cost_usd": round(float(cost_usd), 2),
                    "rating": round(float(rating), 2),
                    "tags": list(tags),
                    "indoor_outdoor": indoor_outdoor,
                    "best_time_slots": best_time_slots,
                    "is_meal_spot": is_meal_spot,
                    "price_tier": price_tier,
                    "description_vi": description_vi,
                    "source": "curated_vn2025",
                }
            )
            running_id += 1

    OUTPUT_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(all_pois, f, ensure_ascii=False, indent=2)

    print(f"[ETL] Generated {len(all_pois)} POIs across {len(VIETNAM_PROVINCES_2025)} provinces -> {OUTPUT_JSON_PATH}")
    return all_pois


def verify_dataset(path: Path = OUTPUT_JSON_PATH) -> bool:
    errors: List[str] = []

    if not path.exists():
        print(f"[VERIFY FAIL] Dataset file not found: {path}")
        return False

    with open(path, "r", encoding="utf-8") as f:
        pois = json.load(f)

    if not isinstance(pois, list):
        print("[VERIFY FAIL] Dataset root must be a JSON list.")
        return False

    expected_provinces = {p["name"]: p for p in VIETNAM_PROVINCES_2025}
    if len(expected_provinces) != 34:
        errors.append(f"Expected 34 canonical provinces, found {len(expected_provinces)}")

    if len(pois) != 1020:
        errors.append(f"Expected exactly 1,020 POIs (34 x 30), found {len(pois)}")

    ext_ids = set()
    city_names_seen: Counter = Counter()
    city_poi_names = set()
    indoor_counts: Counter = Counter()
    outdoor_counts: Counter = Counter()
    meal_counts: Counter = Counter()
    evening_counts: Counter = Counter()

    valid_io = {"indoor", "outdoor", "both"}
    valid_slots = {"morning", "noon", "afternoon", "evening"}

    for idx, p in enumerate(pois):
        ext_id = p.get("external_id")
        city = p.get("city")
        name = p.get("name")

        if not ext_id:
            errors.append(f"POI #{idx} missing external_id")
        elif ext_id in ext_ids:
            errors.append(f"Duplicate external_id: {ext_id}")
        else:
            ext_ids.add(ext_id)

        if city not in expected_provinces:
            errors.append(f"POI {ext_id} has unknown city: {city}")
            continue

        city_names_seen[city] += 1
        pair = (city, (name or "").strip().lower())
        if pair in city_poi_names:
            errors.append(f"Duplicate POI name in {city}: {name}")
        city_poi_names.add(pair)

        # Coordinates inside province bbox
        prov = expected_provinces[city]
        min_lat, min_lon, max_lat, max_lon = prov["bbox"]
        lat = p.get("latitude")
        lon = p.get("longitude")
        if lat is None or lon is None or not (min_lat <= lat <= max_lat and min_lon <= lon <= max_lon):
            errors.append(
                f"POI {ext_id} ({name}) coords ({lat}, {lon}) outside {city} bbox {prov['bbox']}"
            )

        # Opening hours check
        oh = p.get("opening_hours")
        if not isinstance(oh, dict) or not all(d in oh and len(oh[d]) == 2 for d in DAYS_OF_WEEK):
            errors.append(f"POI {ext_id} has invalid opening_hours")

        # Indoor/outdoor
        io = p.get("indoor_outdoor")
        if io not in valid_io:
            errors.append(f"POI {ext_id} invalid indoor_outdoor: {io}")
        if io in ("indoor", "both"):
            indoor_counts[city] += 1
        if io in ("outdoor", "both"):
            outdoor_counts[city] += 1

        # Best time slots
        slots = p.get("best_time_slots")
        if not isinstance(slots, list) or not slots or not set(slots).issubset(valid_slots):
            errors.append(f"POI {ext_id} invalid best_time_slots: {slots}")
        if isinstance(slots, list) and "evening" in slots:
            evening_counts[city] += 1

        if p.get("is_meal_spot"):
            meal_counts[city] += 1

        # Required metadata
        if not p.get("sub_area"):
            errors.append(f"POI {ext_id} missing sub_area")
        if not p.get("description_vi") or len(p["description_vi"]) < 20:
            errors.append(f"POI {ext_id} missing or too-short description_vi")
        if not isinstance(p.get("tags"), list) or len(p["tags"]) < 2:
            errors.append(f"POI {ext_id} must have at least 2 tags")
        if not (1 <= int(p.get("price_tier", 0)) <= 4):
            errors.append(f"POI {ext_id} invalid price_tier: {p.get('price_tier')}")
        if not (15 <= int(p.get("avg_duration_minutes", 0)) <= 360):
            errors.append(f"POI {ext_id} invalid avg_duration_minutes: {p.get('avg_duration_minutes')}")

    # Per-province balance assertions
    for city in expected_provinces:
        cnt = city_names_seen[city]
        if cnt != 30:
            errors.append(f"Province '{city}' has {cnt} POIs (expected 30)")
        if indoor_counts[city] < 8:
            errors.append(f"Province '{city}' has too few indoor/both POIs ({indoor_counts[city]} < 8)")
        if outdoor_counts[city] < 8:
            errors.append(f"Province '{city}' has too few outdoor/both POIs ({outdoor_counts[city]} < 8)")
        if meal_counts[city] < 5:
            errors.append(f"Province '{city}' has too few meal spots ({meal_counts[city]} < 5)")
        if evening_counts[city] < 4:
            errors.append(f"Province '{city}' has too few evening spots ({evening_counts[city]} < 4)")

    if errors:
        print(f"[VERIFY FAIL] Found {len(errors)} issue(s):")
        for err in errors[:30]:
            print(f"  - {err}")
        if len(errors) > 30:
            print(f"  ... and {len(errors) - 30} more.")
        return False

    print("[VERIFY PASS] Vietnam 34 Provinces (2025) POI Dataset is 100% valid!")
    print(f"  - Provinces covered : {len(city_names_seen)} / 34")
    print(f"  - Total POIs        : {len(pois)} (30 per province)")
    print(f"  - Unique external_id: {len(ext_ids)}")
    print(f"  - Meal spots total  : {sum(meal_counts.values())}")
    print(f"  - Min indoor/prov   : {min(indoor_counts.values())}")
    print(f"  - Min outdoor/prov  : {min(outdoor_counts.values())}")
    print(f"  - Min evening/prov  : {min(evening_counts.values())}")
    return True


def backup_existing_pois(output_path: Path, client: Any = None) -> int:
    """
    Export all rows currently in Supabase `pois` (including hand-edited coordinates
    decoded from WKB `location` into `latitude` & `longitude`) to a JSON backup file.
    """
    from app.core.geo import parse_wkb_point
    from app.core.supabase import get_supabase_client

    sb = client if client is not None else get_supabase_client()
    if sb is None:
        print("[BACKUP ABORT] Supabase credentials are not configured in backend/.env.")
        sys.exit(1)

    rows: List[Dict[str, Any]] = []
    offset = 0
    page_size = 1000
    while True:
        res = sb.table("pois").select("*").order("id").range(offset, offset + page_size - 1).execute()
        batch = res.data or []
        for row in batch:
            rec = dict(row)
            lat_lon = parse_wkb_point(rec.get("location")) if rec.get("location") else None
            if lat_lon:
                rec["latitude"], rec["longitude"] = lat_lon
            rows.append(rec)
        if len(batch) < page_size:
            break
        offset += page_size

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)

    print(f"[BACKUP DONE] Exported {len(rows)} existing POIs from Supabase -> {output_path}")
    return len(rows)


def count_legacy_pois_without_external_id(client: Any) -> int:
    """Return the number of rows in Supabase `pois` whose `external_id` is NULL."""
    res = client.table("pois").select("id", count="exact").is_("external_id", "null").limit(1).execute()
    if getattr(res, "count", None) is not None:
        return int(res.count)
    return len(res.data or [])


def seed_supabase(
    path: Path = OUTPUT_JSON_PATH,
    with_embeddings: bool = False,
    client: Any = None,
    exit_on_guard: bool = True,
) -> bool:
    from app.core.config import settings
    from app.core.supabase import get_supabase_client

    sb = client if client is not None else get_supabase_client()
    if sb is None:
        print("[SEED ABORT] Supabase credentials are not configured in backend/.env.")
        if exit_on_guard:
            sys.exit(1)
        return False

    # Safety guard: prevent duplicating legacy v1 POIs (which have external_id IS NULL)
    legacy_count = count_legacy_pois_without_external_id(sb)
    if legacy_count > 0:
        print(
            "[SEED ABORT — DUPLICATE PROTECTION]\n"
            f"  Detected {legacy_count} existing row(s) in Supabase `pois` with `external_id IS NULL`.\n"
            "  Running `upsert(..., on_conflict='external_id')` would NOT replace those rows and would\n"
            "  duplicate the table (~2,040 POIs), breaking existing IDs and hand-edited coordinates.\n"
            "  Safe workflow:\n"
            "    1. Export current table first:\n"
            "       python scripts/build_vietnam_34_pois.py --backup-existing backup_pois.json\n"
            "    2. Apply v2 migration & clean/migrate legacy rows deliberately before re-seeding."
        )
        if exit_on_guard:
            sys.exit(1)
        return False

    if not path.exists():
        print("[SEED] Dataset file missing — building first...")
        build_dataset()

    with open(path, "r", encoding="utf-8") as f:
        pois = json.load(f)

    embeddings: Optional[List[List[float]]] = None
    if with_embeddings:
        try:
            from app.services.embedding_service import EmbeddingService

            print(f"[SEED] Computing 384-dim embeddings via EmbeddingService ({settings.EMBEDDING_MODEL})...")
            emb_service = EmbeddingService(
                model_name=settings.EMBEDDING_MODEL,
                allow_download=True,
            )
            embeddings = emb_service.embed_pois(pois, use_cache=False)
            print(
                f"[SEED] Generated {len(embeddings)} embeddings "
                f"(backend={emb_service.backend}, model={emb_service.active_model_name})."
            )
        except Exception as exc:
            print(f"[SEED WARNING] Could not generate embeddings ({exc}); seeding without embedding column.")
            embeddings = None

    batch_size = 50
    upserted = 0
    for start in range(0, len(pois), batch_size):
        batch = pois[start : start + batch_size]
        records = []
        for offset, p in enumerate(batch):
            rec: Dict[str, Any] = {
                "external_id": p["external_id"],
                "name": p["name"],
                "category": p["category"],
                "location": f"SRID=4326;POINT({p['longitude']} {p['latitude']})",
                "address": p["address"],
                "city": p["city"],
                "sub_area": p["sub_area"],
                "opening_hours": p["opening_hours"],
                "avg_duration_minutes": p["avg_duration_minutes"],
                "avg_cost_usd": p["avg_cost_usd"],
                "rating": p["rating"],
                "tags": p["tags"],
                "indoor_outdoor": p["indoor_outdoor"],
                "best_time_slots": p["best_time_slots"],
                "is_meal_spot": p["is_meal_spot"],
                "price_tier": p["price_tier"],
                "description_vi": p["description_vi"],
                "source": p["source"],
            }
            if embeddings is not None:
                rec["embedding"] = embeddings[start + offset]
            records.append(rec)

        sb.table("pois").upsert(records, on_conflict="external_id").execute()
        upserted += len(records)
        print(f"[SEED] Upserted {upserted}/{len(pois)} POIs...")

    print(f"[SEED DONE] Successfully upserted {upserted} POIs into Supabase.")
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Build, verify, and seed Vietnam 34-province (1,020 POIs) dataset.")
    parser.add_argument("--verify", action="store_true", help="Verify dataset integrity and exit with status code.")
    parser.add_argument("--enrich-osm", action="store_true", help="Optionally cross-check coordinates via OSM Overpass.")
    parser.add_argument(
        "--backup-existing",
        type=str,
        default=None,
        metavar="FILE_JSON",
        help="Export all existing Supabase `pois` rows (with decoded lat/lon) to a JSON backup file.",
    )
    parser.add_argument("--seed-supabase", action="store_true", help="Upsert dataset into Supabase `pois` table.")
    parser.add_argument("--with-embeddings", action="store_true", help="Generate 384-dim FastEmbed vectors when seeding.")
    args = parser.parse_args()

    if args.backup_existing:
        backup_existing_pois(Path(args.backup_existing))
        if not args.verify and not args.enrich_osm and not args.seed_supabase:
            sys.exit(0)

    if args.verify and not args.enrich_osm and not args.seed_supabase:
        if not OUTPUT_JSON_PATH.exists():
            build_dataset()
        ok = verify_dataset()
        sys.exit(0 if ok else 1)

    build_dataset(enrich_osm=args.enrich_osm)
    ok = verify_dataset()
    if not ok:
        sys.exit(1)

    if args.seed_supabase:
        seed_supabase(with_embeddings=args.with_embeddings)


if __name__ == "__main__":
    main()
