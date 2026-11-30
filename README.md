# ARIA — Adaptive Route Intelligence Assistant

Hệ thống lập kế hoạch và tái tối ưu lịch trình du lịch đa mục tiêu (Multi-Objective Team Orienteering Problem with Time Windows — MO-TOPTW) tích hợp RAG, bản đồ tương tác và AI Travel Copilot cho 34 tỉnh thành Việt Nam (theo Nghị quyết 202/2025/QH15).

---

## Kiến trúc & Công nghệ

| Thành phần | Công nghệ sử dụng |
| :--- | :--- |
| **Frontend** | Next.js 14 (App Router), React 18, TypeScript, Tailwind CSS, Leaflet (Mapbox / CARTO), Recharts, Framer Motion |
| **Backend** | Python 3.12, FastAPI, LangChain, LangGraph, FastEmbed (`bge-small-en-v1.5`), OR-Tools, SSE-Starlette |
| **Database & Auth** | Supabase (PostgreSQL + PostGIS + `pgvector` + Supabase Auth) |
| **Routing & Weather** | OSRM (kèm local cache), OpenWeatherMap API |
| **LLM Inference** | Groq API |

---

## Tính năng chính

1. **Tối ưu hóa lịch trình đa mục tiêu (MO-TOPTW Hybrid NSGA-II)**
   - Cân bằng đồng thời nhiều mục tiêu: tối đa hóa điểm yêu thích (Utility), tối thiểu hóa quãng đường di chuyển, chi phí và rủi ro thời tiết trong giới hạn khung giờ mở cửa (Time Windows) và ngân sách.
   - Hỗ trợ so sánh trực tiếp thuật toán qua trang `/benchmark` (Hypervolume, Pareto Size, Utility Diversity, Runtime, Weather Risk).

2. **Tìm kiếm ngữ nghĩa & Dữ liệu 34 tỉnh thành**
   - Bộ dữ liệu chuẩn hóa **1.020 POIs** (34 tỉnh thành × 30 POIs/tỉnh) tại `backend/data/vietnam_34_provinces_pois.json`.
   - Kiến trúc **Supabase-first với Fallback tự động**: ưu tiên truy vấn `pgvector` + PostGIS trên Supabase; tự động chuyển sang đọc dữ liệu local JSON nếu mất kết nối hoặc chưa seed database.

3. **Tái lập lịch trình thời gian thực (Real-time Replanner & SSE)**
   - Theo dõi sự kiện thời tiết / đóng cửa điểm đến và đề xuất phương án thay thế qua Server-Sent Events (SSE).

4. **AI Travel Copilot**
   - Hỗ trợ nhập liệu tự do (Freetext) để trích xuất ý định chuyến đi (điểm đến, số ngày, ngân sách, sở thích) và tương tác trực tiếp trên lịch trình.

5. **Đa ngôn ngữ & Tiền tệ**
   - Hỗ trợ chuyển đổi trực tiếp Tiếng Việt / English (`VI` / `EN`) và `VND` / `USD` trên toàn bộ giao diện.

---

## Cấu trúc thư mục

```text
aria-travel/
├── backend/
│   ├── app/
│   │   ├── core/          # Cấu hình, kết nối Supabase, bảo mật
│   │   ├── data/          # Danh mục 34 tỉnh thành 2025
│   │   ├── routers/       # API endpoints (pois, trips, copilot, replanner, benchmark...)
│   │   ├── services/      # NSGA-II optimizer, RAG recommender, OSRM, fallback store
│   │   └── main.py        # FastAPI entrypoint
│   ├── data/              # Master dataset (vietnam_34_provinces_pois.json) & runtime cache
│   ├── scripts/           # Script build & seed dữ liệu lên Supabase
│   ├── tests/             # Bộ test pytest (55 tests)
│   ├── requirements.txt
│   ├── Procfile
│   └── render.yaml
├── frontend/
│   ├── src/
│   │   ├── app/           # App Router pages (/, /plan, /trips/[id], /benchmark, ...)
│   │   ├── components/    # MapView, DayTimeline, PoiDetailModal, HeaderSettings, ...
│   │   ├── context/       # AppSettingsContext (lang, currency, theme)
│   │   └── lib/           # API client, formatters, constants
│   └── package.json
├── supabase/
│   ├── migrations/        # Schema init + v2 MO-AI (pgvector, PostGIS)
│   └── seed.sql
└── docs/                  # Tài liệu benchmark & hướng dẫn deploy
```

---

## Hướng dẫn cài đặt & chạy Local

### Yêu cầu hệ thống
- **Node.js** >= 18.x
- **Python 3.12** (không dùng 3.14+ do giới hạn tương thích của `ortools` / `onnxruntime`)
- Tài khoản **Supabase** (tùy chọn nếu chỉ chạy chế độ fallback offline)

### 1. Khởi tạo Database (Supabase)

1. Tạo project trên [Supabase](https://supabase.com).
2. Mở **SQL Editor** và chạy lần lượt các file migration trong `supabase/migrations/`:
   - `20261023000000_init_schema.sql`
   - `20261127000000_v2_mo_ai_schema.sql`
3. (Tùy chọn) Nạp 1.020 POIs kèm vector embeddings lên bảng `pois`:
   ```bash
   cd backend
   python scripts/build_vietnam_34_pois.py --seed-supabase
   ```

### 2. Backend (FastAPI)

```powershell
cd backend

# Tạo và kích hoạt virtualenv với Python 3.12
py -3.12 -m venv venv
.\venv\Scripts\activate

# Cài đặt dependencies
pip install --upgrade pip
pip install -r requirements.txt

# Cấu hình biến môi trường
cp .env.example .env
# Điền SUPABASE_URL, SUPABASE_SERVICE_KEY, GROQ_API_KEY, OPENWEATHER_API_KEY vào .env

# Chạy server
python -m uvicorn app.main:app --reload
```

- API Server: `http://127.0.0.1:8000`
- Healthcheck: `http://127.0.0.1:8000/health`
- Swagger Docs: `http://127.0.0.1:8000/docs`

### 3. Frontend (Next.js)

```powershell
cd frontend

# Cài đặt packages
npm install

# Cấu hình biến môi trường
cp .env.local.example .env.local
# Điền NEXT_PUBLIC_API_URL, NEXT_PUBLIC_SUPABASE_URL, NEXT_PUBLIC_SUPABASE_ANON_KEY, NEXT_PUBLIC_MAPBOX_TOKEN

# Chạy dev server
npm run dev
```

- Ứng dụng: `http://localhost:3000`
- Lập kế hoạch AI: `http://localhost:3000/plan`
- Benchmark thuật toán: `http://localhost:3000/benchmark`

---

## Kiểm thử (Testing)

### Backend
```powershell
cd backend
.\venv\Scripts\pytest.exe tests/ -q
```

### Frontend
```powershell
cd frontend
npx tsc --noEmit
npm run build
```

---

## Triển khai (Deployment)

Xem hướng dẫn chi tiết cấu hình biến môi trường và deploy lên **Vercel** (Frontend) và **Render** (Backend) tại [docs/deployment-guide.md](docs/deployment-guide.md).
