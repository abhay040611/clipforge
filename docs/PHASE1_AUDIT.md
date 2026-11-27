# Phase 1 — Existing Project Audit + Dependency Conflict Report

_Date: 2026-11-27 · Branch: `saas/phase-1-audit` · Baseline tag: `baseline-pre-saas` (commit `4c0f7df`)_

Machine: Windows 11, RTX 3050 6 GB Laptop GPU, Python 3.12.10, FFmpeg 9.1, Node 24.15.0, Docker 29.9.3 (daemon **not running**).

Nothing existing was modified in Phase 1. New files only: `docs/`, `tests/`, `ARCHITECTURE.md`, `ROADMAP.md`,
`TEST_REPORT.md`, `SECURITY.md`, `API_DOCUMENTATION.md`, `DEPLOYMENT.md`, and a status section at the top of
`PROJECT_STATUS.md` (old file backed up to `docs/backups/PROJECT_STATUS.pre-saas.md`).

---

## 1. What exists

Two independent local pipelines that share FFmpeg, faster-whisper and the `input/ output/ work/` folders.

| Component | Entry | Size | What it really does |
|---|---|---|---|
| **Editing engine** | `python -m engine` | 10 modules, ~1,000 lines | Transcribe (faster-whisper, GPU→CPU fallback, Hindi language pre-detect) → silence + filler cuts (ffmpeg `silencedetect`) → frame-snapped one-pass ffmpeg render (fit/crop/blur reframe, ASS captions, measured-gain loudness + limiter) → QC (streams, res, fps, LUFS, true peak, black, freeze, dead air) → thumbnail, `.fcpxml` + `.srt` |
| Engine `clips` | `python -m engine clips` | | Renders N vertical Shorts from a long video, from `clips.json` (human/Claude-picked) or auto-pick |
| Engine `watch` | `python -m engine watch` | | Polls `input/<type>/`, edits, optional auto-Shorts, moves source to `_done`/`_failed` |
| **ClipForge (legacy)** | `clipforge.py` (.venv) | 677 lines | One 16:9 video → one captioned 9:16 short. Scene detection (scdet + `scenedetect_gradual.py`), Silero-VAD pause cuts with 4-frame equal-power crossfades, two-pass loudness, **Remotion** render (`Vertical.tsx`, `AnimatedCaptions.tsx`), ffmpeg-skill export + 13-point platform check |
| Remotion project | `remotion/` | 4 TSX files | Remotion 4.0.547, React 19.3.1, TS 7.0.2 |
| Claude skills | `.claude/skills/` | 19 skills | engine: `edit-video`, `make-reels`, `quality-check`, `platform-styles`; ClipForge: `ffmpeg-skill` (with ~40 stdlib Python scripts), 14 `remotion-*` docs |
| Presets | `config/presets.json` | | youtube / podcast / gaming / reels + platform overrides + filler list |
| Launchers | `*.bat`, `*.cmd`, `scripts/*.ps1` | | Beginner drag-drop, watch mode, install, Resolve import script |
| Audit harness | `samples/audit/` | | A/V-sync (flash+beep), subtitle drift, loudness experiments, export checks |

Prior audit evidence (`INTEGRATION_REPORT.md`): 18/18 regression tests passed, A/V sync worst 3.4 ms over 50 cuts,
subtitle median 10–20 ms, 30-minute source processed, Hindi (Devanagari) captions verified, GPU transcription working.

## 2. Re-verified in Phase 1 (actually executed, see `TEST_REPORT.md`)

- 16 new unit tests over the engine's pure functions (`tests/test_engine_units.py`) — pass.
- Engine end-to-end on a copy of a 66 s talk video: `edit --type reels --platform shorts` and `clips --count 2 --auto`.
- Legacy ClipForge end-to-end on a copy of the 60 s sample.

Results and timings are in `TEST_REPORT.md`.

## 3. What does NOT exist (relative to the ClipForge AI brief)

| Brief area | Current state |
|---|---|
| Intelligent moment detection | **Absent.** `engine/highlights.py` = per-second loudness + words/sec + a 23-word hook list over fixed 45 s windows. Exactly the "loudness or keywords" approach the brief rules out. |
| Context-aware boundaries | Partial: start/end snap to the nearest whisper segment edge within ±4–6 s. No thought/topic completeness. |
| Clip scoring / hooks | Absent (single opaque `score` number). |
| Speaker detection / diarization | Absent. |
| Face detection / active-speaker reframing | Absent. Reframe = centre crop, blur-fill or letterbox. |
| Topic segmentation, emotion | Absent. |
| B-roll, music, ducking, SFX | Absent (ffmpeg-skill has a `broll.py` overlay helper, not wired in). |
| Caption templates / Hinglish romanisation | One ASS "pop" style + one subtitle style; Remotion has one animated template. No Hinglish (Latin-script) output mode. |
| Web app, API, DB, auth, billing, credits, admin | Absent. Local CLI only. |
| Object storage, queue, workers | Absent. Synchronous single process. |
| Progress / cancellation | Absent: blocking `subprocess.run`, progress only in log lines. |

## 4. Engine findings that matter for the SaaS integration

These are not bugs for the single-user CLI. They **are** blockers if the engine is called from a multi-user worker.

| # | Finding | Evidence | Impact in SaaS | Phase 4 fix |
|---|---|---|---|---|
| E1 | **Work dir keyed only by file stem**; transcript is cached by that path | `util.job_dir()` → `work/engine/<safe_name(stem)>`; `transcribe()` returns `transcript.json` if it exists | Two users uploading `podcast.mp4` share a folder and **user B gets user A's transcript** (cross-tenant data leak + wrong captions). Also a changed file with the same name reuses a stale transcript | Adapter passes a per-job directory; cache keyed by content SHA-256 |
| E2 | Outputs written to fixed `output/<type>/<stem>_<tag>.mp4` | `cmd_edit`, `cmd_clips` | Cross-user overwrite | Adapter supplies output paths; results uploaded to object storage |
| E3 | Library code calls `sys.exit()` | `util.need`, `presets.load`, `_prepare` | Kills a worker process instead of failing one job | Catch `SystemExit` in adapter now; refactor to exceptions later (keeping CLI behaviour) |
| E4 | Whole audio loaded into RAM | `transcribe()` holds int16 + float32 copies of 16 kHz audio (~1 GB for 3 h); `highlights.energy_per_second` captures all 8 kHz PCM and loops in pure Python | Multi-hour inputs risk OOM; brief requires chunking | Chunked transcription (10 min chunks, overlap stitch); streamed features |
| E5 | Clip renders decode the source from t=0 | `render.render()` uses `select=between(t,…)` on the full input, no input seeking | Each 45 s clip from a 3 h source decodes up to 3 h of video | Input-seek (`-ss` before `-i`) + rebase keep ranges per clip |
| E6 | No progress or cancellation hooks | `util.run()` = blocking `subprocess.run` | No real progress bar; cannot cancel | `ffmpeg -progress pipe:1` parser + `Popen` with kill |
| E7 | `safe_name` collapses different names together | `"my video"` and `"my_video"` → `my_video` | Same as E1 | Internal storage names = job UUIDs, never user filenames |

Good news for path traversal: `safe_name()` strips `/`, `\` and `..` (now covered by a unit test).

## 5. Recommendation: what to reuse

| Keep and wrap | Why |
|---|---|
| Engine render core (`render.py`, `cut.py`, `captions.py`, `qc.py`, `presets.json`) | Measured frame-exact A/V sync, loudness accuracy, ffmpeg expression-size fix, QC gate |
| Engine transcription (`transcribe.py`) | GPU/CPU fallback, PyAV workaround, Hindi language pre-detect — but chunk it |
| ClipForge Silero-VAD cut + crossfades | Better than level-based silence detection under music |
| ClipForge scene detection (scdet + gradual) | Feeds the moment detector |
| Remotion captions | Optional premium animated caption templates later |

| Replace | Why |
|---|---|
| `highlights.py` auto-pick | Not intelligent (see §3). Kept as the offline fallback for the CLI only |

The CLI, watch folder, launchers and skills stay exactly as they are.

---

## 6. Dependency conflict report

### Current environments

| Env | Used by | Key pins |
|---|---|---|
| System Python 3.12.10 | engine | faster-whisper 1.2.1, ctranslate2 4.9.1, **av 19.0.2**, numpy 2.5.5, onnxruntime 1.32.0, nvidia-cublas-cu12 12.9.2.10, nvidia-cudnn-cu12 9.28.1.4, pillow 13.0.0 |
| `.venv` (3.12) | ClipForge | faster-whisper 1.2.1, **av 15.1.0 (pinned)**, yt-dlp 2026.11.23, no CUDA libs |
| `remotion/node_modules` | ClipForge | remotion 4.0.547, react 19.3.1, typescript 7.0.2 |
| Not installed | — | PostgreSQL, Redis, PyTorch, OpenCV, FastAPI, SQLAlchemy, Celery, Next.js |

### Conflicts and risks

| # | Risk | Severity | Decision |
|---|---|---|---|
| D1 | **PyAV ≥16 breaks faster-whisper 1.2.1** (`av.open(metadata_errors=…)` removed). System has 19.0.2, `.venv` pins 15.1.0 | High | The engine already bypasses PyAV for whisper (passes numpy samples). SaaS env: pin `av==15.1.0` if PyAV is used for decoding, or don't use PyAV at all (ffmpeg subprocess streaming is enough). Never upgrade `.venv`'s av |
| D2 | **PyTorch would fight ctranslate2 over CUDA libs.** Torch CUDA wheels pin their own `nvidia-cudnn-cu12` / `nvidia-cublas-cu12` versions; installing into system Python can replace the 9.28 / 12.9 builds that GPU transcription uses | High | Do not install torch into system Python or `.venv`. Prefer ONNX Runtime (already installed) for face detection, VAD and speaker embeddings. If torch becomes necessary (e.g. pyannote diarization), give it its own container/venv and re-run the GPU transcription test after install |
| D3 | 6 GB VRAM | Medium | One GPU worker, concurrency 1. large-v3-turbo fp16 fits with room for an ONNX face model. No local LLM: LLM goes through an API abstraction |
| D4 | **Celery has no supported Windows prefork pool** | Medium | Production workers run in Linux containers. Local Windows dev runs workers with `--pool=solo` (GPU worker wants concurrency 1 anyway) |
| D5 | OpenCV + numpy 2.5.5 | Low | Use `opencv-python-headless` ≥4.10 (numpy 2 support) only in the new backend env; verify `import cv2` after install |
| D6 | Next.js vs Remotion React/TS versions | Low | Separate `web/` package with its own `node_modules`; never hoist into `remotion/` |
| D7 | Postgres / Redis missing, Docker daemon stopped | Blocker for Phase 3 | Run Postgres 16, Redis 7, MinIO via `docker compose` (needs Docker Desktop started). Tests use a disposable DB |
| D8 | System Python carries `httpx2`/`httpcore2` (distinct package names) | Low | No clash with `httpx` (needed by FastAPI's TestClient); keep backend deps in their own venv anyway |
| D9 | yt-dlp / URL ingest | Legal | Only for sources the user has rights to; ToS-respecting; off by default in SaaS, admin-gated |

**Rule adopted:** the SaaS backend gets its own virtual environment (`backend/.venv`) and its own lock file. The
system Python (engine) and `.venv` (ClipForge) are never modified by SaaS work. Every phase re-runs the engine
regression tests to prove it.
