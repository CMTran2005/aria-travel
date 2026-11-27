import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.data.vietnam_provinces_2025 import normalize_place_text, resolve_province

# Local JSON storage directory for offline persistent trips & user interactions
DATA_ROOT = Path(__file__).resolve().parent.parent.parent / "data"
DATA_DIR = DATA_ROOT / "fallback_trips"
DATA_DIR.mkdir(parents=True, exist_ok=True)

INTERACTIONS_DIR = DATA_ROOT / "user_interactions"
INTERACTIONS_DIR.mkdir(parents=True, exist_ok=True)

REPLAN_EVENTS_DIR = DATA_ROOT / "replan_events"
REPLAN_EVENTS_DIR.mkdir(parents=True, exist_ok=True)

REPLAN_PROPOSALS_DIR = DATA_ROOT / "replan_proposals"
REPLAN_PROPOSALS_DIR.mkdir(parents=True, exist_ok=True)

COPILOT_MESSAGES_DIR = DATA_ROOT / "copilot_messages"
COPILOT_MESSAGES_DIR.mkdir(parents=True, exist_ok=True)

DATASET_PATH = DATA_ROOT / "vietnam_34_provinces_pois.json"

INTERACTION_ACTION_WEIGHTS: Dict[str, float] = {
    "liked": 1.5,
    "locked": 1.3,
    "visited": 1.2,
    "added": 1.0,
    "skipped": -1.2,
    "removed": -1.5,
}
VALID_INTERACTION_ACTIONS = tuple(INTERACTION_ACTION_WEIGHTS.keys())

# In-memory cache synced with disk
FALLBACK_TRIPS: Dict[str, Dict[str, Any]] = {}
LOCAL_USER_INTERACTIONS: Dict[str, Dict[str, Any]] = {}
PENDING_REPLAN_PROPOSALS: Dict[str, Dict[str, Any]] = {}
LOCAL_REPLAN_EVENTS: Dict[str, List[Dict[str, Any]]] = {}
LOCAL_COPILOT_MESSAGES: Dict[str, List[Dict[str, Any]]] = {}
_LOCAL_POIS_CACHE: Optional[List[Dict[str, Any]]] = None
_LOCAL_POIS_BY_ID: Dict[int, Dict[str, Any]] = {}
_LOCAL_POIS_BY_EXT_ID: Dict[str, Dict[str, Any]] = {}
_LOCAL_POIS_BY_CITY_NAME: Dict[str, Dict[str, Any]] = {}


def _load_persisted_trips() -> None:
    try:
        for file in DATA_DIR.glob("*.json"):
            try:
                with open(file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if data and "id" in data:
                        FALLBACK_TRIPS[data["id"]] = data
            except Exception:
                pass
    except Exception:
        pass


_load_persisted_trips()


def get_all_local_pois(force_reload: bool = False) -> List[Dict[str, Any]]:
    """Load and cache the standardized 1,020-POI Vietnam 34-province dataset."""
    global _LOCAL_POIS_CACHE, _LOCAL_POIS_BY_ID, _LOCAL_POIS_BY_EXT_ID, _LOCAL_POIS_BY_CITY_NAME

    if _LOCAL_POIS_CACHE is not None and not force_reload:
        return _LOCAL_POIS_CACHE

    pois: List[Dict[str, Any]] = []
    if DATASET_PATH.exists():
        try:
            with open(DATASET_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
                if isinstance(raw, list):
                    pois = raw
        except Exception as exc:
            print(f"[FallbackStore] Failed to load {DATASET_PATH}: {exc}")

    _LOCAL_POIS_CACHE = pois
    _LOCAL_POIS_BY_ID = {int(p["id"]): p for p in pois if p.get("id") is not None}
    _LOCAL_POIS_BY_EXT_ID = {
        str(p["external_id"]).strip().lower(): p
        for p in pois
        if p.get("external_id")
    }
    _LOCAL_POIS_BY_CITY_NAME = {
        f"{normalize_place_text(str(p.get('city') or ''))}|{normalize_place_text(str(p.get('name') or ''))}": p
        for p in pois
        if p.get("name")
    }
    return _LOCAL_POIS_CACHE


def get_local_poi_by_id(poi_id: int) -> Optional[Dict[str, Any]]:
    get_all_local_pois()
    return _LOCAL_POIS_BY_ID.get(int(poi_id))


_V2_ENRICH_FIELDS = (
    "sub_area",
    "indoor_outdoor",
    "best_time_slots",
    "is_meal_spot",
    "price_tier",
    "description_vi",
    "opening_hours",
)


def enrich_poi_with_v2_metadata(poi: Dict[str, Any]) -> Dict[str, Any]:
    """
    Backfill missing v2 metadata fields (`sub_area`, `indoor_outdoor`, `best_time_slots`,
    `is_meal_spot`, `price_tier`, `description_vi`) from the standardized 1,020-POI
    dataset when reading from a Supabase instance that hasn't applied the v2 migration yet.
    Existing non-empty values on `poi` are always preserved.
    """
    if not isinstance(poi, dict):
        return poi

    needs_enrich = any(poi.get(f) is None for f in _V2_ENRICH_FIELDS)
    if not needs_enrich:
        return poi

    get_all_local_pois()
    match: Optional[Dict[str, Any]] = None

    ext_id = str(poi.get("external_id") or "").strip().lower()
    if ext_id and ext_id in _LOCAL_POIS_BY_EXT_ID:
        match = _LOCAL_POIS_BY_EXT_ID[ext_id]

    if match is None and poi.get("name"):
        key = f"{normalize_place_text(str(poi.get('city') or ''))}|{normalize_place_text(str(poi.get('name') or ''))}"
        match = _LOCAL_POIS_BY_CITY_NAME.get(key)

    if match is None and poi.get("id") is not None:
        try:
            cand = _LOCAL_POIS_BY_ID.get(int(poi["id"]))
            if cand and (
                not poi.get("name")
                or normalize_place_text(str(cand.get("name") or ""))
                == normalize_place_text(str(poi.get("name") or ""))
            ):
                match = cand
        except (TypeError, ValueError):
            pass

    if not match:
        return poi

    enriched = dict(poi)
    for field in _V2_ENRICH_FIELDS:
        if enriched.get(field) is None and match.get(field) is not None:
            enriched[field] = match[field]
    return enriched


def save_fallback_trip(trip_id: str, trip_data: Dict[str, Any]) -> None:
    FALLBACK_TRIPS[trip_id] = trip_data
    try:
        filepath = DATA_DIR / f"{trip_id}.json"
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(trip_data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[FallbackStore] Failed to write trip {trip_id} to disk: {e}")


def get_fallback_trip(trip_id: str) -> Optional[Dict[str, Any]]:
    if trip_id in FALLBACK_TRIPS:
        return FALLBACK_TRIPS[trip_id]

    try:
        filepath = DATA_DIR / f"{trip_id}.json"
        if filepath.exists():
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
                if data:
                    FALLBACK_TRIPS[trip_id] = data
                    return data
    except Exception:
        pass

    return None


def get_curated_pois_for_city(
    city: Optional[str],
    sub_area: Optional[str] = None,
    strict_sub_area: bool = False,
) -> List[Dict[str, Any]]:
    """
    Retrieve POIs from the 1,020-POI dataset matching a 2025 province or alias
    (e.g. 'Hội An' -> 'TP. Đà Nẵng' with sub_area priority 'Hội An').
    NEVER falls back to Hoi An or another unrelated province on unknown cities.
    """
    all_pois = get_all_local_pois()
    if not city or not city.strip():
        return [dict(p) for p in all_pois]

    resolved = resolve_province(city)
    target_city = resolved["city"] if resolved else city.strip()
    target_sub = sub_area or (resolved.get("sub_area") if resolved else None)

    norm_city = normalize_place_text(target_city)
    norm_sub = normalize_place_text(target_sub) if target_sub else ""

    city_matches: List[Dict[str, Any]] = []
    for p in all_pois:
        p_city_norm = normalize_place_text(p.get("city", ""))
        if p_city_norm == norm_city:
            city_matches.append(dict(p))

    if not city_matches:
        # Try direct sub_area match if caller passed a very specific local area
        raw_norm = normalize_place_text(city)
        for p in all_pois:
            if raw_norm and raw_norm in normalize_place_text(p.get("sub_area", "")):
                city_matches.append(dict(p))

    if not city_matches:
        return []

    if norm_sub:
        sub_first = []
        others = []
        for p in city_matches:
            p_sub = normalize_place_text(p.get("sub_area", ""))
            if p_sub and (norm_sub in p_sub or p_sub in norm_sub):
                sub_first.append(p)
            else:
                others.append(p)
        if strict_sub_area and sub_first:
            return sub_first
        # Prioritize matched sub_area while keeping province POIs available for longer multi-day trips
        return sub_first + others

    return city_matches


def _safe_user_filename(user_id: str) -> str:
    raw = (user_id or "anonymous").strip()
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", raw)[:60] or "anonymous"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"{cleaned}_{digest}"


def compute_preferences_from_interactions(
    interactions: List[Dict[str, Any]],
    poi_lookup: Optional[Dict[int, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Aggregate a user's POI interaction history into a structured preference profile
    (suitable for both Supabase `profiles.preferences` JSONB and Stage 2 feedback scoring).
    """
    poi_affinities: Dict[str, float] = {}
    tag_scores: Dict[str, float] = {}
    category_scores: Dict[str, float] = {}
    price_tier_scores: Dict[str, float] = {}
    indoor_outdoor_scores: Dict[str, float] = {}
    liked_set: List[int] = []
    liked_seen: set[int] = set()

    for rec in interactions:
        action = str(rec.get("action") or "").strip().lower()
        default_w = INTERACTION_ACTION_WEIGHTS.get(action, 0.0)
        try:
            weight = float(rec.get("weight")) if rec.get("weight") is not None else default_w
        except (TypeError, ValueError):
            weight = default_w

        poi_id_raw = rec.get("poi_id")
        if poi_id_raw is None:
            continue
        try:
            poi_id = int(poi_id_raw)
        except (TypeError, ValueError):
            continue

        pid_key = str(poi_id)
        poi_affinities[pid_key] = round(poi_affinities.get(pid_key, 0.0) + weight, 3)

        if action == "liked" and poi_id not in liked_seen:
            liked_seen.add(poi_id)
            liked_set.append(poi_id)
        elif action in ("removed", "skipped") and poi_id in liked_seen:
            liked_seen.discard(poi_id)
            liked_set = [x for x in liked_set if x != poi_id]

        poi_meta = rec.get("poi") or (poi_lookup.get(poi_id) if poi_lookup else None) or get_local_poi_by_id(poi_id)
        if not isinstance(poi_meta, dict):
            continue

        cat = str(poi_meta.get("category") or "").strip().lower()
        if cat:
            category_scores[cat] = round(category_scores.get(cat, 0.0) + weight, 3)

        for tag in poi_meta.get("tags") or []:
            t_norm = str(tag).strip().lower()
            if t_norm:
                tag_scores[t_norm] = round(tag_scores.get(t_norm, 0.0) + weight, 3)

        tier = poi_meta.get("price_tier")
        if tier is not None:
            try:
                t_key = str(int(tier))
                price_tier_scores[t_key] = round(price_tier_scores.get(t_key, 0.0) + weight, 3)
            except (TypeError, ValueError):
                pass

        io = str(poi_meta.get("indoor_outdoor") or "").strip().lower()
        if io in ("indoor", "outdoor", "both"):
            indoor_outdoor_scores[io] = round(indoor_outdoor_scores.get(io, 0.0) + weight, 3)

    top_tags = [
        tag for tag, score in sorted(tag_scores.items(), key=lambda kv: kv[1], reverse=True)
        if score > 0
    ][:8]
    top_categories = [
        cat for cat, score in sorted(category_scores.items(), key=lambda kv: kv[1], reverse=True)
        if score > 0
    ][:5]

    preferred_price_tier: Optional[int] = None
    positive_tiers = [(int(k), v) for k, v in price_tier_scores.items() if v > 0]
    if positive_tiers:
        positive_tiers.sort(key=lambda kv: kv[1], reverse=True)
        preferred_price_tier = positive_tiers[0][0]

    return {
        "interaction_count": len(interactions),
        "poi_affinities": poi_affinities,
        "tag_scores": tag_scores,
        "category_scores": category_scores,
        "price_tier_scores": price_tier_scores,
        "indoor_outdoor_scores": indoor_outdoor_scores,
        "top_tags": top_tags,
        "top_categories": top_categories,
        "preferred_price_tier": preferred_price_tier,
        "liked_poi_ids": liked_set,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def _load_local_user_bucket(user_id: str) -> Dict[str, Any]:
    if user_id in LOCAL_USER_INTERACTIONS:
        return LOCAL_USER_INTERACTIONS[user_id]

    filepath = INTERACTIONS_DIR / f"{_safe_user_filename(user_id)}.json"
    if filepath.exists():
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    LOCAL_USER_INTERACTIONS[user_id] = data
                    return data
        except Exception:
            pass

    bucket: Dict[str, Any] = {
        "user_id": user_id,
        "interactions": [],
        "preferences": compute_preferences_from_interactions([]),
    }
    LOCAL_USER_INTERACTIONS[user_id] = bucket
    return bucket


def _save_local_user_bucket(user_id: str, bucket: Dict[str, Any]) -> None:
    LOCAL_USER_INTERACTIONS[user_id] = bucket
    try:
        filepath = INTERACTIONS_DIR / f"{_safe_user_filename(user_id)}.json"
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(bucket, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"[FallbackStore] Failed to save interactions for '{user_id}': {exc}")


def record_local_interaction(
    user_id: str,
    poi_id: int,
    action: str,
    trip_id: Optional[str] = None,
    weight: Optional[float] = None,
    poi: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Record a user-POI interaction locally and recompute learned user preferences.
    """
    action_clean = str(action).strip().lower()
    if action_clean not in INTERACTION_ACTION_WEIGHTS:
        raise ValueError(f"Unsupported interaction action: {action}")

    eff_weight = float(weight) if weight is not None else INTERACTION_ACTION_WEIGHTS[action_clean]
    poi_meta = poi if isinstance(poi, dict) else get_local_poi_by_id(int(poi_id))

    slim_poi = None
    if isinstance(poi_meta, dict):
        slim_poi = {
            "id": int(poi_meta.get("id", poi_id)),
            "name": poi_meta.get("name"),
            "category": poi_meta.get("category"),
            "tags": list(poi_meta.get("tags") or []),
            "price_tier": poi_meta.get("price_tier"),
            "indoor_outdoor": poi_meta.get("indoor_outdoor"),
            "city": poi_meta.get("city"),
        }

    bucket = _load_local_user_bucket(user_id)
    interactions: List[Dict[str, Any]] = list(bucket.get("interactions") or [])

    record = {
        "user_id": user_id,
        "poi_id": int(poi_id),
        "trip_id": trip_id,
        "action": action_clean,
        "weight": round(eff_weight, 3),
        "poi": slim_poi,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    interactions.append(record)
    # Keep latest 500 interactions per user
    if len(interactions) > 500:
        interactions = interactions[-500:]

    preferences = compute_preferences_from_interactions(interactions)
    bucket["interactions"] = interactions
    bucket["preferences"] = preferences
    _save_local_user_bucket(user_id, bucket)

    return {"interaction": record, "preferences": preferences}


def get_local_user_interactions(user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
    bucket = _load_local_user_bucket(user_id)
    interactions = list(bucket.get("interactions") or [])
    return list(reversed(interactions[-limit:]))


def get_local_user_preferences(user_id: str) -> Dict[str, Any]:
    bucket = _load_local_user_bucket(user_id)
    prefs = bucket.get("preferences")
    if isinstance(prefs, dict):
        return dict(prefs)
    return compute_preferences_from_interactions(bucket.get("interactions") or [])


def clear_local_user_interactions(user_id: str) -> None:
    LOCAL_USER_INTERACTIONS.pop(user_id, None)
    filepath = INTERACTIONS_DIR / f"{_safe_user_filename(user_id)}.json"
    if filepath.exists():
        try:
            filepath.unlink()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Replanning Proposals & Local Event History (for Preview -> Apply -> Undo)
# ---------------------------------------------------------------------------


def _proposal_path(proposal_id: str) -> Path:
    return REPLAN_PROPOSALS_DIR / f"{_safe_user_filename(proposal_id)}.json"


def save_replan_proposal(proposal_id: str, proposal: Dict[str, Any]) -> None:
    PENDING_REPLAN_PROPOSALS[proposal_id] = proposal
    # Bound in-memory proposal cache
    if len(PENDING_REPLAN_PROPOSALS) > 200:
        oldest = next(iter(PENDING_REPLAN_PROPOSALS))
        PENDING_REPLAN_PROPOSALS.pop(oldest, None)
    try:
        with open(_proposal_path(proposal_id), "w", encoding="utf-8") as f:
            json.dump(proposal, f, ensure_ascii=False)
    except Exception as exc:
        print(f"[FallbackStore] Failed to persist proposal '{proposal_id}': {exc}")


def get_replan_proposal(proposal_id: str) -> Optional[Dict[str, Any]]:
    cached = PENDING_REPLAN_PROPOSALS.get(proposal_id)
    if cached is not None:
        return cached
    fp = _proposal_path(proposal_id)
    if fp.exists():
        try:
            with open(fp, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    PENDING_REPLAN_PROPOSALS[proposal_id] = data
                    return data
        except Exception:
            pass
    return None


def delete_replan_proposal(proposal_id: str) -> None:
    PENDING_REPLAN_PROPOSALS.pop(proposal_id, None)
    fp = _proposal_path(proposal_id)
    if fp.exists():
        try:
            fp.unlink()
        except Exception:
            pass


def _replan_history_path(trip_id: str) -> Path:
    return REPLAN_EVENTS_DIR / f"{_safe_user_filename(trip_id)}.json"


def get_local_replan_events(trip_id: str) -> List[Dict[str, Any]]:
    if trip_id in LOCAL_REPLAN_EVENTS:
        return list(LOCAL_REPLAN_EVENTS[trip_id])
    fp = _replan_history_path(trip_id)
    if fp.exists():
        try:
            with open(fp, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    LOCAL_REPLAN_EVENTS[trip_id] = data
                    return list(data)
        except Exception:
            pass
    LOCAL_REPLAN_EVENTS[trip_id] = []
    return []


def _persist_local_replan_events(trip_id: str, events: List[Dict[str, Any]]) -> None:
    LOCAL_REPLAN_EVENTS[trip_id] = events[-50:]
    try:
        fp = _replan_history_path(trip_id)
        with open(fp, "w", encoding="utf-8") as f:
            json.dump(LOCAL_REPLAN_EVENTS[trip_id], f, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"[FallbackStore] Failed to persist replan events for '{trip_id}': {exc}")


def append_local_replan_event(trip_id: str, event: Dict[str, Any]) -> Dict[str, Any]:
    events = get_local_replan_events(trip_id)
    rec = dict(event)
    rec.setdefault("undone", False)
    rec.setdefault("created_at", datetime.now(timezone.utc).isoformat())
    events.append(rec)
    _persist_local_replan_events(trip_id, events)
    return rec


def pop_latest_undoable_replan_event(
    trip_id: str,
    event_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    events = get_local_replan_events(trip_id)
    target_idx: Optional[int] = None
    for idx in range(len(events) - 1, -1, -1):
        ev = events[idx]
        if ev.get("undone"):
            continue
        if event_id is not None and str(ev.get("id")) != str(event_id):
            continue
        target_idx = idx
        break

    if target_idx is None:
        return None

    events[target_idx]["undone"] = True
    events[target_idx]["undone_at"] = datetime.now(timezone.utc).isoformat()
    _persist_local_replan_events(trip_id, events)
    return dict(events[target_idx])


def clear_local_replan_events(trip_id: str) -> None:
    LOCAL_REPLAN_EVENTS.pop(trip_id, None)
    fp = _replan_history_path(trip_id)
    if fp.exists():
        try:
            fp.unlink()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# AI Travel Copilot Conversation History (Local JSON Fallback)
# ---------------------------------------------------------------------------


def _copilot_history_path(trip_id: str) -> Path:
    return COPILOT_MESSAGES_DIR / f"{_safe_user_filename(trip_id)}.json"


def get_local_copilot_messages(trip_id: str, limit: int = 50) -> List[Dict[str, Any]]:
    if trip_id not in LOCAL_COPILOT_MESSAGES:
        fp = _copilot_history_path(trip_id)
        if fp.exists():
            try:
                with open(fp, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        LOCAL_COPILOT_MESSAGES[trip_id] = data
            except Exception:
                LOCAL_COPILOT_MESSAGES[trip_id] = []
        else:
            LOCAL_COPILOT_MESSAGES[trip_id] = []
    msgs = list(LOCAL_COPILOT_MESSAGES.get(trip_id) or [])
    if limit > 0:
        return msgs[-limit:]
    return msgs


def _persist_local_copilot_messages(trip_id: str, messages: List[Dict[str, Any]]) -> None:
    LOCAL_COPILOT_MESSAGES[trip_id] = messages[-100:]
    try:
        fp = _copilot_history_path(trip_id)
        with open(fp, "w", encoding="utf-8") as f:
            json.dump(LOCAL_COPILOT_MESSAGES[trip_id], f, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"[FallbackStore] Failed to persist copilot messages for '{trip_id}': {exc}")


def append_local_copilot_message(trip_id: str, message: Dict[str, Any]) -> Dict[str, Any]:
    msgs = get_local_copilot_messages(trip_id, limit=0)
    rec = dict(message)
    rec.setdefault("trip_id", trip_id)
    rec.setdefault("status", "info")
    rec.setdefault("created_at", datetime.now(timezone.utc).isoformat())
    if rec.get("id") is None:
        rec["id"] = len(msgs) + 1
    msgs.append(rec)
    _persist_local_copilot_messages(trip_id, msgs)
    return rec


def update_local_copilot_proposal_status(
    trip_id: str,
    proposal_id: str,
    status: str,
) -> bool:
    msgs = get_local_copilot_messages(trip_id, limit=0)
    updated = False
    for msg in msgs:
        pdiff = msg.get("proposed_diff")
        msg_pid = msg.get("proposal_id") or (pdiff.get("proposal_id") if isinstance(pdiff, dict) else None)
        if msg_pid and str(msg_pid) == str(proposal_id):
            msg["status"] = status
            updated = True
    if updated:
        _persist_local_copilot_messages(trip_id, msgs)
    return updated


def clear_local_copilot_messages(trip_id: str) -> None:
    LOCAL_COPILOT_MESSAGES.pop(trip_id, None)
    fp = _copilot_history_path(trip_id)
    if fp.exists():
        try:
            fp.unlink()
        except Exception:
            pass
