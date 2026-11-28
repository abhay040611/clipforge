# ClipForge AI — Development Roadmap

Each phase ends with: tests executed (not just written), `TEST_REPORT.md` updated, `PROJECT_STATUS.md` updated with
completed features and known limitations, and the engine regression tests (`python -m unittest discover -s tests`)
re-run to prove the existing engine still works. A feature counts as done only when its exit test has passed.

Honest sizing: this is a multi-month product. Each phase below is one or more focused sessions, on its own branch.

| Phase | Scope | Exit criteria (must be executed) | Depends on |
|---|---|---|---|
| **1 ✅** | Inspect project, audit, architecture, dependency report, baseline tag, engine regression tests | Engine unit tests pass; engine + ClipForge end-to-end smoke runs recorded | — |
| **2 ✅** | Finalize DB schema (SQLAlchemy models + Alembic migration), API contract (OpenAPI skeleton), EDL JSON schema, `docker-compose` with Postgres 16 / Redis 7 / S3 (SeaweedFS) | Migration applies and rolls back on a fresh DB; EDL schema validates sample docs; compose stack healthy | Docker Desktop running |
| **3 ✅** | FastAPI backend: email/password auth (argon2id), email verification, password reset, sessions, Google OAuth, RBAC, rate limiting, lockout, account deletion, audit log, projects, presigned uploads | pytest: auth flows, lockout, rate limit, RBAC, **user isolation** (user B gets 404 on user A's objects), upload validation rejects non-video / traversal names | 2 |
| **4 ✅** | Engine integration: adapter with per-job dirs (fix E1/E2), SystemExit capture (E3), input-seeked clip render (E5), ffmpeg progress + cancel (E6); Celery cpu/gpu queues; jobs with retry/cancel; chunked transcription (E4) | Same video submitted by two users → separate transcripts; a cancelled job stops ffmpeg; 2-hour synthetic source transcribed with bounded RAM (measured); engine CLI tests still pass | 3 |
| **5 ✅** | Intelligence: structure (thought units, topics), LLM abstraction, moment detection, boundary refinement, 10-dim scoring with evidence, diversity, hooks, anti-fabrication verifier, heuristic fallback | Benchmark set (≥10 videos, hand-labelled moments): boundary accuracy (no mid-sentence cuts), precision@k vs labels, 0 unverifiable quotes | 4 |
| **6 ✅** | Auto-editing: EDL generator per preset (10 presets), caption templates (EN / HI Devanagari / Hinglish Latin), face detection + active-speaker reframe, B-roll suggestions (user uploads + licensed stock API), music + ducking, voice enhancement, punch-ins, title cards | Render QC PASS across presets; caption sync median ≤ 50 ms; reframe keeps face in frame ≥ 95% of sampled frames on test set | 5 |
| **7 ✅** | Next.js frontend: design system, landing, auth, dashboard, upload (resumable), processing (SSE real progress), clips gallery with score breakdown, export center, history, brand settings, account | Playwright: signup → upload → processing → clips → export happy path | 3, 4 |
| **8 ✅** | Editor: timeline, trim/split, aspect, captions edit/fonts/position, B-roll replace, music, audio, titles, undo/redo (EDL versions), preview, export | Playwright editor tests; exported render equals EDL (duration, caption text) | 6, 7 |
| **9 ✅** | Billing: plans, Razorpay (primary) + Stripe, subscriptions, credits ledger, webhooks (signature + idempotency), renewals, cancellation, refunds, invoices, failed payments, up/downgrade, admin billing | Provider **test mode** webhooks replayed: duplicate event credits once; forged signature rejected; frontend success without webhook grants nothing | 3 |
| **10 ✅** | Security hardening + test suite: OWASP review, dependency audit, signed URLs, admin dashboard (users, jobs, payments, credits, providers, health, logs, feature flags) | Security test suite; `/security-review` findings addressed | 3–9 |
| **11 ✅** | Performance: GPU NVENC option, proxy caching, parallel chunk transcription, render queue tuning | Throughput + failure rate measured on benchmark set | 4–6 |
| **12 ✅** | Production deployment: images, compose/K8s manifests, TLS, backups, monitoring (Prometheus/Grafana, Sentry-compatible), runbooks | Staging deploy from clean machine following `DEPLOYMENT.md` | all |

## Decisions already made
- Existing engine, ClipForge, Remotion and skills are wrapped, never rewritten in place.
- SaaS backend gets its own venv/container; system Python and `.venv` are never touched (see dependency report).
- ONNX Runtime preferred over PyTorch (avoids the CUDA library clash with ctranslate2).
- EDL is the contract between AI editing, the manual editor and the renderer.

## Open decisions for the owner
- LLM provider(s) and monthly AI budget.
- Licensed stock footage/music provider (e.g. one with an API and commercial licence).
- Hosting target (single GPU VPS vs. cloud with separate GPU workers).
- Plan prices, credit amounts and limits per plan.
