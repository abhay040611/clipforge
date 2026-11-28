# Project Status — ClipForge + Claude Code Editing Engine

## ClipForge AI (SaaS) — phase tracker

_Updated 2026-11-28 · branch `saas/phase-12-deploy` · baseline tag `baseline-pre-saas`_

| Phase | Status | Evidence |
|---|---|---|
| 1. Audit + architecture | **Done** | `docs/PHASE1_AUDIT.md`, `ARCHITECTURE.md`, `ROADMAP.md`, `TEST_REPORT.md` (16/16 unit tests, engine E2E QC PASS) |
| 2. Schema + infra | **Done** | `backend/` (29/29 tests), `infra/docker-compose.yml`, migration `d69d54c2a3e3` |
| 3. Backend + auth | **Done** | `backend/app/api/` (72/72 tests), `SECURITY.md` |
| 4. Engine integration + jobs | **Done** | `backend/app/services/jobs.py`, `backend/app/pipeline/` (95/95 tests, 2-hour benchmark) |
| 5. Intelligent clip detection | **Done** (heuristic tested; Claude path built, not run) | `backend/app/intelligence/`, 118/118 tests, benchmark |
| 6. Automatic editing | **Done** | `backend/app/editing/`, 149/149 tests, caption sync 27 ms, framing 100% on test clip |
| 7. Web frontend | **Done** | `web/` (Next.js 16), browser e2e 2/2, backend tests pass |
| 8. Video editor | **Done** | `web/src/app/(app)/clips/[id]/edit`, `web/src/lib/edl.ts`; browser 4/4, unit 9/9 |
| 9. Subscriptions & payments | **Done** (provider calls untested without keys) | `backend/app/billing/`, `web/src/app/(app)/billing`, 12/12 billing tests |
| 10. Security hardening + admin | **Done** (no external pen test) | `backend/tests/test_security.py` (12), `backend/app/api/admin_ops.py`, `web/src/app/(app)/admin`, `SECURITY.md`; browser 8/8 |
| 11. Performance | **Done** (one machine measured) | `backend/benchmarks/throughput.py` + `perf/`, renders 4.5× faster, 0/110 failures, `TEST_REPORT.md` |
| 12. Production deployment | **Done for staging** (not yet on a real server) | `infra/compose.prod.yml`, `infra/docker/`, `docs/runbooks/`, staging smoke 32/32 |

**Completed in Phase 1:** project audit; dependency conflict report; proposed architecture, EDL contract and draft
schema; roadmap with exit tests; engine regression unit tests (`tests/`); SECURITY / API / DEPLOYMENT docs (status
+ plan); baseline git tag.

**Completed in Phase 12:** production images (backend cpu/gpu, web; non-root), single-machine compose stack with Caddy
TLS (Let's Encrypt or internal CA), migrations on deploy, GPU transcription worker, NVENC render workers, scheduler,
daily verified database backups, Prometheus (9 alert rules) + Grafana dashboard, Sentry-compatible error reporting
without personal data, ops CLI (bootstrap, make-admin, backup, restore, restore-check), runbooks (deploy/upgrade/
rollback, backup-restore, incidents, secrets). Exit test: clean staging deploy following DEPLOYMENT.md, smoke 32/32.
Security fix: SMTP certificates are now verified. Not done: a real server/domain, Kubernetes, Alertmanager,
off-machine media backups, load testing, an external penetration test.

**Completed in Phase 11:** benchmark harness on 5 real videos with a before/after against the Phase 10 commit;
clip renders 4.5× faster (21.5 s → 4.4 s per clip, 0 failures in 110 renders, outputs equivalent): bounded source
decode, quarter-size background blur, 2-pass loudness, NVENC encode chosen by VMAF (auto, x264 fallback), one decode
pass for face sampling; transcription 9% faster (next chunk decoded ahead; parallel chunks measured and left off);
editor proxy (540p, background task after analysis); opt-in worker source cache; recommended 2 render workers per
GPU. Bug fixed: deleting a project/account with exports failed. Open: measured on one laptop only; the engine-based
`render` job kind still decodes unbounded.

**Completed in Phase 10:** security review of the whole branch (one High finding, fixed: Google sign-in could inherit
an account someone else pre-registered with the victim's email); dependency audit (pip-audit, npm audit: none
found); route sweeps proving every private route needs a session and every admin route a role; 4 MB request cap;
EDL size caps; signed-in devices list with per-device sign-out; account deletion now database-first; download-name
sanitising; stuck-job reaper (admin button + celery beat); feature switches (sign-ups, uploads, AI moments);
Content-Security-Policy + Permissions-Policy on the web app; admin overview (health, 30-day analytics, switches,
problems), users (search, role, suspend), all jobs (filter, cancel); user usage page. Open: no MFA, CSP still allows
inline scripts, no external penetration test, Google + real payment providers still untested with real accounts.

**Completed in Phase 9:** plans (Free/Starter/Pro/Business, monthly + yearly, INR via Razorpay and USD via Stripe —
**placeholder prices in `backend/app/billing/catalog.py`**), checkout on the provider's page, webhooks with signature
verification + per-event idempotency in one transaction, Razorpay payments re-fetched and amount-checked, credits per
paid invoice (yearly = 12 months up front), invoices with sequential numbers + printable page, failed payments (past
due), cancellation at period end, upgrades (prorated, now) / downgrades (at renewal), refunds with unused-credit
clawback, plan limits on jobs, admin billing summary + payments + refunds, Billing and Admin billing pages.
Open decisions: real prices/credits/limits, GST/tax handling on invoices, invoice seller details, free-plan monthly
top-up (needs a scheduler). Not tested against real provider accounts.

**Completed in Phase 8:** browser editor for any clip version: live preview through the cut list (framing crop,
punch-ins, caption cards, titles), timeline with drag-to-trim, split, delete, numeric trims; captions (style, size,
position, words per card, per-word text and emphasis); format change keeping the tracked framing; titles; punch-ins;
audio (cleanup, denoise, loudness, own music with ducking + in-editor upload); b-roll add/replace/remove from own
uploads; undo/redo (shortcuts), version loading, save with conflict detection, export; SRT caption sidecar with every
export. Limits: no proxy video, no manual framing keyframes, no waveform.

**Completed in Phase 7:** Next.js 16 + TypeScript + Tailwind 4 web app with an original dark "ember" design system:
landing, signup / login / verify / forgot / reset (Google button when configured), dashboard (stats, live jobs,
recent projects, exports), resumable upload (multipart straight to storage, resumes after a closed tab), processing
screen with real progress (SSE + polling), clip candidates with the 10-score breakdown and verified hooks, make-clip
with live edit progress, clip page (player, QC, versions, re-export), export center, projects history, brand defaults,
account (profile, password, delete). Backend additions: resumable uploads, CORS, dashboard, exports list, brand kit,
analyze → moments auto-chain. Not yet: the timeline editor (Phase 8), billing pages (Phase 9), admin UI (Phase 10).

**Completed in Phase 6:** automatic editing from a candidate into an EDL: silence/filler cuts, word-level captions
(5 templates, emphasis, safe zones, Devanagari font, Hinglish transliteration), face-tracked reframing for 9:16 / 1:1 /
16:9 / 4:5 (YuNet + active-speaker estimate + zero-lag smoothing, blur fallback), restrained punch-ins, title cards,
voice enhancement, loudness, user music with ducking, user b-roll cut-ins + b-roll suggestions; per-preset editing
rules for all 10 presets; clip versions (AI v1, user edits), exports with QC. Limits: no split-screen layout, no stock
provider, no caption translation; face model `backend/models/face_detection_yunet_2023mar.onnx` (MIT, OpenCV Zoo).

**Completed in Phase 5:** moment detection (`moments` job): transcript structure (sentences, thought units,
topics), 10 presets, 10-dimension scores with rationale + evidence, boundary refinement, housekeeping removal,
topic-diverse selection, verbatim hooks, anti-fabrication verifier, Claude adapter (official SDK, Opus 5.5,
structured output, refusal fallback) with automatic heuristic fallback; candidates API; render from candidates.
Limits: no speaker diarization, no audio emotion signal, no embeddings (lexical topics); the Claude path needs
`ANTHROPIC_API_KEY` and has not been run against the real API yet.

**Completed in Phase 4:** Celery workers (gpu/cpu queues) running analyze and render jobs; real progress over SSE;
cancel (kills ffmpeg), retry, automatic retry for transient errors; credits held/captured/released with row locks;
signup credits and admin adjustments; engine adapter fixing E1–E7 (per-job dirs, no cross-user cache, SystemExit
caught, seeked clip renders, silences once per job); chunked transcription with flat memory (2 h in 204 s on GPU).
Engine changes are two optional hooks (`RUN_HOOK`, `seek=`) that default to the old CLI behaviour.
Not yet: AI moment selection (Phase 5) — render jobs take clip times from the user.

**Completed in Phase 3:** email/password auth (argon2id), email verification, password reset, cookie sessions with
CSRF, Google sign-in (OIDC + PKCE), Redis rate limits + lockout, RBAC (user/support/admin) with admin user and audit
routes, account deletion (hard or anonymised), projects, presigned S3 uploads validated by content (magic bytes +
ffprobe), audit log, security headers. Open items: `SECURITY.md`. Google and SMTP not yet tried with real accounts.

**Completed in Phase 2:** backend venv (`backend/.venv`, pinned lock file); docker-compose with Postgres 16, Redis 7,
SeaweedFS S3 (localhost-only, passwords from git-ignored `infra/.env`); 25-table schema + Alembic migration with
DB-level guards (idempotent webhooks, no overspending credits, append-only ledger/audit); EDL schema + exported JSON
schema; `/api/v1/health`.

**Phase 2 notes:** MinIO's Docker Hub image is no longer published, so object storage is SeaweedFS. Accounts with
payments or credit history can't be hard-deleted; Phase 3 account deletion = anonymise + delete media. Docker Desktop's
internal WSL distro was broken (`WSL_E_USER_NOT_FOUND`) and was rebuilt with `wsl --unregister docker-desktop`.

**Known limitations found in Phase 1:**
- Legacy `clipforge.py` Remotion render fails (`No frame found at position …`), reproduced twice; undiagnosed.
- Engine single-tenant findings E1–E7: fixed for the platform in Phase 4 by `backend/app/pipeline/engine_adapter.py`
  (the CLI keeps its original behaviour).
- No SaaS code exists yet: no API, DB, auth, billing, web UI, AI moment detection.

The original status document follows unchanged (backup: `docs/backups/PROJECT_STATUS.pre-saas.md`).

---

_Last updated: 2026-11-27_

> **Newer test results: see `INTEGRATION_REPORT.md`.** Since this file was written, the integration audit fixed known
> bugs #3 (loudness) and #6 (shared `work\` folder; the engine now uses `work\engine\`), fixed an A/V drift bug, and
> enabled GPU transcription on the RTX 3050. Where the two files disagree, the report is current.

This folder holds **two separate pipelines** that share FFmpeg, faster-whisper and the `input/`, `output/`, `work/` folders:

| Pipeline | Entry point | What it does | Docs |
|---|---|---|---|
| **ClipForge** (existed before) | `clipforge.py` | Long 16:9 video → one captioned 9:16 short, rendered with Remotion | `README.md` |
| **Editing Engine** (added 2026-11-27) | `python -m engine` | YouTube / podcast / gaming / reels edits + auto Shorts + QC + watch folder, pure FFmpeg | `ENGINE_README.md`, `CLAUDE.md` |

Neither one imports the other. Nothing in ClipForge was changed.

---

## 1. Installed tools

| Tool | Version | Where | Used by |
|---|---|---|---|
| FFmpeg / ffprobe | 9.1 full build (gyan.dev) | winget, on PATH | both |
| Python | 3.12.10 | system (`python`) | engine |
| Python venv | 3.12 | `.venv\` | ClipForge |
| faster-whisper | 1.2.1 | system Python **and** `.venv` | both |
| PyAV (`av`) | 19.0.2 system / **15.1.0 pinned** in `.venv` | | see Known bugs #1 |
| ctranslate2 | 4.9.1 | system Python | faster-whisper |
| numpy | 2.5.5 | system Python | engine (audio to whisper) |
| yt-dlp | ≥ 2026.11.23 | `.venv` | ClipForge `--download` |
| Node.js | 24.15.0 | system | Remotion |
| Remotion | 4.0.547 | `remotion\node_modules` | ClipForge |
| Whisper models | `small` (Systran), `large-v3-turbo` | `%USERPROFILE%\.cache\huggingface\hub`, plus `C:\Users\Abhay\clip-tools\models\large-v3-turbo` (ClipForge config) | engine / ClipForge |

**Claude Code skills (project-local, `.claude\skills\`):**
- Engine: `edit-video`, `make-reels`, `quality-check`, `platform-styles`
- ClipForge: `ffmpeg-skill` (kajisho5 4.17.0) and 14 official `remotion-*` skills

**Master prompt:** `CLAUDE.md`. It covers the engine workflow only; ClipForge runs from its README.

---

## 2. Working features (tested 2026-11-27)

Engine, all tested on this PC with generated test videos and a Windows text-to-speech clip:

| Feature | Command | Result |
|---|---|---|
| YouTube edit (silence cuts, 1920x1080, -14 LUFS) | `edit --type youtube` | QC PASS |
| Podcast edit (gentle cuts, -16 LUFS) | `edit --type podcast` | QC PASS |
| Gaming edit (keeps 60fps if source is 60, else 30) | `edit --type gaming` | QC PASS |
| Reels edit (9:16, blurred background, ≤60/90s) | `edit --type reels --platform shorts` | QC PASS |
| Real speech transcription (whisper `small`, CPU) | automatic | Transcribed word for word |
| Word-by-word pop captions (yellow active word) | reels default / `--captions` | Rendered correctly, verified on a frame |
| Filler-word removal ("um", "uh"…) from audio **and** captions | automatic | 0 fillers left in captions |
| Auto Shorts from a long video | `clips --count N --auto` | 2/2 clips QC PASS |
| Claude-picked Shorts | `clips --clips-file work\engine\<name>\clips.json` | Same render path as auto, works |
| Final QC (resolution, fps, length, loudness, true peak, black frames, freeze, dead air, captions) | runs after every render, or `qc` | Works; FAIL exits with code 2 |
| Loudness auto-fix (one re-render with post-gain + limiter) | automatic on loudness FAIL | Fixed a clip from -17.2 to -14.0 LUFS |
| GPU → CPU fallback for transcription | automatic | Falls back and logs why |
| Watch folder (fully automatic) | `watch [--reels N]` | Dropped file edited, QC PASS, moved to `input\_done` |
| Thumbnail + QC report beside every output | automatic | `.jpg` + `.qc.json` written |

ClipForge: working as described in `README.md`. Not re-tested in this session.

---

## 3. Failed or untested features

| Item | Status |
|---|---|
| Engine on a **real camera / phone recording** | Untested. Only generated test patterns + TTS speech so far |
| **Hindi / Hinglish** transcription quality | Untested. Use `--language hi`; `--model medium` or `large-v3` for accuracy |
| Long videos (30 min+) end to end | Untested. Expect a slow CPU transcription |
| GPU transcription | **Fails**: CUDA libraries missing (see section 8); CPU fallback works |
| `scripts\install.ps1` | Never run. Everything was installed by hand. It installs into **system Python**, not `.venv` |
| Engine running inside ClipForge's `.venv` | Untested. The engine was only run with system Python |
| `edit --reframe crop` | Code path exists, not rendered in a test |
| Vertical source → YouTube (16:9) output | Untested (`fit` / `blur` should handle it) |
| ClipForge pipeline | Not re-tested this session |

---

## 4. Known bugs and limitations

1. **PyAV version clash.** faster-whisper 1.2.1 calls `av.open(metadata_errors=...)`, which PyAV 16+ removed.
   - Engine: worked around by passing audio samples to whisper, so any `av` version works.
   - ClipForge: worked around by pinning `av==15.1.0` in `.venv`. Don't upgrade it.
2. **FFmpeg AAC encoder can hang** on some audio at 192k with the default coder. The engine uses `-aac_coder fast` plus a render timeout watchdog. Don't remove either.
3. **Loudness auto-fix can land ~1.5 LU under target** when peaks hit the limiter, e.g. -15.5 vs -14 LUFS. That still passes QC (±1.5 LU), but it's close to the edge on very dynamic audio.
4. **Highlight auto-pick is basic** (audio energy + speech density + a short hook-word list). For good Shorts let Claude pick the moments (`make-reels` skill).
5. **Caption font**: reels use Arial Black and subtitles use Arial. Both are present on Windows, but no custom fonts are bundled.
6. **Shared folders**: both pipelines write to `output\` and `work\`. The engine uses `output\<type>\` and `work\<video name>\`. A video with the same name processed by both pipelines shares one `work\engine\<name>\` folder; their file names differ, so nothing is overwritten, but it's mixed.
7. **No pre-approved commands for Claude**: the engine's `.claude\settings.json` permission allow-list was not written, so Claude asks before running each engine command.
8. **Deep paths**: ctranslate2 can fail to load its DLL from very long folder paths. `C:\Users\Abhay\clipforge` is fine.

---

## 5. Installation instructions

From a fresh Windows machine, in PowerShell, in `C:\Users\Abhay\clipforge`:

```powershell
winget install -e --id Python.Python.3.12
winget install -e --id Gyan.FFmpeg
winget install -e --id OpenJS.NodeJS
```
Reopen the terminal so FFmpeg is on PATH, then:

```powershell
# Editing engine (system Python)
python -m pip install "faster-whisper>=1.0" numpy

# ClipForge (venv + Remotion)
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
cd remotion; npm ci; cd ..
```

Check:
```powershell
ffmpeg -version
python -c "import faster_whisper; print('ok')"
python -m engine --help
```

The first engine transcription downloads the whisper `small` model (~500 MB) into `%USERPROFILE%\.cache\huggingface\hub`.

---

## 6. How to run the editing engine

Run from `C:\Users\Abhay\clipforge`:

```powershell
python -m engine edit <video> --type youtube|podcast|gaming|reels [--platform shorts|tiktok|instagram]
python -m engine clips <video> --count 5 [--auto | --clips-file work\engine\<name>\clips.json] [--platform shorts]
python -m engine transcribe <video>
python -m engine qc <file> --type <type>
python -m engine watch --reels 3
```

Options: `--captions` / `--no-captions`, `--reframe fit|crop|blur`, `--no-cuts`, `--language hi|en`, `--model tiny|base|small|medium|large-v3`.

All styles (pacing, captions, loudness, size, QC limits) live in `config\presets.json`.

**With Claude Code:** open this folder and ask, e.g. "input\podcast\ep12.mp4 edit karo aur 5 shorts banao". Claude follows `CLAUDE.md` and the four engine skills.

---

## 7. How to process a real video

1. Copy the video into the matching folder, e.g. `input\youtube\myvideo.mp4`. Use short file names with no special characters.
2. Edit it:
   ```powershell
   python -m engine edit input\youtube\myvideo.mp4 --type youtube --language hi
   ```
3. Read the QC table at the end:
   - **PASS**: done.
   - **FAIL**: see `.claude\skills\quality-check\SKILL.md` for each fix.
4. Collect the results from `output\youtube\`:
   - `myvideo_youtube.mp4`: the edited video
   - `.jpg`: thumbnail
   - `.qc.json`: QC report
   - `work\engine\myvideo\`: transcript, cut plan, captions
5. Check the `Cut plan: … % removed` log line. If more than ~45% was removed on YouTube (or ~30% on a podcast), the cuts are too aggressive: raise `min_silence` in `config\presets.json` and run it again.
6. **Shorts from the same video:**
   ```powershell
   python -m engine transcribe input\youtube\myvideo.mp4
   ```
   Pick moments from `work\engine\myvideo\transcript.txt` (or ask Claude) and write them to `work\engine\myvideo\clips.json` as `[{"start": 312.4, "end": 356.0, "title": "hook_name"}]`. Then render:
   ```powershell
   python -m engine clips input\youtube\myvideo.mp4 --clips-file work\engine\myvideo\clips.json
   ```
7. Watch every output yourself once before delivering to a client. QC catches technical problems, not bad edits.

---

## 8. GPU acceleration requirements

Right now **all transcription runs on the CPU** because `cublas64_12.dll` (CUDA 12 cuBLAS) is not installed. FFmpeg rendering also uses the CPU (libx264).

**To enable GPU transcription (faster-whisper / ctranslate2 4.x):**
- An NVIDIA GPU with a recent driver (check with `nvidia-smi`).
- CUDA 12 **cuBLAS** and **cuDNN 9** libraries, installed one of two ways:
  ```powershell
  python -m pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
  ```
  - Then add each package's `bin` folder (under `site-packages\nvidia\cublas\bin` and `...\cudnn\bin`) to `PATH`. For ClipForge, do the same inside `.venv`; see how `C:\Users\Abhay\clip-tools\whisper_env.py` sets the DLL path.
  - Or install the NVIDIA CUDA Toolkit 12.x + cuDNN 9 system-wide.
- Check: `python -c "import ctranslate2; print(ctranslate2.get_cuda_device_count())"` should print 1 or more.
- No engine code change is needed: it tries `cuda` / `float16` first and falls back to CPU by itself.

**Optional GPU video encoding (not implemented):** NVIDIA NVENC (`-c:v h264_nvenc`) would speed up rendering. That needs a code change in `engine\render.py` and different QC tolerances. Not done yet.
