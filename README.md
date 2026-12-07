# ResQGrid — Disaster Alert & Citizen SOS Platform

Production-grade standalone web application for emergency coordination: an offline-first citizen SOS portal (PWA), a responder command center with JWT auth and RBAC, geo-fenced alert broadcasts, needs-aware shelter matching, spatial-temporal incident clustering, and real-time telemetry. Standalone means `backend/` + `frontend/` only — this repository intentionally contains no container, orchestration, CI or monitoring-stack configuration.

## Folder Tree

```
ResQGrid/
├── README.md
├── .env.example
├── .gitignore
├── backend/
│   ├── requirements.txt
│   ├── alembic.ini
│   ├── alembic/ (env.py, versions/0001_initial.py, versions/0002_production_base.py, versions/0003_wave0_idempotency_hash.py, versions/0004_wave1a_auth_sessions.py)
│   ├── pytest.ini
│   ├── app/
│   │   ├── main.py, config.py, database.py, models.py, schemas.py
│   │   ├── auth.py, middleware.py, errors.py, ws.py
│   │   ├── services.py, redis_client.py, rate_limit.py, seed.py
│   │   └── routers/ (auth.py, sos.py, shelters.py, alerts.py, telemetry.py)
│   └── tests/ (8 test files, 28 tests)
└── frontend/
    ├── package.json, package-lock.json, vite.config.js
    ├── tailwind.config.js, postcss.config.js, index.html
    ├── public/ (favicon.svg, sw.js, manifest.webmanifest)
    └── src/
        ├── main.jsx, App.jsx, index.css
        ├── lib/ (api.js, idb.js, offlineQueue.js)
        └── components/ (SosPortal, AlertBanner, DisasterMap, CommandCenter, TelemetryPanel)
```

## Architecture

- **Frontend:** React + Vite + Tailwind + Leaflet (centre India 20.59, 78.96) + Lucide. Tabs: Citizen SOS | Command Center | System Health. Offline-first PWA: the SOS queue lives in IndexedDB (survives tab/browser closes), each queued report carries a UUID `Idempotency-Key`, sync runs on `online` events, a 15 s interval and Background Sync via the service worker (`public/sw.js` + `public/manifest.webmanifest`). Shelters are mirrored into IndexedDB so the map still renders offline. The header shows a persistent Online/Offline indicator; queued items show Queued / Syncing / Synced badges.
- **Backend:** FastAPI async, Pydantic v2, SQLAlchemy 2 async, Alembic migrations, WebSocket `/ws/alerts` with heartbeat + reconnect catch-up, SSE `/api/v1/alerts/stream`, `/metrics` via `prometheus-fastapi-instrumentator`. Severity = category weight (Trapped 40 / Fire 35 / Medical 30 / Flood 20) + headcount weighting.
- **Correlation and errors:** every request gets an `X-Request-ID` (an incoming valid UUID is preserved, otherwise one is generated), one structured JSON access log line (`request_id`, `method`, `path`, `status_code`, `latency_ms`, `actor_id`), and every API error uses the unified envelope below. `/health`, `/ready` and `/metrics` keep their original shapes.
- **Dual-engine by design:** everything runs on SQLite + the in-memory Redis fallback with zero external services. Point `DATABASE_URL` at PostgreSQL and status updates use `SELECT ... FOR UPDATE`, shelter occupancy stays atomic on every engine, and geospatial queries switch to PostGIS `ST_DWithin` / `ST_Distance` when the extension is present (migration `0002` adds geography columns + GiST indexes conditionally; otherwise the verified Haversine path is used). Point `REDIS_URL` at a live Redis and WebSocket fan-out switches to Redis Pub/Sub across workers; `/api/v1/telemetry` reports `broadcast_mode` (`redis` or `memory`).

## Auth, Roles and RBAC

JWT auth (Argon2 password hashing, PyJWT) backed by persistent server-side session families (`auth_sessions`) and single-use rotating refresh tokens (`refresh_tokens`, storing only SHA-256 hashes of CSPRNG `jti` values). Access tokens (`30 min` default) and refresh tokens (`7 days` sliding default) both carry `jti` and session-family `sid` claims. Endpoints: `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`.

- **Session expiration policy:** Each refresh rotation issues a new refresh token with `now + REFRESH_TOKEN_TTL_DAYS` (`7` days sliding window) and extends `auth_sessions.expires_at` accordingly. Set `SESSION_MAX_LIFETIME_DAYS > 0` to enforce an explicit absolute session ceiling across rotations (`0` = sliding only).
- **Rotation & reuse detection:** `POST /api/v1/auth/refresh` atomically consumes the presented refresh token (`consumed_at`) and issues a replacement pair. Presenting an already-consumed refresh token revokes the entire session family (`auth_sessions.revoked_at`), invalidating both its refresh tokens and outstanding access tokens while leaving unrelated sessions for the same user active.
- **Lost refresh-response edge case:** If a network drop occurs after the server commits rotation `R1 → R2` and the client retries with `R1`, the server detects reuse of `R1`, revokes the session family (`401 token_reused`), and the frontend clears local tokens so the user signs in again.
- **Cross-tab frontend refresh:** Uses `navigator.locks.request('resqgrid_token_refresh', ...)` so concurrent tabs re-read `localStorage` inside the lock and reuse rotated tokens instead of replaying consumed ones, paired with `BroadcastChannel('resqgrid_auth')` for non-sensitive `logout`/`session_revoked`/`refresh_completed` notifications. Browsers without Web Locks fail closed (`clearTokens()` + re-login) rather than issuing uncoordinated refreshes.
- **Wave 0 → Wave 1A upgrade note:** Legacy Wave 0 JWTs without `sid`/`jti` claims are rejected (`401`); existing user accounts remain preserved in `users` and require a one-time sign-in after deploying migration `0004_wave1a_auth_sessions`.

| Role | Can do |
|---|---|
| Public / `CITIZEN` | Submit SOS (`POST /api/v1/sos`, no account needed), view shelters, view and receive public alerts |
| `RESPONDER` | Everything above, plus triage/update SOS status, assign dispatch units, mutate shelter occupancy/capacity data, broadcast geo-fenced alerts, use telemetry controls |
| `ADMIN` | Same operational rights as `RESPONDER` |

**`AUTH_REQUIRED` semantics (read this before deploying):** a supplied Bearer token is *always* verified — an invalid token gets `401` and a `CITIZEN` token on a responder endpoint gets `403`. By default `AUTH_REQUIRED=true` (fail-closed), so a missing token on a responder endpoint returns `401`. Set `AUTH_REQUIRED=false` only for unauthenticated local development or legacy tests where missing tokens fall back to the original open local behaviour. A legacy `X-Command-Key` matching `COMMAND_KEY` still counts as an admin operator for broadcast compatibility. The citizen SOS portal never requires an account; if a citizen is signed in, their SOS is attached to their user id.

### Seeded demo credentials (local development only)

Created by `python -m app.seed`. These are demo accounts with publicly documented passwords — never deploy them as real credentials. Passwords are overridable via `DEMO_RESPONDER_PASSWORD` / `DEMO_ADMIN_PASSWORD`.

| Email | Password | Role |
|---|---|---|
| `responder@resqgrid.local` | `responder-demo-123` | RESPONDER |
| `admin@resqgrid.local` | `admin-demo-123` | ADMIN |
| `citizen@resqgrid.local` | `responder-demo-123` | CITIZEN |

## API Contracts

**Error envelope** — all API errors:

```json
{ "error": { "code": "invalid_transition", "message": "Cannot move SOS from acknowledged to pending", "details": { "previous_status": "acknowledged", "new_status": "pending" }, "request_id": "…" } }
```

**Idempotent SOS submission** — send `Idempotency-Key: <uuid>` on `POST /api/v1/sos`. The first request creates the record (`201`) and stores a SHA-256 hash of the canonical payload. Replaying the same key with the identical canonical payload and caller identity returns the sanitized original record (`200`, same `id`, no new row). Reusing the key with a different payload (or by a different authenticated user) returns `409` (`idempotency_conflict`). Anonymous submissions share a single anonymous idempotency scope (`citizen_id = null`), so colliding anonymous keys with differing payloads return `409` and replays never expose victim PII. A non-UUID key is a `422`.

**Sanitized SOS responses & CORS/JWT hardening** — public SOS endpoints (`POST /api/v1/sos`, anonymous/citizen `GET /api/v1/sos`, `GET /api/v1/sos/{id}`) never return `contact`, `notes`, `citizen_id`, `idempotency_key`, or `idempotency_hash`. Only authenticated `RESPONDER`/`ADMIN` callers receive `contact`, `notes`, and `citizen_id` (still omitting `idempotency_key`). `CORS_ORIGINS` defaults to `http://localhost:5173` (wildcard `*` is rejected because credentials are enabled), public registration always assigns `CITIZEN`, and `ENVIRONMENT != local` refuses startup if `JWT_SECRET` is empty or left as the demo placeholder.

**SOS state machine** — stored statuses are the original lowercase values. Allowed flow is forward-only: `pending → acknowledged → dispatched → resolved`, with `false_alarm` reachable from any non-terminal state and forward skips allowed (for example `pending → dispatched` from the Command Center). `resolved` and `false_alarm` are terminal. Anything else is a `409` (`invalid_transition`). Every transition writes an append-only audit row with `actor_id`, `previous_status`, `new_status`, `reason`, `request_id` and a UTC timestamp.

**Shelter capacity** — `PATCH /api/v1/shelters/{id}/occupancy` with `{"delta": n}` is a single atomic conditional update (`UPDATE … WHERE occupancy + delta BETWEEN 0 AND capacity`); a violation is a `409` (`capacity_conflict`), never a partial write.

**Pagination and filters** — list endpoints accept `limit` (default 20, hard cap 100) and `offset`, plus filters: SOS `severity`, `status`, `region`, bounding box; shelters `region`, `has_capacity`, `need`; alerts `region`, `severity`. Latitude/longitude and string/headcount bounds are enforced by Pydantic and violations are `422`.

**Alert catch-up** — `GET /api/v1/alerts?since=<iso_timestamp_or_alert_id>` returns alerts created after that point, so a reconnecting client can recover what it missed. The web client does this automatically after a WebSocket reconnect (exponential backoff, 1 s doubling to a 30 s cap), and answers server `ping` heartbeats with `pong`.

**Clustering and dispatch** — a new SOS of the same category within 200 m and 15 minutes of an active parent incident is linked as a duplicate (`parent_incident_id` set, parent's `duplicate_count` incremented, `is_duplicate: true` on the child). The map draws only parent pins, sized by cluster size. Responders assign units with `PATCH /api/v1/sos/{id}/assign` (`{"assigned_unit": "Unit-7"}`). `GET /api/v1/sos/{id}/recommendations` returns shelters with free capacity that support *all* of the ticket's `required_needs` (`medical` / `food` / `power`), each with `distance_km` and `eta_minutes` (ETA = distance ÷ 30 km/h urban response speed), nearest ETA first.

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
# Seed sample shelters, the initial alert and the demo users above
python -m app.seed

# Run the backend test suite (28 tests)
python -m pytest -v

# Apply migrations to a fresh or existing database (including 0003_wave0_idempotency_hash)
alembic upgrade head
```

> **Upgrading an existing local SQLite database (`resqgrid.db`):** If your `resqgrid.db` was originally created via `create_all()` without an `alembic_version` table, stamp the prior schema first (`alembic stamp 0002_production_base`) and then run `alembic upgrade head`, or delete `resqgrid.db` and run `alembic upgrade head && python -m app.seed`. Startup `init_db()` also runs a defensive column check for `idempotency_hash` so un-migrated local DBs do not crash on boot.

Backend Swagger docs are available at http://localhost:8000/docs.

### Frontend

```bash
cd frontend
npm install
npm run dev           # http://localhost:5173 (Vite proxies /api, /ws, /health, /metrics to :8000)
npm run build         # production build to dist/ (includes sw.js and manifest.webmanifest)
```

### Verification checklist

1. `python -m pytest -v` in `backend/` — 28 passed (original 18 plus auth/RBAC, idempotency, state-machine, capacity, pagination/bounds, catch-up, clustering/recommendations, assignment tests).
2. `npm run build` in `frontend/` — clean, and `dist/` contains `sw.js` + `manifest.webmanifest`.
3. With both servers running: submit an SOS in the Citizen tab, replay it from the queue by going offline/online, sign in to the Command Center with the demo responder, triage the ticket, assign a unit, and open its shelter matches.

## API Table

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Liveness |
| GET | `/ready` | Readiness (DB + Redis, degraded-aware) |
| GET | `/metrics` | Prometheus-format metrics |
| POST | `/api/v1/auth/register` (201) | Register (citizen by default), returns token pair |
| POST | `/api/v1/auth/login` | Login, returns token pair + user (IP/account rate-limited) |
| POST | `/api/v1/auth/refresh` | Rotate refresh token and issue a new token pair (IP/session rate-limited) |
| POST | `/api/v1/auth/logout` | Revoke the current session family (accepts Bearer access or refresh token) |
| GET | `/api/v1/auth/me` | Current user (Bearer required) |
| GET | `/api/v1/audit?entity=&action=&limit=&offset=` | Paginated append-only audit log (responder/admin gated) |
| POST | `/api/v1/sos` (201) | Create SOS (public; optional `Idempotency-Key` header; rate-limited per user/IP when enabled) |
| GET | `/api/v1/sos?severity=&status=&region=&limit=&offset=` | List/filter SOS (paginated) |
| GET | `/api/v1/sos/{id}` | Get SOS (includes cluster + assignment fields) |
| PATCH | `/api/v1/sos/{id}/status` | Transition status (state machine, responder-gated) + audit log |
| PATCH | `/api/v1/sos/{id}/assign` | Assign a dispatch unit (responder-gated) |
| GET | `/api/v1/sos/{id}/recommendations` | Needs-aware shelter matches with distance + ETA |
| POST/GET | `/api/v1/shelters` | Create (responder-gated) / list shelters (SQL `need` filter + pagination) |
| GET | `/api/v1/shelters/nearest?lat=&lon=` | Nearest shelters (PostGIS when available, else haversine) |
| PATCH | `/api/v1/shelters/{id}/occupancy` | Atomic occupancy delta (responder-gated, 409 on capacity violation) |
| POST | `/api/v1/alerts/broadcast` (201) | Broadcast geo-fenced alert (responder-gated) |
| GET | `/api/v1/alerts?since=&severity=&limit=&offset=`, `/api/v1/alerts/for-location?lat=&lon=` | List / catch-up / geo-fence match |
| GET | `/api/v1/alerts/stream` | Real-time SSE alert stream (`Last-Event-ID`/`since` catch-up, heartbeat) |
| WS | `/ws/alerts` | WebSocket real-time feed (`scope=responder` requires RESPONDER/ADMIN role) |
| GET | `/api/v1/telemetry` | Pod count, p95 latency, queue depth (pending SOS), DB/Redis health, `broadcast_mode`, uptime |
| POST | `/api/v1/telemetry/simulate-surge` | `{virtual_users, duration_s}` — generates synthetic SOS rows in-process (capped at 200 inserts per call) |

## Honest Limitations

- Without a local Redis server, Pub/Sub fan-out and rate-limit counters are in-memory and single-process (`broadcast_mode: memory`); run multiple workers only with a real Redis.
- Surge simulation caps real DB inserts at 200 per call to protect the DB; larger VU counts are reported as a plan.
- PostGIS paths are dialect-guarded and were verified by code inspection + SQLite fallback tests in this environment; they activate automatically on a PostgreSQL database with the PostGIS extension (migration `0002` creates the geography columns and GiST indexes there).
- `AUTH_REQUIRED` defaults to `true` (fail-closed) — also change `JWT_SECRET` and replace the demo accounts before any real deployment.

## Design — unslop pass

- **Product:** Emergency SOS coordination for citizens and district responders during floods, fire, medical and trapped events
- **Character:** Calm under pressure, exact, resolute
- **World:** Night-shift operations room, paper incident maps, field radio — ink-tinted neutrals, grid references
- **Moments:** The live Leaflet map carries all rich/semantic color (shelter, hazard and SOS pins only); the SOS submit action is one solid signal-red block, the only saturated red in the chrome
- **Signature:** Grid-reference readout — coordinates and telemetry figures in IBM Plex Mono with tabular figures, and a small static live-status dot in the header

Tokens: ink light ramp (page `#f5f7fa`, card `#ffffff`, raised `#eceff4`, text `#111827` / `#4b5565` / `#6b7487`, hairline at 8%); dark ink header only (`#0b0d14`); one accent, signal red `#b91c1c`, reserved for the SOS action, the active alert banner and the severity-critical dot; selection is an ink fill, never red. Semantic hues (`#16a34a`, `#dc2626`, `#b45309`, `#1d4ed8`) appear only as small status dots and map pins. Type is IBM Plex Sans (400–600) with IBM Plex Mono for coordinates, counts and telemetry; spacing on a 4px scale; radius 8px controls, 12px cards, 16px panels; Lucide icons only, no emoji; motion is `transition-colors` at 120–180ms on `cubic-bezier(0.22, 1, 0.36, 1)`, with hairline borders and a single light card shadow for depth. All UI added by the production upgrade (sign-in, filters, queue badges, cluster counts) uses the same tokens.

Design pass: unslop by Damir Sokolovsky (@heydamir), CC BY 4.0 — https://github.com/heydamir/unslop
