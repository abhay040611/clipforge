# Test Report

Earlier engine audit (18/18 regression tests, A/V + subtitle sync measurements): see `INTEGRATION_REPORT.md`.

---

## Phase 3 — 2026-11-27 (branch `saas/phase-3-auth`)

Real services (Docker): Postgres 16, Redis 7, SeaweedFS S3. Each run uses its own database, S3 bucket and Redis key
prefix, all removed afterwards (verified: 0 test databases, 0 test buckets, 0 test keys left).

| # | Test | Result |
|---|---|---|
| 1 | Backend suite `cd backend; .venv\Scripts\python.exe -m pytest -q` | **PASS 72/72** (28 s) |
| | Auth (`test_auth.py`): signup→verify→login→me→logout; argon2id storage; anti-enumeration (signup, login, reset); weak passwords; lockout + expiry; per-email rate limit → 429; token single use + expiry; reset revokes sessions; CSRF; forged/expired sessions; password change signs out others; hard delete; anonymised delete with credit history (email reusable); Google OIDC happy path + 6 rejection cases (aud, iss, email_verified, nonce, exp, state) | pass |
| | Projects/uploads (`test_projects_uploads.py`): real presigned PUT of an ffmpeg-made MP4 → validated (320x240, 2 s, audio), downloaded byte-identical; text-as-video rejected and deleted; **HLS / ffconcat / DASH playlists disguised as .mp4 rejected (SSRF)**; size mismatch; 4 bad extensions; traversal file name; unverified user blocked; **user isolation (9 cross-user attempts → 404)**; anonymous → 401; project delete removes media; admin RBAC + suspension; security headers | pass |
| | Phase 2 schema, EDL and health tests | pass |
| 2 | Live server `uvicorn app.main:app` against the dev DB | `/api/v1/health` 200 at schema `d69d54c2a3e3`; OpenAPI lists 23 paths |
| 3 | Engine regression `python -m unittest discover -s tests` | **PASS 16/16** |

**Bugs found and fixed:** non-IP client addresses crashed audit inserts (INET column) → `client_ip()` and `audit()`
store only valid IPs. Self-review found an SSRF risk in upload probing → magic-byte sniff + forced demuxer + tests.

**Not tested:** Google sign-in against real Google (no credentials yet; token exchange mocked); SMTP delivery (memory
backend in tests); behaviour behind a reverse proxy.

---

## Phase 2 — 2026-11-27 (branch `saas/phase-2-schema`)

Run on Docker Desktop (engine 29.9.3): PostgreSQL 16-alpine, Redis 7-alpine, SeaweedFS 4.55 (S3). All three healthy.
Each DB test run creates a throwaway database, migrates it, and drops it afterwards (verified: 0 left behind).

| # | Test | Command | Result |
|---|---|---|---|
| 1 | Backend suite (29 tests) | `cd backend; .venv\Scripts\python.exe -m pytest -q` | **PASS 29/29** (5.5 s) |
| | EDL schema: valid sample, JSON round trip, 9 invalid documents rejected, exported JSON schema current | `tests/test_edl.py` | 12/12 |
| | Migration creates every model table; **autogenerate diff between models and migration is empty**; downgrade to base then upgrade again | `tests/test_schema.py` | pass |
| | DB-enforced: case-insensitive unique email; role CHECK; webhook event idempotency (provider + event id); unique provider payment id; credit balance can't drop below holds; ledger idempotency key; one live subscription per user; job progress / status / idempotency checks | `tests/test_schema.py` | pass |
| | DB-enforced append-only: UPDATE/DELETE on `credit_ledger` and `audit_logs` raise; ON DELETE SET NULL may clear a link but not rewrite it | `tests/test_schema.py` | pass |
| | Deleting a user cascades content; blocked when payments or credit history exist (→ soft delete) | `tests/test_schema.py` | pass |
| | `/api/v1/health` reports schema revision; when DB is down returns 503 without leaking host/password | `tests/test_health.py` | pass |
| 2 | Dev database migrated | `alembic upgrade head` | at `d69d54c2a3e3 (head)` |
| 3 | Engine regression tests (Phase 1) | `python -m unittest discover -s tests` | **PASS 16/16** — engine untouched |

Not tested in Phase 2: S3 bucket operations (no storage client yet — Phase 3), Redis usage (queue arrives in Phase 4).

---

## Phase 1 — 2026-11-27 (branch `saas/phase-1-audit`)

All runs below were actually executed on this PC (RTX 3050 6 GB, Python 3.12.10, FFmpeg 9.1) on **copies** of
existing samples in `samples/phase1/`. Logs: `samples/phase1/*.log` (not committed).

| # | Test | Command | Result |
|---|---|---|---|
| 1 | Engine unit tests (new, 16 tests: cut planning, remap, duration limit, filler ranges, frame snap, ffmpeg expression grouping, reframe filters, caption remap, presets, path-traversal-safe names) | `python -m unittest discover -s tests -v` | **PASS 16/16** (0.004 s) |
| 2 | Engine full edit, 66 s talk → 9:16 Shorts | `python -m engine edit samples/phase1/p1_talk.mp4 --type reels --platform shorts` | **QC PASS**. GPU transcription (large-v3-turbo fp16, language en 100%), 49% removed, 107 caption events, −14.4 LUFS / −1.5 dBTP, 33.4 s output, **46.8 s wall time** |
| 3 | Engine auto Shorts | `python -m engine clips samples/phase1/p1_talk.mp4 --count 2 --auto` | **QC PASS**, but only **1 of 2** clips produced: the 65 s source has no two non-overlapping 45 s windows. Transcript cache reused. 18.4 s |
| 4 | Legacy ClipForge pipeline, 60 s sample copy | `.venv\Scripts\python.exe clipforge.py samples/phase1/p1_sample.mp4` | **FAIL** (exit 1), reproduced twice (once alone). Scenes, transcribe, cut, audio stages succeed; **Remotion render fails**: `Compositor error: No frame found at position …` (2.2 s and 0.7 s into `clip_p1_sample.mp4`, a 40.5 s H.264 with B-frames). `clipforge.py`, `remotion/` and config are unchanged since the baseline commit; `output/clipforge/sample_test_reels.mp4` shows it rendered earlier the same day. Root cause **not yet diagnosed**. Engine is unaffected |

### Conclusions
- The **editing engine works** end to end and remains the planned render core for the SaaS (Phase 4).
- The **legacy ClipForge Remotion render is currently broken** on this machine. Not modified in Phase 1 (preservation
  rule); tracked as a separate fix.
- Auto-pick (`highlights.py`) behaves as documented and is not intelligent; replaced in Phase 5.

### Not tested in Phase 1
Anything SaaS (none exists yet). Multi-hour inputs (memory issue E4 found by code reading, not by run).
