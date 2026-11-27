"""
Benchmark Engine API Router (P5).
Auto-mounted by `app.main` under `/api`.

Endpoints:
- POST /api/benchmark/run
"""

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.benchmark import run_comprehensive_benchmark

router = APIRouter(prefix="/benchmark", tags=["Benchmark Engine"])


class BenchmarkRunRequest(BaseModel):
    city: str = Field(default="TP. Đà Nẵng", min_length=1, description="Tỉnh/thành phố trong danh mục 34 tỉnh/thành 2025")
    sub_area: Optional[str] = Field(default=None, description="Khu vực con tùy chọn (VD: Hội An, Đà Lạt, Phú Quốc)")
    num_days: int = Field(default=3, ge=2, le=5, description="Số ngày thực nghiệm (2–5 ngày)")
    budget_usd: float = Field(default=150.0, ge=20.0, le=5000.0, description="Ngân sách chuyến đi (USD)")
    pace: str = Field(default="balanced", description="Nhịp độ: relaxed | balanced | packed")
    use_osrm: bool = Field(default=False, description="Gọi OSRM Table API thật (mặc định False để chạy nhanh & ổn định)")


@router.post("/run")
def run_benchmark_endpoint(payload: BenchmarkRunRequest):
    try:
        return run_comprehensive_benchmark(
            city=payload.city,
            num_days=payload.num_days,
            budget_usd=payload.budget_usd,
            pace=payload.pace,
            sub_area=payload.sub_area,
            use_osrm=payload.use_osrm,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lỗi chạy benchmark: {exc}")
