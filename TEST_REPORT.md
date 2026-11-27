# Test Report

Earlier engine audit (18/18 regression tests, A/V + subtitle sync measurements): see `INTEGRATION_REPORT.md`.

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
