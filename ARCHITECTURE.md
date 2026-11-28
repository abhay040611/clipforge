# ClipForge AI — Architecture

_Status: Phase 2 built the schema (`backend/app/db/models.py`, migration `d69d54c2a3e3`), the EDL schema
(`backend/app/schemas/edl.py`) and local infra; Phase 4 the jobs/workers and engine adapter; Phase 5 the intelligence layer
(`backend/app/intelligence/`). Differences from the plan below: topics use lexical cohesion (no embedding model yet),
no speaker diarization or audio-emotion signal yet. Phase 6 built editing (`backend/app/editing/`: EDL builder, captions, face tracking, renderer); differences: no
split-screen layout, b-roll from user uploads only (stock provider not connected). Nothing below the "Current system" section is built yet. Phase 2 turns this into a
reviewed schema and service contracts; each later phase updates this file with what actually exists._

---

## 1. Current system (as audited, see `docs/PHASE1_AUDIT.md`)

```
 CLI / watch folder / .bat launchers / Claude skills
        │
        ├── python -m engine  (system Python)        transcribe → cut → captions(.ass) → ffmpeg render → QC
        └── clipforge.py      (.venv)                scenes → transcribe → VAD cut → loudness → Remotion → export check
                        shared: FFmpeg 9.1, faster-whisper 1.2.1, input/ output/ work/
```

Single user, single process, local files, no network services.

---

## 2. Target system

```
                    ┌──────────────────────── web/ (Next.js, TS, Tailwind, shadcn/ui) ─────────────────────┐
                    │ landing · auth · dashboard · upload · processing · clips · editor · export · billing │
                    │ admin                                                                                 │
                    └───────────────┬─────────────────────────────────────────────┬────────────────────────┘
                                    │ HTTPS JSON + SSE (job progress)              │ presigned PUT/GET
                    ┌───────────────▼──────────────────┐                ┌──────────▼──────────┐
                    │ backend/app  (FastAPI)           │                │ Object storage (S3   │
                    │ auth · projects · uploads · jobs │──signs URLs───►│ API: SeaweedFS dev /     │
                    │ clips/EDL · exports · billing    │                │ any S3 in prod)      │
                    │ webhooks · credits · admin       │                └──────────▲──────────┘
                    └──────┬──────────────┬────────────┘                           │
                           │ SQLAlchemy   │ enqueue                                │ read source / write results
                    ┌──────▼─────┐  ┌─────▼──────┐   ┌────────────────────────────┴─────────────────────┐
                    │ PostgreSQL │  │ Redis      │──►│ Workers (Celery)                                   │
                    │            │  │ broker +   │   │  cpu queue:  ingest, probe, proxy, scenes, render  │
                    │            │  │ rate limit │   │  gpu queue:  transcribe, faces, embeddings         │
                    └────────────┘  └────────────┘   │  ai  queue:  LLM moment analysis, hooks            │
                                                     │  → backend/pipeline/*  → engine/ (wrapped, not     │
                                                     │    forked)                                         │
                                                     └────────────────────────────────────────────────────┘
```

### Repository layout (new code only; existing files stay where they are)

```
backend/
  app/            FastAPI: api/ (routers), core/ (config, security, rate limits), db/ (models, Alembic),
                  services/ (storage, credits, billing, email, audit), workers/ (Celery tasks)
  pipeline/       ingest, chunking, analysis, moments, scoring, hooks, editing, render adapter → engine/
  tests/
web/              Next.js app, own node_modules (never shares remotion/)
infra/            docker-compose.yml, Dockerfiles (api, worker-cpu, worker-gpu, web), Caddy/nginx
engine/, clipforge.py, remotion/, .claude/   unchanged; called through adapters
```

---

## 3. The core: video intelligence pipeline

Every stage reads/writes artifacts in object storage under `jobs/<job_id>/`, is idempotent (safe to retry), reports
real progress, and checks a cancel flag between chunks.

| # | Stage | Method | Memory bound |
|---|---|---|---|
| 1 | **Ingest** | Validate container with ffprobe (not extension), size/duration limits, SHA-256, store original | streamed |
| 2 | **Proxy** | 540p H.264 proxy + keyframe-dense for the browser editor | ffmpeg |
| 3 | **Audio chunks** | 16 kHz mono FLAC, 10-min chunks with 3 s overlap | one chunk |
| 4 | **Transcribe** | faster-whisper per chunk (engine's GPU/CPU + Hindi pre-detect logic), stitch on overlap by word time; language per chunk (Hinglish code-switching) | one chunk |
| 5 | **Signals** | VAD (Silero ONNX), pauses, per-second loudness/pitch (streamed), scene cuts (scdet + gradual detector), speaker turns (ONNX speaker embeddings + clustering), faces per sampled frame (ONNX detector) | streamed |
| 6 | **Structure** | Sentences → "thought units" (sentence groups bounded by pauses, speaker turns, discourse markers) → topic segments (embedding similarity change points) | text only |
| 7 | **Moment detection** | LLM reads topic segments with full surrounding context and proposes candidate moments by category (surprising claim, strong opinion, story, insight, humour, Q&A payoff, contrarian conclusion…). Each candidate must cite **verbatim transcript spans** | text only |
| 8 | **Boundary refinement** | Start on the hook sentence (skip warm-up/intro), end on a sentence end + pause after the payoff; never mid-word; widen if the payoff depends on an earlier setup. Deterministic code, checked against word timestamps | text only |
| 9 | **Scoring** | 10 dimensions (hook, curiosity, emotion, information, story, context completeness, retention, shareability, replay, ending), 0–10 each, rationale + evidence span per dimension; weighted by preset | text only |
| 10 | **Diversity** | MMR over topic embeddings so 10 clips aren't 10 takes on one topic | text only |
| 11 | **Hooks** | 3–5 hook variants per clip (curiosity, bold, question, revelation, contrarian), constrained to the clip's content | text only |
| 12 | **Auto-edit → EDL** | Preset rules produce an Edit Decision List (below) | — |
| 13 | **Render** | Engine render core from the EDL, input-seeked per clip, QC gate | ffmpeg |

### Anti-fabrication rules (enforced in code, not just prompts)
- Every quote, title or hook that claims to be what the speaker said is checked as a fuzzy-verbatim match against the
  transcript; failures are rejected and regenerated. Paraphrased hooks are labelled as on-screen text, not quotes.
- Scores are labelled "editorial quality estimate". The UI never says "viral score" or predicts views.
- Without an LLM provider configured, stages 7, 9 and 11 run a deterministic heuristic model and the result is
  labelled `method: heuristic` in the UI and API. No placeholder numbers.

### LLM abstraction
`pipeline/llm/` exposes `complete(messages, schema)` with provider adapters (Anthropic, OpenAI-compatible, local
endpoints). Structured JSON output validated with Pydantic; token usage and cost recorded per call
(`ai_provider_calls`). Provider and model are admin settings, keys only from environment/secret store.

---

## 4. Edit Decision List (EDL): the single source of truth

AI editing and manual editing produce the same document; the renderer only ever consumes an EDL.

```jsonc
{
  "version": 7, "aspect": "9:16", "preset": "podcast_viral",
  "source": {"asset_id": "…", "fps": 30},
  "segments": [{"src_in": 312.40, "src_out": 318.95}, …],          // trims/splits, source time
  "captions": {"template": "bold_pop", "font": "…", "position": {"y": 0.72},
               "language_mode": "hinglish_latin", "words": [{"t": 0.00, "d": 0.31, "text": "Yeh", "emph": false}, …]},
  "framing":  [{"t": 0, "mode": "track", "subject": "speaker_1", "box": […]}, …],
  "broll":    [{"t": 4.2, "d": 2.5, "asset_id": "…", "license": "user_upload", "transition": "crossfade"}],
  "audio":    {"music": {"asset_id": "…", "gain_db": -18, "duck": true}, "enhance": true, "target_lufs": -14},
  "titles":   [{"t": 0, "d": 2.0, "text": "…"}],
  "effects":  [{"t": 9.1, "type": "punch_in", "scale": 1.12}]
}
```

- Every save creates a new `clip_versions` row → server-side undo/redo history; the editor keeps a local undo stack too.
- Browser preview = proxy video + DOM/canvas overlay of the EDL (fast, approximate); export = engine render (exact, QC'd).

---

## 5. Data model (draft for Phase 2 review)

| Table | Key columns / notes |
|---|---|
| `users` | id (uuid), email (unique, citext), password_hash (argon2id, nullable for OAuth-only), email_verified_at, role (`user`/`support`/`admin`), status, deleted_at |
| `oauth_accounts` | user_id, provider, provider_subject (unique per provider) |
| `sessions` | id, user_id, token_hash, created/expires/revoked, ip, user_agent |
| `auth_tokens` | user_id, purpose (`verify_email`/`reset_password`), token_hash, expires_at, used_at |
| `projects` | id, owner_id, name, created_at — **every query filtered by owner** |
| `media_assets` | id, owner_id, project_id, kind (source/proxy/broll/music/render), storage_key, sha256, bytes, duration_s, probe json |
| `jobs` | id, user_id, project_id, kind, status (`queued/running/succeeded/failed/cancelled`), stage, progress (0–1, from real stage counters), attempts, max_attempts, error_code, error_detail, cancel_requested, credit_hold_id, timestamps |
| `transcripts` | asset_id, language(s), model, storage_key (words json), stats |
| `clip_candidates` | job_id, start/end, category, scores jsonb (10 dims + rationale + evidence), method (`llm`/`heuristic`), hooks jsonb, rank |
| `clips` / `clip_versions` | clip id, candidate_id, current_version; versions hold the EDL jsonb |
| `exports` | clip_version_id, resolution, aspect, format, status, asset_id, qc json |
| `brand_kits` | owner_id, fonts, colours, logo asset, caption template defaults |
| `plans` / `prices` | plan code, interval, currency, amount, monthly credits, limits (max duration, resolution, storage) |
| `subscriptions` | user_id, provider (`razorpay`/`stripe`), provider_sub_id, plan, status, current_period_end, cancel_at |
| `payments`, `invoices`, `refunds` | provider ids, amount, currency, status — **no card data ever** |
| `payment_events` | provider, provider_event_id (**unique** → webhook idempotency), signature_ok, payload, processed_at |
| `credit_ledger` | append-only: user_id, delta, kind (`grant`/`hold`/`capture`/`release`/`refund`/`admin_adjust`), ref (job/payment), balance_after; balance read with `SELECT … FOR UPDATE` |
| `usage_records` | job_id, source_minutes, processing_seconds, clips, export_resolution, storage_bytes, ai_cost_usd |
| `ai_provider_calls` | job_id, provider, model, tokens in/out, cost, latency, status |
| `audit_logs` | actor_id, action, target, ip, metadata, created_at (append-only) |

### Credits (anti-bypass)
1. Submit job → estimate credits from probed duration → **hold** in a transaction that locks the balance row; reject if insufficient.
2. Worker finishes → **capture** actual (≤ hold); failure/cancel → **release**.
3. Paid credits are granted only by the webhook handler after signature verification + server-side fetch of the
   payment/subscription status. The frontend's "success" redirect only shows a pending screen.

---

## 6. Scaling, reliability

- Queues: `cpu`, `gpu`, `ai` — each worker type scales independently; GPU worker concurrency = 1 per 6 GB card.
- Retries with exponential backoff for transient errors only; deterministic failures fail fast with an error code.
- Cancellation: API sets `cancel_requested`; stages check between chunks and kill ffmpeg subprocesses.
- Temp files under a per-job scratch dir, deleted in `finally`; nightly sweeper for orphans; lifecycle rules on storage.
- Capacity: concurrency and max source duration per plan; no "unlimited" processing.
- Deployment (Phase 12): `infra/compose.prod.yml` — Caddy TLS proxy (only published ports) → web (Next standalone) and
  `/api/*` → api; GPU worker (transcription) and render workers (NVENC) from one backend image (cpu/gpu targets);
  beat; backup; Prometheus + Grafana; data services on an internal network. Runbooks in `docs/runbooks/`.
- Performance (Phase 11): renders decode only the clip's window of the source; blurred backgrounds are blurred at quarter
  size; loudness converges in 2 passes; NVENC encode when available (VMAF-matched to x264); face sampling decodes each
  group of nearby segments once; transcription decodes the next chunk while the current one runs; render workers can
  cache sources locally (`SOURCE_CACHE_GB`); the editor plays a 540p proxy made in the background after analysis.
  Measurements: `TEST_REPORT.md` Phase 11, `DEPLOYMENT.md` capacity planning.

## 7. Security (summary — detail in `SECURITY.md`)
argon2id passwords · httpOnly SameSite session cookies + CSRF token · per-IP and per-account rate limits · lockout on
repeated failures · RBAC checked server-side on every route · object-level ownership checks · presigned URLs (short
TTL) for private media · uploads validated by ffprobe, size/duration caps, internal names are UUIDs · webhook
signature verification (Razorpay HMAC-SHA256, Stripe signed payloads) · secrets via environment only · audit log.
