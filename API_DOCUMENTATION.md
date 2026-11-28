# API Documentation

_Status (Phase 10): auth, account, projects, uploads, jobs, credits, clips/EDL editing, exports, billing and admin
routes are live and tested. Every route except the public ones (health, auth, plans, webhooks) needs a session; this is
checked by a test that sweeps all routes. Request bodies are capped at 4 MB (413)._

## Implemented HTTP routes (Phases 3–4)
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
| `POST /uploads` | verified | `{project_id, filename, size_bytes, kind? (source, broll, music), rights_confirmed? (required for broll/music)}` → `201 {asset_id, method:"PUT", url, headers, expires_in}` |
| `POST /uploads/{asset_id}/complete` | verified | → `200 AssetOut {status:"validated", duration_s, width, height, fps, has_audio}` / `422` rejected |
| `GET /assets/{id}` · `GET /assets/{id}/download` | session | AssetOut · `{url, expires_in}` presigned GET |
| `POST /jobs` | verified | `{kind:"analyze", asset_id, language?}` or `{kind:"render", asset_id, clips:[{start,end,title?}], platform?, captions?}`, optional `idempotency_key` → `202 Job` / `402` not enough credits / `409` video not ready |
| `GET /jobs?project_id=` · `GET /jobs/{id}` | session | `Job {id, kind, status, stage, progress, attempts, credits_held, error_code, error, result}` |
| `GET /jobs/{id}/events` | session | Server-sent events: `progress` `{stage, progress, message}` … then `end` (final Job) |
| `POST /jobs/{id}/cancel` · `POST /jobs/{id}/retry` | session · verified | Job / `409` |
| `POST /jobs` (moments) | verified | `{kind:"moments", asset_id, preset?, count? (1-20), use_ai? (default true)}` → `202 Job`; needs a finished analyze job first |
| `GET /jobs/{id}/candidates` | session | ranked `[{id, rank, start, end, title, title_is_quote, category, total_score, method, score_label, scores:{10 dims: {score, rationale, evidence}}, hooks:[{style, text, is_quote, verified}], rejected_hooks, refinements, transcript, why}]` |
| `POST /jobs` (render from candidates) | verified | `{kind:"render", asset_id, candidate_ids:[...]}` instead of `clips` |
| `POST /clips` | verified | `{candidate_id, aspect? (9:16, 1:1, 16:9, 4:5), preset?, caption_template? (bold_pop, clean_subtitle, karaoke, boxed, minimal), language_mode? (source, hinglish_latin), captions?, music_asset_id?, broll?:[{asset_id,t,d}]}` → `202` edit job; result `{clip_id, version, export_id, qc_passed, edit_notes, framing}` |
| `GET /clips?project_id=` · `GET /clips/{id}` | session | clips with versions + exports; `GET /clips/{id}` includes the current EDL |
| `GET /clips/{id}/versions/{n}` | session | `{version, author: ai or user, edl}` |
| `PUT /clips/{id}/edl` | session | `{edl, base_version}` → new version (`409` if someone saved first, `422` invalid EDL or source change, `404` for assets you don't own) |
| `POST /clips/{id}/export` | verified | `{version?}` → `202` export job |
| `GET /exports/{id}` | session | `{status, aspect, resolution, qc, url, thumbnail_url, srt_url}` (SRT caption sidecar) |
| `GET /assets?kind=` | session | the caller's validated assets of a kind (`source`, `broll`, `music`, `render`) |
| `GET /jobs/{id}/outputs` | session | render outputs `[{asset_id, title, start, end, duration_s, qc_passed, qc, url, thumbnail_url}]` |
| `GET /credits` | session | `{balance, held, available, ledger:[…]}` |
| `POST /admin/users/{id}/credits` | admin | `{amount, note, idempotency_key}` → `{applied, balance, held, available}` |
| `POST /uploads` with `multipart: true` | verified | → `{asset_id, method:"MULTIPART", part_size, parts}` (resumable) |
| `POST /uploads/{id}/parts` | verified | `{part_numbers:[1..100 at a time]}` → `{urls:{n: signed PUT url}}`; the browser keeps each part's `ETag` |
| `GET /uploads/{id}/parts` | verified | parts already stored `{part_size, parts:[{n, etag, size}]}` (resume) |
| `POST /uploads/{id}/complete` (multipart) | verified | `{parts?:[{n, etag}]}`; `400` while any part is missing |
| `DELETE /uploads/{id}` | verified | abort a pending upload |
| `POST /jobs` analyze `auto_moments` | verified | `{..., auto_moments:{preset, count, use_ai}}` starts a moments job when analysis succeeds |
| `GET /dashboard` | session | `{videos_processed, source_minutes, clips, exports, credits, active_jobs, recent_projects, recent_exports}` |
| `GET /exports` | session | export list with signed download + thumbnail URLs |
| `GET /brand-kit` · `PUT /brand-kit` | session | `{preset, aspect, caption_template, language_mode, captions}` defaults for new clips |
| `PATCH /me` | session | `{display_name}` |
| `GET /auth/providers` | — | `{password: true, google: bool}` |
| `GET /billing/plans` | — | plans with limits and prices (`available` only when the provider is configured) |
| `GET /billing/subscription` | session | `{plan, subscription:{provider, status, cancel_at_period_end, current_period_end}, pending_checkout, credits}` |
| `POST /billing/checkout` | verified | `{plan, interval: month or year, provider: razorpay or stripe}` → Razorpay: `{key_id, subscription_id, ...}` for Checkout.js; Stripe: `{url}`. **Grants nothing**: credits arrive with the verified webhook |
| `POST /billing/cancel` · `POST /billing/change-plan` | verified | cancel at period end · `{plan, interval}` (upgrade now, downgrade at renewal) |
| `GET /billing/invoices` · `GET /billing/invoices/{id}` | session | list · printable HTML invoice |
| `POST /webhooks/razorpay` · `POST /webhooks/stripe` | provider signature | `400` bad signature, `200 {status: duplicate}` for replays, `500` = processing failed (provider retries) |
| `GET /admin/billing/summary` · `GET /admin/payments` | admin, support | revenue, subscriptions, failures · payment list |
| `POST /admin/payments/{id}/refund` | admin | `{amount_minor?, reason}` → provider refund; credits removed on the provider's confirmation |
| `GET /admin/users?q=&limit=&offset=` | admin, support | `{total, items}` |
| `POST /admin/users/{id}/status` | admin | `{status: active or suspended}` |
| `POST /admin/users/{id}/role` | admin | `{role: user, support or admin}` |
| `GET /admin/audit?action=&limit=` | admin | audit entries |
| `GET /metrics` | internal network only (not routed by the proxy); `Authorization: Bearer $METRICS_TOKEN` when set | Prometheus text format: requests/latency by route template, jobs by kind/status, stuck jobs, queue lengths, unprocessed webhooks, dependency up |
| `GET /assets/{id}/preview` | session (owner) | `{url, proxy, width?, height?}`: the 540p editor proxy when it exists, else the original (inline, short-lived URL) |
| `GET /me/sessions` | session | signed-in devices `[{id, current, created_at, expires_at, ip, user_agent}]` |
| `DELETE /me/sessions/{id}` | session | sign that device out (your own sessions only, else 404); signing out the current one clears cookies |
| `GET /usage?days=` | session | your credits used, minutes analysed, exports per day + totals (1–365 days) |
| `GET /admin/health` | admin, support | database (schema revision), Redis (queue lengths), storage, workers (celery ping), disk, ffmpeg, AI provider, payment providers — each `{ok, ms, …}`, no connection details |
| `GET /admin/jobs?status=&kind=&limit=` | admin, support | all users' jobs with email |
| `POST /admin/jobs/{id}/cancel` | admin | cancel any user's job (credits returned) |
| `POST /admin/jobs/reap?queued_minutes=60&running_minutes=30` | admin | fail stuck jobs and return their credits → `{reaped, job_ids}` |
| `GET /admin/flags` · `PUT /admin/flags/{key}` | admin, support (read) · admin (write) | `signups_enabled`, `uploads_enabled`, `ai_moments_enabled`; `{enabled}`; audited |
| `GET /admin/errors?limit=` | admin, support | failed jobs, webhook failures, media cleanup failures, unprocessed webhook count |
| `GET /admin/analytics?days=` | admin, support | new users, minutes uploaded, exports per day; jobs by kind/status; AI cost; credits charged |

**Credits:** 1 credit per started minute of source (analyze) or of each clip (render); moments: 1 credit with the heuristic method, 1 per started 10 minutes of source when Claude is used. Presets: `podcast_viral`, `business_authority`, `educational`, `motivational`, `gaming_highlights`, `interview`, `storytelling`, `documentary`, `news_commentary`, `cinematic_reels`. Held when a job is submitted, charged when it succeeds, returned if it fails or is cancelled.

**Upload flow:** `POST /uploads` → client `PUT`s the file to `url` with the given `Content-Type` → `POST /uploads/{id}/complete`.

Run locally: `cd backend; .venv\Scripts\python.exe -m uvicorn app.main:app --port 8000` · interactive docs at `/api/docs`

## EDL (edit decision list)
Rules enforced on save: segments in source order without overlaps; every timed item inside the clip; `captions.font_size` optional (unset = the template's size).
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
| URL ingest | disabled (see `SECURITY.md`) |
| Team workspaces, API keys | not planned yet |
