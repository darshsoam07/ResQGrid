# ResQGrid — Disaster Alert & Citizen SOS Platform

Web application for emergency coordination: an offline-first citizen SOS portal, live responder command-center dashboard, geo-fenced alert broadcasts, shelter lookup, and real-time system health telemetry with surge simulation.

## Folder Tree

```
ResQGrid/
├── README.md
├── .env.example
├── .gitignore
├── backend/
│   ├── requirements.txt
│   ├── alembic.ini
│   ├── alembic/ (env.py, versions/0001_initial.py)
│   ├── pytest.ini
│   ├── app/
│   │   ├── main.py, config.py, database.py, models.py, schemas.py
│   │   ├── services.py, redis_client.py, rate_limit.py, seed.py
│   │   └── routers/ (sos.py, shelters.py, alerts.py, telemetry.py)
│   └── tests/ (7 test files, 18 tests)
└── frontend/
    ├── package.json, package-lock.json, vite.config.js
    ├── tailwind.config.js, postcss.config.js, index.html
    ├── public/
    └── src/
        ├── main.jsx, App.jsx, index.css
        ├── lib/ (api.js, offlineQueue.js)
        └── components/ (SosPortal, AlertBanner, DisasterMap, CommandCenter, TelemetryPanel)
```

## Architecture

- **Frontend:** React + Vite + Tailwind + Leaflet (centre India 20.59, 78.96) + Lucide. Tabs: Citizen SOS | Command Center | System Health. Offline queue in `localStorage` key `resqgrid_sos_queue`, auto-sync on `online` + interval.
- **Backend:** FastAPI async, Pydantic v2, SQLAlchemy 2 async, WebSocket `/ws/alerts`, SSE `/api/v1/alerts/stream`, `/metrics` via `prometheus-fastapi-instrumentator`. Severity = category weight (Trapped 40 / Fire 35 / Medical 30 / Flood 20) + headcount weighting.
- **Data:** SQLite (`sqlite+aiosqlite:///./resqgrid.db`) by default for zero-dependency local runs, with optional PostgreSQL (`DATABASE_URL` normalisation handles `postgres://` / `postgresql://` → `postgresql+asyncpg://`) and optional Redis (`redis_client.py` falls back to an in-memory implementation with the same interface so the API never crashes without Redis).
- **Auth note:** No full auth system in MVP scope. Optional `X-Command-Key` header check on broadcast endpoints — set `COMMAND_KEY` env to enable; default disabled so local testing flows without friction.

## Run Locally

Copy environment defaults (optional — defaults already target local SQLite + in-memory Redis fallback):

```bash
cp .env.example .env
```

### Backend

```bash
cd backend
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

uvicorn app.main:app --reload --port 8000
```

In another terminal (with the backend venv active, inside `backend/`):

```bash
# Seed sample shelters and initial alert
python -m app.seed

# Run the backend test suite (18 tests)
python -m pytest -v
```

Backend Swagger docs are available at http://localhost:8000/docs.

### Frontend

```bash
cd frontend
npm install
npm run dev           # http://localhost:5173 (Vite proxies /api, /ws, /health, /metrics to :8000)
npm run build         # production build to dist/
```

## API Table

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Liveness |
| GET | `/ready` | Readiness (DB + Redis, degraded-aware) |
| GET | `/metrics` | Prometheus-format metrics |
| POST | `/api/v1/sos` (201) | Create SOS (rate-limited per IP when enabled) |
| GET | `/api/v1/sos?severity=&status=&region=&min_lat=&max_lat=&min_lon=&max_lon=` | List/filter SOS |
| GET | `/api/v1/sos/{id}` | Get SOS |
| PATCH | `/api/v1/sos/{id}/status` | Transition status + audit log |
| POST/GET | `/api/v1/shelters` | Create/list shelters |
| GET | `/api/v1/shelters/nearest?lat=&lon=` | Nearest shelters (haversine) |
| POST | `/api/v1/alerts/broadcast` (201) | Broadcast geo-fenced alert |
| GET | `/api/v1/alerts`, `/api/v1/alerts/for-location?lat=&lon=` | List / geo-fence match |
| GET | `/api/v1/alerts/stream` | SSE alert stream |
| WS | `/ws/alerts` | WebSocket real-time feed |
| GET | `/api/v1/telemetry` | Pod count, p95 latency, queue depth (pending SOS), DB/Redis health, uptime |
| POST | `/api/v1/telemetry/simulate-surge` | `{virtual_users, duration_s}` — generates synthetic SOS rows in-process (capped at 200 inserts per call) |

## Honest Limitations

- Redis fallback is in-memory and single-process; pub/sub and rate-limit counters stay in-process without a local Redis server.
- Surge simulation caps real DB inserts at 200 per call to protect the DB; larger VU counts are reported as a plan.
- No full user auth/RBAC in MVP scope (optional `COMMAND_KEY` header only).

## Design — unslop pass

- **Product:** Emergency SOS coordination for citizens and district responders during floods, fire, medical and trapped events
- **Character:** Calm under pressure, exact, resolute
- **World:** Night-shift operations room, paper incident maps, field radio — ink-tinted neutrals, grid references
- **Moments:** The live Leaflet map carries all rich/semantic color (shelter, hazard and SOS pins only); the SOS submit action is one solid signal-red block, the only saturated red in the chrome
- **Signature:** Grid-reference readout — coordinates and telemetry figures in IBM Plex Mono with tabular figures, and a small static live-status dot in the header

Tokens: ink light ramp (page `#f5f7fa`, card `#ffffff`, raised `#eceff4`, text `#111827` / `#4b5565` / `#6b7487`, hairline at 8%); dark ink header only (`#0b0d14`); one accent, signal red `#b91c1c`, reserved for the SOS action, the active alert banner and the severity-critical dot; selection is an ink fill, never red. Semantic hues (`#16a34a`, `#dc2626`, `#b45309`, `#1d4ed8`) appear only as small status dots and map pins. Type is IBM Plex Sans (400–600) with IBM Plex Mono for coordinates, counts and telemetry; spacing on a 4px scale; radius 8px controls, 12px cards, 16px panels; Lucide icons only, no emoji; motion is `transition-colors` at 120–180ms on `cubic-bezier(0.22, 1, 0.36, 1)`, with hairline borders and a single light card shadow for depth.

Design pass: unslop by Damir Sokolovsky (@heydamir), CC BY 4.0 — https://github.com/heydamir/unslop
