"""
AI Travel Copilot API Router (P4).
Auto-mounted by `app.main` under `/api`.

Endpoints:
- POST /api/copilot/chat
- GET  /api/copilot/history/{trip_id}
- POST /api/copilot/apply/{proposal_id}
- POST /api/copilot/reject/{proposal_id}
"""

from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services.copilot_agent import (
    apply_copilot_proposal,
    get_copilot_history,
    reject_copilot_proposal,
    run_copilot_chat,
)

router = APIRouter(prefix="/copilot", tags=["AI Travel Copilot"])


class CopilotChatRequest(BaseModel):
    trip_id: str = Field(..., min_length=1, description="ID của chuyến đi hiện tại")
    message: str = Field(..., min_length=1, max_length=2000, description="Tin nhắn yêu cầu của người dùng")
    day_number: int = Field(default=1, ge=1, le=7, description="Ngày đang xem trên giao diện")
    current_time_minutes: Optional[int] = Field(
        default=None,
        ge=0,
        le=1440,
        description="Mốc thời gian hiện tại (phút tính từ 00:00) trong Live Trip Mode",
    )
    use_llm: bool = Field(
        default=True,
        description="Cho phép gọi LangChain Tool Calling (Groq/OpenRouter) trước khi fallback deterministic",
    )


@router.post("/chat")
def copilot_chat(payload: CopilotChatRequest):
    try:
        return run_copilot_chat(
            trip_id=payload.trip_id,
            message=payload.message,
            day_number=payload.day_number,
            current_time_minutes=payload.current_time_minutes,
            use_llm=payload.use_llm,
        )
    except ValueError as exc:
        msg = str(exc)
        status = 404 if "không tồn tại" in msg.lower() else 400
        raise HTTPException(status_code=status, detail=msg)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lỗi AI Travel Copilot: {exc}")


@router.get("/history/{trip_id}")
def copilot_history(trip_id: str, limit: int = Query(default=50, ge=1, le=100)):
    messages = get_copilot_history(trip_id, limit=limit)
    return {
        "trip_id": trip_id,
        "count": len(messages),
        "messages": messages,
    }


@router.post("/apply/{proposal_id}")
def copilot_apply_proposal(proposal_id: str):
    try:
        return apply_copilot_proposal(proposal_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Không thể áp dụng đề xuất Copilot: {exc}")


@router.post("/reject/{proposal_id}")
def copilot_reject_proposal(proposal_id: str):
    try:
        return reject_copilot_proposal(proposal_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Không thể từ chối đề xuất Copilot: {exc}")
