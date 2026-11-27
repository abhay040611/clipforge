# API Documentation

_Status (Phase 2): one route exists, `GET /api/v1/health` (below). Interactive docs: `/api/docs`. Feature routes are built from
Phase 3; this file will then be generated from the FastAPI OpenAPI schema and kept in sync._

## Implemented HTTP routes
| Route | Response |
|---|---|
| `GET /api/v1/health` | `200 {"status":"ok","database":"ok","schema_revision":"…"}` or `503 {"status":"degraded","database":"unreachable"}` (no connection details) |

Run: `cd backend; .venv\Scripts\python.exe -m uvicorn app.main:app --port 8000`

## EDL (edit decision list)
Pydantic model `backend/app/schemas/edl.py`; JSON Schema for the web editor `backend/schemas/edl.schema.json`
(regenerate: `python -m app.schemas.export`; a test fails if it is stale).

## Existing CLI interfaces (working, tested)

### Editing engine — system Python
```
python -m engine edit <video> --type youtube|podcast|gaming|reels [--platform shorts|tiktok|instagram]
                         [--captions|--no-captions] [--reframe fit|crop|blur] [--no-cuts]
                         [--language hi|en] [--model auto|small|medium|large-v3|large-v3-turbo]
python -m engine clips <video> [--count N] [--length 45] [--clips-file clips.json] [--auto] [--platform shorts]
python -m engine transcribe <video>
python -m engine qc <video> --type <type> [--platform …]
python -m engine watch [--interval 10] [--reels N]
```
Exit codes: 0 = QC PASS, 2 = QC FAIL, 1/other = error. `clips.json` = `[{"start": s, "end": s, "title": "…"}]`.

### ClipForge (legacy) — `.venv`
```
.venv\Scripts\python.exe clipforge.py <videos|folders> [--download URL] [--watch] [--layout auto|blur|crop]
                                     [--platform reels|shorts|tiktok…] [--language hi] [--no-captions] [--caption-y N]
```

## Planned SaaS API (Phase 2 contract, summary)
| Area | Routes (prefix `/api/v1`) |
|---|---|
| Auth | `POST /auth/signup`, `/auth/login`, `/auth/logout`, `/auth/verify-email`, `/auth/forgot-password`, `/auth/reset-password`, `GET /auth/google/start`, `/auth/google/callback`, `GET /me`, `DELETE /me` |
| Projects & media | `GET/POST /projects`, `POST /uploads` (presigned multipart), `POST /uploads/{id}/complete` |
| Jobs | `POST /jobs`, `GET /jobs/{id}`, `GET /jobs/{id}/events` (SSE), `POST /jobs/{id}/cancel`, `POST /jobs/{id}/retry` |
| Clips | `GET /projects/{id}/clips`, `GET /clips/{id}`, `PUT /clips/{id}/edl` (new version), `GET /clips/{id}/versions` |
| Exports | `POST /clips/{id}/exports`, `GET /exports/{id}` (presigned download) |
| Billing | `GET /plans`, `POST /billing/checkout`, `POST /billing/cancel`, `GET /billing/invoices`, `POST /webhooks/razorpay`, `POST /webhooks/stripe` |
| Credits | `GET /credits` (balance + ledger) |
| Admin | `/admin/users`, `/admin/jobs`, `/admin/payments`, `/admin/credits`, `/admin/providers`, `/admin/health`, `/admin/flags` |
