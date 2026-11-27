# API Documentation

_Status (Phase 3): auth, account, projects, uploads and admin routes are live and tested. Jobs, clips,
exports and billing arrive in later phases._

## Implemented HTTP routes (Phase 3)
All under `/api/v1`. Auth = `cf_session` cookie. Every authenticated `POST/PUT/PATCH/DELETE` must send header
`X-CSRF-Token` equal to the `cf_csrf` cookie. Errors are `{"detail": "..."}`. Other users' ids return 404.

| Method & route | Auth | Body → response |
|---|---|---|
| `GET /health` | — | `200 {status, database, schema_revision}` / `503 {status:"degraded"}` |
| `POST /auth/signup` | — | `{email, password, display_name?}` → `202` generic message (same for existing emails); sends verification email |
| `POST /auth/verify-email` | — | `{token}` → `200` / `400` invalid or expired |
| `POST /auth/resend-verification` | — | `{email}` → `202` generic |
| `POST /auth/login` | — | `{email, password}` → `200 UserOut` + cookies / `401` / `423` locked / `429` |
| `POST /auth/logout` | session | → `200`, session revoked, cookies cleared |
| `POST /auth/forgot-password` | — | `{email}` → `202` generic; emails a 30-min reset link |
| `POST /auth/reset-password` | — | `{token, password}` → `200` (all sessions revoked) / `400` / `422` weak |
| `GET /auth/google/start` | — | `302` to Google (404 if not configured) |
| `GET /auth/google/callback` | — | `302` to `APP_BASE_URL/dashboard` with session cookies |
| `GET /me` | session | `UserOut {id, email, display_name, role, email_verified, has_password}` |
| `POST /me/password` | session | `{current_password, new_password}` → `200`, other sessions revoked |
| `DELETE /me` | session | `{password?, confirm:"DELETE"}` → `200`; media deleted; account deleted or anonymised |
| `GET /projects` · `POST /projects` | session | list · `{name}` → `201 ProjectOut` |
| `GET /projects/{id}` · `DELETE /projects/{id}` | session | ProjectOut · deletes project + its media |
| `GET /projects/{id}/assets` | session | `[AssetOut]` |
| `POST /uploads` | verified | `{project_id, filename, size_bytes}` → `201 {asset_id, method:"PUT", url, headers, expires_in}` |
| `POST /uploads/{asset_id}/complete` | verified | → `200 AssetOut {status:"validated", duration_s, width, height, fps, has_audio}` / `422` rejected |
| `GET /assets/{id}` · `GET /assets/{id}/download` | session | AssetOut · `{url, expires_in}` presigned GET |
| `GET /admin/users?q=&limit=&offset=` | admin, support | `{total, items}` |
| `POST /admin/users/{id}/status` | admin | `{status: active or suspended}` |
| `POST /admin/users/{id}/role` | admin | `{role: user, support or admin}` |
| `GET /admin/audit?action=&limit=` | admin | audit entries |

**Upload flow:** `POST /uploads` → client `PUT`s the file to `url` with the given `Content-Type` → `POST /uploads/{id}/complete`.

Run locally: `cd backend; .venv\Scripts\python.exe -m uvicorn app.main:app --port 8000` · interactive docs at `/api/docs`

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

## Planned routes (not built yet)
| Area | Routes (prefix `/api/v1`) |
|---|---|
| Jobs | `POST /jobs`, `GET /jobs/{id}`, `GET /jobs/{id}/events` (SSE), `POST /jobs/{id}/cancel`, `POST /jobs/{id}/retry` |
| Clips | `GET /projects/{id}/clips`, `GET /clips/{id}`, `PUT /clips/{id}/edl` (new version), `GET /clips/{id}/versions` |
| Exports | `POST /clips/{id}/exports`, `GET /exports/{id}` (presigned download) |
| Billing | `GET /plans`, `POST /billing/checkout`, `POST /billing/cancel`, `GET /billing/invoices`, `POST /webhooks/razorpay`, `POST /webhooks/stripe` |
| Credits | `GET /credits` (balance + ledger) |
| Admin | `/admin/users`, `/admin/jobs`, `/admin/payments`, `/admin/credits`, `/admin/providers`, `/admin/health`, `/admin/flags` |
