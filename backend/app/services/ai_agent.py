import json
import re
from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field
from langchain_groq import ChatGroq
from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage
from app.core.config import settings
from app.data.vietnam_provinces_2025 import normalize_place_text, resolve_province


def _extract_intent_offline(user_input: str) -> Dict[str, Any]:
    """
    Deterministic offline intent parser for Vietnamese/English free-text prompts.
    Uses official 34-province resolution and NEVER defaults unknown destinations to Hoi An.
    """
    text = (user_input or "").strip()
    norm = normalize_place_text(text)

    resolved = resolve_province(text)
    city = resolved["city"] if resolved else ""
    sub_area = resolved.get("sub_area") if resolved else None

    # Parse duration (clamped 1..7 days)
    num_days = 2
    day_match = re.search(r"(\d+)\s*(?:ngay|ngày|days?|n\b)", norm)
    if day_match:
        try:
            num_days = max(1, min(int(day_match.group(1)), 7))
        except ValueError:
            num_days = 2

    # Parse budget (VND millions or USD)
    budget_usd = 120.0
    vnd_match = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:trieu|triệu|tr\b)", norm)
    usd_match = re.search(r"(?:\$\s*(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)\s*(?:usd|\$))", norm)
    if vnd_match:
        try:
            millions = float(vnd_match.group(1).replace(",", "."))
            budget_usd = round((millions * 1_000_000.0) / 25000.0, 2)
        except ValueError:
            pass
    elif usd_match:
        try:
            raw_usd = usd_match.group(1) or usd_match.group(2)
            budget_usd = round(float(raw_usd.replace(",", ".")), 2)
        except ValueError:
            pass

    # Infer group type
    group_type = "couple"
    if any(k in norm for k in ("gia dinh", "family", "tre em", "bo me")):
        group_type = "family"
    elif any(k in norm for k in ("mot minh", "solo", "doc hanh")):
        group_type = "solo"
    elif any(k in norm for k in ("nhom ban", "ban be", "friends", "hoi ban")):
        group_type = "friends"

    # Infer travel styles
    styles: List[str] = []
    style_keywords = [
        ("street_food", ("am thuc", "an ngon", "an uong", "dac san", "hai san", "food")),
        ("heritage", ("di san", "pho co", "lich su", "bao tang", "den", "chua", "cultural")),
        ("nature", ("thien nhien", "nui", "thac", "rung", "san may", "nature")),
        ("beach", ("bien", "dao", "vinh", "tam bien", "beach")),
        ("cafe_chill", ("ca phe", "cafe", "coffee", "yen tinh")),
        ("photography", ("chup anh", "song ao", "check in", "hoang hon", "photo")),
        ("relaxation", ("nghi duong", "relax", "thu gian", "spa")),
        ("nightlife", ("cho dem", "bar", "pub", "ve dem", "night")),
    ]
    for style_id, kws in style_keywords:
        if any(kw in norm for kw in kws):
            styles.append(style_id)
    if not styles:
        styles = ["heritage", "street_food"]

    return {
        "city": city,
        "sub_area": sub_area,
        "num_days": num_days,
        "budget_usd": budget_usd,
        "travel_style": styles,
        "group_type": group_type,
        "must_visit": [],
        "avoid": [],
        "summary": text[:160] if text else (f"Kế hoạch khám phá {city}" if city else "Kế hoạch du lịch Việt Nam"),
    }


def get_llm():
    """
    Get configured LLM with automatic fallback chain:
    1. Primary: Groq API (settings.GROQ_MODEL)
    2. Fallback: OpenRouter API (settings.OPENROUTER_MODEL)
    """
    has_fallback = bool(settings.OPENROUTER_API_KEY)
    primary_llm = None
    if settings.GROQ_API_KEY:
        try:
            primary_llm = ChatGroq(
                model=settings.GROQ_MODEL,
                temperature=0.2,
                api_key=settings.GROQ_API_KEY,
                timeout=12.0,
                max_retries=0 if has_fallback else 1,
            )
        except Exception:
            pass

    if settings.OPENROUTER_API_KEY:
        fallback_llm = ChatOpenAI(
            base_url="https://openrouter.ai/api/v1",
            model=settings.OPENROUTER_MODEL,
            api_key=settings.OPENROUTER_API_KEY,
            temperature=0.2,
            timeout=12.0,
            max_retries=0,
        )
        if primary_llm:
            return primary_llm.with_fallbacks([fallback_llm])
        return fallback_llm

    if not primary_llm:
        raise ValueError("No valid AI API Key found in backend/.env")

    return primary_llm


def extract_user_intent(user_input: str) -> Dict[str, Any]:
    """
    Extract structured travel intent from natural language using AI.
    Falls back gracefully to deterministic 34-province offline extraction if LLM is unavailable.
    """
    offline_fallback = _extract_intent_offline(user_input)

    try:
        llm = get_llm()

        system_prompt = """Bạn là trợ lý lập kế hoạch du lịch thông minh ARIA.
Phân tích yêu cầu của người dùng và trả về DUY NHẤT một chuỗi JSON hợp lệ theo cấu trúc sau:
{
  "city": "TP. Đà Nẵng",
  "num_days": 2,
  "budget_usd": 120,
  "travel_style": ["street_food", "heritage", "relaxation"],
  "group_type": "couple",
  "must_visit": [],
  "avoid": [],
  "summary": "Tóm tắt ngắn gọn mong muốn của khách"
}
Lưu ý: Nếu người dùng không nêu tên địa điểm Việt Nam cụ thể, để "city" là chuỗi rỗng "". Chỉ trả về JSON thuần túy, không bọc trong markdown codeblock."""

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=f'Yêu cầu của người dùng: "{user_input}"')
        ]

        response = llm.invoke(messages)
        raw_content = response.content.strip()

        # Clean markdown formatting if present
        if raw_content.startswith("```json"):
            raw_content = raw_content[7:]
        elif raw_content.startswith("```"):
            raw_content = raw_content[3:]
        if raw_content.endswith("```"):
            raw_content = raw_content[:-3]
        raw_content = raw_content.strip()

        try:
            parsed = json.loads(raw_content)
            if not isinstance(parsed, dict):
                return offline_fallback
            if not parsed.get("city"):
                parsed["city"] = offline_fallback["city"]
            if not parsed.get("num_days"):
                parsed["num_days"] = offline_fallback["num_days"]
            if not parsed.get("sub_area") and offline_fallback.get("sub_area"):
                parsed["sub_area"] = offline_fallback["sub_area"]
            return parsed
        except Exception:
            return offline_fallback
    except Exception:
        # LLM / Network failure fallback
        return offline_fallback

def score_pois_with_ai(pois: List[Dict[str, Any]], intent: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Score POIs (0 to 10) based on how well they match user intent.
    Falls back to ratings-based scoring if LLM is unavailable.
    """
    scores_map = {}
    try:
        llm = get_llm()

        poi_summaries = [
            {
                "id": p["id"],
                "name": p["name"],
                "category": p.get("category", ""),
                "tags": p.get("tags", []),
                "avg_cost_usd": p.get("avg_cost_usd", 0),
                "rating": p.get("rating", 4.5)
            }
            for p in pois
        ]

        prompt = f"""Người dùng muốn đi du lịch {intent.get('city', 'Hội An')}.
- Phong cách mong muốn: {intent.get('travel_style', [])}
- Nhóm: {intent.get('group_type', 'solo')}
- Ngân sách: ~${intent.get('budget_usd', 50)}
- Điểm muốn ghé: {intent.get('must_visit', [])}
- Điểm muốn tránh: {intent.get('avoid', [])}

Danh sách các POI từ cơ sở dữ liệu:
{json.dumps(poi_summaries, ensure_ascii=False)}

Hãy chấm điểm từng POI từ 0.0 đến 10.0 dựa trên mức độ phù hợp và giải thích ngắn 1 câu.
Trả về DUY NHẤT một mảng JSON thuần theo mẫu:
[
  {{"id": 1, "score": 9.5, "reason": "Phù hợp với sở thích trải nghiệm ẩm thực và ngắm cảnh"}},
  ...
]
Không trả về văn bản nào khác ngoài JSON."""

        response = llm.invoke([HumanMessage(content=prompt)])
        raw_content = response.content.strip()

        if raw_content.startswith("```json"):
            raw_content = raw_content[7:]
        elif raw_content.startswith("```"):
            raw_content = raw_content[3:]
        if raw_content.endswith("```"):
            raw_content = raw_content[:-3]
        raw_content = raw_content.strip()

        scored_list = json.loads(raw_content)
        scores_map = {item["id"]: item for item in scored_list if "id" in item}
    except Exception:
        # Graceful fallback: derive score from POI rating
        scores_map = {}

    # Merge scores back into POI objects
    results = []
    for p in pois:
        match = scores_map.get(p["id"])
        rating_score = min(10.0, float(p.get("rating") or 4.5) * 2.0)
        score = match.get("score", rating_score) if match else rating_score
        reason = match.get("reason", "Địa điểm nổi tiếng phù hợp với hành trình") if match else "Địa điểm nổi tiếng được nhiều du khách yêu thích"
        results.append({
            **p,
            "ai_score": round(score, 1),
            "ai_reason": reason
        })

    # Sort descending by AI score
    results.sort(key=lambda x: x["ai_score"], reverse=True)
    return results


# ---------------------------------------------------------------------------
# P4: Quantitative XAI Generator (Grounded in Real Numerical Metrics)
# ---------------------------------------------------------------------------


class QuantitativeXAIResponse(BaseModel):
    summary: str = Field(
        ...,
        min_length=12,
        max_length=700,
        description="Giải thích định lượng bằng tiếng Việt, nêu rõ các con số biến động thật (km, phút, chi phí, độ ổn định, rủi ro mưa).",
    )
    key_tradeoffs: List[str] = Field(
        default_factory=list,
        description="Danh sách 2-4 gạch đầu dòng ngắn gọn nêu đánh đổi định lượng nổi bật.",
    )


def _signed_num(val: float, digits: int = 1) -> str:
    prefix = "+" if val > 0 else ""
    return f"{prefix}{val:.{digits}f}"


def _format_vnd_delta(delta_usd: float) -> str:
    vnd = int(round(abs(delta_usd) * 25000))
    sign = "+" if delta_usd > 0 else ("-" if delta_usd < 0 else "")
    return f"{sign}{vnd:,}đ".replace(",", ".")


def _build_template_quantitative_xai(
    context_type: str,
    delta_km: float,
    delta_minutes: int,
    delta_cost_usd: float,
    delta_utility: float,
    stability_pct: float,
    rain_prob: float,
    risk_reduction_pct: float,
    extra_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    ctx = extra_context or {}
    tradeoffs: List[str] = []

    if context_type == "pareto":
        current = ctx.get("current_solution") or {}
        alternatives = ctx.get("alternatives") or []
        curr_label = current.get("label") or current.get("solution_id") or "Phương án hiện tại"
        curr_m = current.get("metrics") or {}
        hv = float(ctx.get("hypervolume") or 0.0)

        curr_cost_usd = float(curr_m.get("total_cost_usd", 0.0))
        curr_cost_vnd_str = f"{int(round(curr_cost_usd * 25000)):,}đ".replace(",", ".")
        intro = (
            f"Lộ trình hiện tại đang sử dụng phương án **{curr_label}** trên Biên Pareto "
            f"(Hypervolume HV = {hv:.3f}): gồm {int(curr_m.get('total_pois', 0))} điểm dừng, "
            f"tổng quãng đường {float(curr_m.get('total_distance_km', 0.0)):.1f} km "
            f"({int(curr_m.get('total_travel_minutes', 0))} phút di chuyển), "
            f"chi phí dự kiến ${curr_cost_usd:.1f} (~{curr_cost_vnd_str}), "
            f"điểm trải nghiệm {float(curr_m.get('utility_score', 0.0)):.1f} "
            f"và rủi ro thời tiết {float(curr_m.get('weather_risk', 0.0)):.2f}."
        )

        comp_sentences: List[str] = []
        for alt in alternatives[:4]:
            lbl = alt.get("label") or alt.get("solution_id")
            dk = float(alt.get("delta_km", 0.0))
            dc = float(alt.get("delta_cost_usd", 0.0))
            du = float(alt.get("delta_utility", 0.0))
            dr = float(alt.get("delta_weather_risk", 0.0))
            line = (
                f"So với **{lbl}**: Δquãng đường {_signed_num(dk, 1)} km, "
                f"Δchi phí {_signed_num(dc, 1)} USD ({_format_vnd_delta(dc)}), "
                f"Δtrải nghiệm {_signed_num(du, 1)} điểm, "
                f"Δrủi ro thời tiết {_signed_num(dr, 2)}."
            )
            tradeoffs.append(line)
            comp_sentences.append(line)

        if rain_prob > 0:
            tradeoffs.append(f"Xác suất mưa dự báo cao nhất trong lịch trình: {int(round(rain_prob * 100))}%.")

        summary = intro
        if comp_sentences:
            summary += " Đánh đổi định lượng so với các phương án khác trên Biên Pareto: " + " ".join(comp_sentences[:2])
        return {"summary": summary, "key_tradeoffs": tradeoffs, "source": "quantitative_template"}

    # Replan / Swap / Re-optimize context
    km_str = f"{_signed_num(delta_km, 1)} km"
    min_str = f"{'+' if delta_minutes > 0 else ''}{int(delta_minutes)} phút"
    cost_str = f"{_signed_num(delta_cost_usd, 1)} USD ({_format_vnd_delta(delta_cost_usd)})"
    util_str = f"{_signed_num(delta_utility, 1)} điểm"

    tradeoffs.append(f"Quãng đường & di chuyển: Δ{km_str} ({min_str}).")
    tradeoffs.append(f"Chi phí ước tính: Δ{cost_str}.")
    tradeoffs.append(f"Trải nghiệm & ổn định: Δtrải nghiệm {util_str}, độ ổn định lịch trình {stability_pct:.1f}%.")
    if rain_prob > 0 or risk_reduction_pct > 0:
        tradeoffs.append(
            f"Thời tiết: xác suất mưa {int(round(rain_prob * 100))}%, giảm {risk_reduction_pct:.1f}% rủi ro ngoài trời."
        )

    action_prefix = ctx.get("action_summary") or ""
    parts: List[str] = []
    if action_prefix:
        parts.append(action_prefix.rstrip(".") + ".")
    elif context_type == "swap":
        rem = ctx.get("removed_name")
        add = ctx.get("added_name")
        day_num = ctx.get("day_number", 1)
        if rem and add:
            parts.append(f"Đề xuất thay '{rem}' bằng '{add}' tại Ngày {day_num} dựa trên dữ liệu thực (RAG).")
        elif add:
            parts.append(f"Đề xuất bổ sung '{add}' vào Ngày {day_num} dựa trên dữ liệu thực (RAG).")
    elif context_type == "reoptimize":
        focus_vi = ctx.get("focus_label") or "ưu tiên mới"
        parts.append(f"Đã tái tối ưu đa mục tiêu (MO-TOPTW) theo hướng {focus_vi}.")
    else:
        trigger = ctx.get("trigger_type") or "adaptive"
        day_num = ctx.get("day_number", 1)
        parts.append(f"Đã tính toán phương án tái lập ({trigger}) cho Ngày {day_num}.")

    swaps = ctx.get("swapped_cross_day") or []
    if swaps:
        parts.append(f"Áp dụng {len(swaps)} cặp hoán đổi chéo ngày để giữ tối đa địa điểm đã chọn.")

    metrics_sentence = (
        f"Phân tích định lượng: Δquãng đường {km_str}, Δthời gian di chuyển {min_str}, "
        f"Δchi phí {cost_str}, Δđiểm trải nghiệm {util_str}, độ ổn định (Jaccard) đạt {stability_pct:.1f}%."
    )
    parts.append(metrics_sentence)

    if rain_prob >= 0.45 or risk_reduction_pct > 0:
        parts.append(
            f"Trong điều kiện xác suất mưa {int(round(rain_prob * 100))}%, "
            f"phương án mới giúp giảm {risk_reduction_pct:.1f}% rủi ro thời tiết ngoài trời."
        )

    return {
        "summary": " ".join(parts),
        "key_tradeoffs": tradeoffs,
        "source": "quantitative_template",
    }


def generate_quantitative_xai(
    delta_km: float = 0.0,
    delta_minutes: int = 0,
    delta_cost_usd: float = 0.0,
    delta_utility: float = 0.0,
    stability_pct: float = 100.0,
    rain_prob: float = 0.0,
    risk_reduction_pct: float = 0.0,
    context_type: str = "replan",
    extra_context: Optional[Dict[str, Any]] = None,
    use_llm: bool = False,
) -> Dict[str, Any]:
    """
    Generate transparent Vietnamese Quantitative XAI explanations grounded strictly
    in real computed metrics (`delta_km`, `delta_minutes`, `delta_cost_usd`,
    `delta_utility`, `stability_pct`, `rain_prob`, `risk_reduction_pct`).
    Uses LLM `with_structured_output` when `use_llm=True` and configured,
    with instant deterministic template fallback.
    """
    template_res = _build_template_quantitative_xai(
        context_type=context_type,
        delta_km=float(delta_km or 0.0),
        delta_minutes=int(delta_minutes or 0),
        delta_cost_usd=float(delta_cost_usd or 0.0),
        delta_utility=float(delta_utility or 0.0),
        stability_pct=float(stability_pct if stability_pct is not None else 100.0),
        rain_prob=max(0.0, min(1.0, float(rain_prob or 0.0))),
        risk_reduction_pct=float(risk_reduction_pct or 0.0),
        extra_context=extra_context,
    )

    if not use_llm:
        return template_res

    try:
        llm = get_llm()
        structured_llm = llm.with_structured_output(QuantitativeXAIResponse)
        metrics_payload = {
            "context_type": context_type,
            "delta_km": round(float(delta_km or 0.0), 2),
            "delta_minutes": int(delta_minutes or 0),
            "delta_cost_usd": round(float(delta_cost_usd or 0.0), 2),
            "delta_cost_vnd": int(round(float(delta_cost_usd or 0.0) * 25000)),
            "delta_utility": round(float(delta_utility or 0.0), 2),
            "stability_pct": round(float(stability_pct if stability_pct is not None else 100.0), 1),
            "rain_prob_pct": int(round(max(0.0, min(1.0, float(rain_prob or 0.0))) * 100)),
            "risk_reduction_pct": round(float(risk_reduction_pct or 0.0), 1),
            "extra_context": extra_context or {},
        }
        sys_msg = (
            "Bạn là chuyên gia XAI (Explainable AI) của hệ thống tối ưu du lịch đa mục tiêu ARIA. "
            "Hãy viết giải thích tiếng Việt ngắn gọn, rõ ràng, minh bạch dựa CHÍNH XÁC vào số liệu JSON đầu vào. "
            "TUYỆT ĐỐI không bịa thêm số liệu hay địa điểm ngoài JSON. Phải nêu rõ các số liệu biến động (km, phút, chi phí, ổn định %, rủi ro mưa)."
        )
        res = structured_llm.invoke(
            [
                SystemMessage(content=sys_msg),
                HumanMessage(content=f"Số liệu thực tế:\n{json.dumps(metrics_payload, ensure_ascii=False)}"),
            ]
        )
        if res and getattr(res, "summary", None):
            return {
                "summary": res.summary.strip(),
                "key_tradeoffs": list(res.key_tradeoffs or template_res["key_tradeoffs"]),
                "source": "llm_structured",
            }
    except Exception:
        pass

    return template_res
