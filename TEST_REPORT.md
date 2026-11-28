# Test Report

Earlier engine audit (18/18 regression tests, A/V + subtitle sync measurements): see `INTEGRATION_REPORT.md`.

---

## Phase 12 — 2026-11-28 (branch `saas/phase-12-deploy`)

**Exit test: staging deploy from a clean state following `DEPLOYMENT.md`.** On this machine (Docker Desktop + WSL2,
RTX 3050), not a separate server: images built from the repository, then DEPLOYMENT.md "Staging on one machine"
steps 2–5 run as written, starting with no staging containers, volumes or secrets. The deploy was repeated from zero
after every fix; the final run:

| # | Check | Result |
|---|---|---|
| 1 | `make_env.py` (random secrets) → `compose up -d --wait` | `migrate` ran and exited 0, all 13 long-running services up, health-checked ones healthy, in **38 s** (images already built) |
| 2 | **Staging smoke test** (`infra/staging/smoke.py`, through the TLS proxy, certificate verified) | **PASS 32/32** in 75 s (`docs/staging-smoke-phase12.json`) |
| | TLS refused without the staging CA; HTTPS landing page; HSTS; CSP with the public storage origin; no Server header; HTTP → HTTPS 308; health; API docs 404; `/metrics` not exposed | pass |
| | Signup → verification email over **real SMTP + verified STARTTLS** to the sink → link on the public HTTPS address → verify → login; session cookie Secure + HttpOnly; first admin via `app.cli make-admin` | pass |
| | Presigned upload URL on the public storage address → 21 MB upload over HTTPS → API validates it (ffprobe over the internal URL) → analysis **on the GPU worker (cuda)** → moments chained → automatic edit + render, QC PASS → 1080×1920 H.264 export downloaded over HTTPS → SRT → editor proxy (960×540) made in the background | pass |
| | Admin health (database, Redis, storage, disk, ffmpeg, both workers); render worker uses **NVENC inside its container**; Prometheus scrapes job metrics, target up, 9 alert rules loaded, none firing; Grafana dashboard provisioned; database backup (SHA-256) → **restore into a fresh database matches** (schema revision, credit balances = ledger) | pass |
| 3 | Captions in the container render with the Linux fonts (frame checked by eye) | bold Liberation Sans, emphasis colour, outline |
| 4 | `pg_restore` 16 on a dump from the image's `pg_dump` 17 | refused ("unsupported version 1.16"), so the runbook restores with `app.cli restore` (checked) |
| 5 | Images | backend 2.1 GB, backend-gpu 5.7 GB, web 0.4 GB; non-root (uid 10001 / node); ffmpeg 7.1 with NVENC + libass |
| 6 | New tests: SMTP (2), observability (4) | **PASS 6/6** |
| 7 | Backend suite | **PASS 200/200** (7.8 min) |
| 8 | Browser suite | **PASS 8/8** |
| 9 | Web build/tsc/lint; EDL unit; engine; `pip-audit`; `npm audit` | clean; 9/9; 16/16; no known vulnerabilities; 0 vulnerabilities |

**Found and fixed by the staging deploy (none of these showed up in the unit or browser tests):**
1. SMTP STARTTLS did not verify the server certificate (security; now verified, with tests).
2. An inline comment after an empty value in the env template became the value (`SENTRY_DSN=  # …`) and crashed the
   API at start; comments moved to their own lines, and a malformed DSN now turns error reporting off instead.
3. Prometheus/Grafana ports were never published (a port on an internal-only Docker network isn't); moved to the edge
   network, still bound to 127.0.0.1. Grafana's background plugin downloads turned off.
4. Postgres client 17 vs server 16: restore replayed an unknown setting; `app.cli restore` drops only that setting
   and stops on any other error.
5. The editor-proxy task failed in a fresh worker process (database not initialised there); fixed.
6. NVENC needs the NVIDIA runtime's `video` capability (not exposed by default); set on both workers.
7. Presigned URLs must be signed for the public storage address, not the internal one (`S3_PUBLIC_ENDPOINT`).

**Not done:** deploy on a real server with a real domain and Let's Encrypt; Kubernetes manifests; Alertmanager
(rules are evaluated, nothing delivers alerts yet); off-machine media backup; load test; external penetration test.

---

## Phase 11 — 2026-11-28 (branch `saas/phase-11-performance`)

Machine: one laptop, RTX 3050 6 GB Laptop GPU, 16 CPU threads, local storage. **Before** = the Phase 10 commit run in
a separate worktree with the same harness; **after** = this branch. Benchmark set: 5 real videos (66 s talking, 40 s
60 fps gameplay, 66 s vertical, 261 s, 30 min 1080p); top moments per video → 10 clips at 9:16 with captions and QC.
The gameplay video has no speech, so it yields no moments (correct behaviour, 0 clips).

**Where the time went (found by timing each stage, not guessed):**
1. The source input had a start but no length: after a clip's last segment ffmpeg kept decoding the rest of the file.
   On the 30-min upload each audio-only loudness pass took ~5 s and the encode ~5× longer than needed.
2. The blurred-background layout blurred a full 1080×1920 frame (25 px box blur): ~70% of the video filter time.
   Now blurred at quarter size (looks the same: SSIM 0.998 against the old frames).
3. Loudness used all 5 passes on every clip (gain step ignored the compressor's slope; a 0.3 LU tolerance was missed
   by float rounding). Now a secant step: **2 passes on every clip**, same −14 LUFS target, QC unchanged.
4. Encoding: NVENC p4/hq/cq31 matches x264 medium/crf20 in size and quality (VMAF) and frees the CPU.
5. Face sampling started one ffmpeg per segment; each seek decodes from the previous keyframe (8 s apart): one pass per
   group of nearby segments now (3.2 s → 0.8 s decode on a 10-segment clip).

| # | Measurement | Before | After |
|---|---|---|---|
| 1 | **Render wall time, 10 clips, one at a time** (`throughput.py`) | 196.9 s | **44.2 s (4.5× faster)** |
| | Mean time per clip (EDL + face tracking + render + QC) | 21.5 s | **4.4 s** |
| | Slowest clip (from the 30-min source), whole clip | 57.4 s | 5.8 s |
| | Face tracking per clip (mean) | 1.49 s | 0.80 s |
| | Two renders at once (one GPU) | — | 34.7 s for all 10 (4.7 s of output per second) |
| | Failure rate (exception or QC FAIL) | 0/10 | **0/10** in every configuration: 11 runs, 110 renders |
| 2 | Output equivalence, every clip, before vs after | — | durations identical to the frame; SSIM ≥ 0.994; loudness −14.0…−14.3 LUFS; sizes within ±5% |
| 3 | Encoder quality (`encoder_quality.py`, 4 samples, VMAF vs lossless reference) | x264 medium crf20: 2,152 kbps, VMAF 97.77 (worst 97.34), 3.6 s | NVENC p4 hq cq31: 2,118 kbps, **VMAF 97.84** (worst 97.50), **2.2 s** |
| | (first NVENC settings tried: p5 + lookahead: slower than x264 and no better; rejected by the measurement) | | |
| 4 | Render concurrency (NVENC / x264, 10 clips) | — | 1: 66.8 / 69.7 s · 2: 46.4 / 59.0 s · 3: 42.1 / 59.6 s → x264 saturates the CPU at 2; **recommend 2 render workers per GPU** |
| 5 | Transcription, 30-min video (`transcribe_ab.py`, medians of 3 alternating runs, identical words) | 55.6 s | **50.7 s** with the next chunk decoded ahead; 2 chunks in parallel 49.6 s (≈2% more, more GPU memory → off by default) |
| 6 | Face framing on the moving-face clip (`framing_bench.py`) | tracked 100%, centre crop 34.4% | tracked **100%**, centre crop 34.4% (unchanged) |
| 7 | Editor proxy | editor streamed the original (30-min source: 2.6 GB) | 540p proxy, keyframe every 0.5 s, 1.2 Mbps (30 min → 278 MB, made in 72 s on the GPU) |
| | Proxy inside the analysis (first design) | | rejected by measurement: transcription 49.6 → 70.5 s, analysis 82 s. Now a background task after analysis |
| 8 | Source cache (render workers, opt-in) | each clip job downloaded the whole source (2.6 GB for the 30-min video) | analysis + proxy + 2 edits → **1 download** (test) |
| 9 | Performance tests (`test_performance.py`, 9) | | **PASS 9/9** |
| | quarter-size blur ≈ engine blur (SSIM > 0.97); NVENC render passes QC like x264 (duration ±1 frame, SSIM > 0.95); a refused GPU encode falls back to x264 and passes QC; loudness ≤ 3 passes within 0.3 LU; sequential / prefetched / parallel transcription give identical words; proxy size, never upscaled, keyframes ≤ 0.5 s; cache hit/miss, LRU cap, TTL, no half-written files; jobs reuse the cached source, editor gets the proxy (owner only), project delete removes it | | pass |
| | **Bug found and fixed:** deleting a project (and so an account) with an export failed with a 500: a cascade and a SET NULL reached the same export row. Regression test fails on the old code, passes now | | pass |
| 10 | Backend suite | | **PASS 194/194** (7.4 min) |
| 11 | Browser suite (editor now asserts it streams the proxy) | | **PASS 8/8** |
| 12 | Web build, tsc, lint; EDL unit tests; engine tests | | clean; 9/9; 16/16 |

**Not measured:** real cloud storage latency (the source cache's benefit grows with it), real servers, more than one
GPU, the proxy's effect on browser seeking (smaller file and denser keyframes; not timed in a browser), the SaaS
`render` job kind (it still uses the engine's renderer, which has the same unbounded decode; the engine is left
unchanged on purpose).

---

## Phase 10 — 2026-11-28 (branch `saas/phase-10-security`)

| # | Test | Result |
|---|---|---|
| 1 | Automated security review of the whole branch (`/security-review`) | 1 High finding: Google sign-in linked to an existing **unverified** account kept a password someone else could have set (account pre-hijacking). **Fixed**, 2 regression tests |
| 2 | Dependency audit: `pip-audit -r backend/requirements.lock.txt`, `npm audit` (web) | **No known vulnerabilities** in either |
| 3 | Security suite (`test_security.py`, 12) | **PASS 12/12** |
| | Every `/api/v1` route (anonymous, sweep from the app's own route table) → 401 except the public allow-list; allow-list kept in sync | pass (60+ routes) |
| | Every `/api/v1/admin/*` route as a normal user → 403; `support` reads but can't write | pass |
| | 6 MB body → 413, with Content-Length and streamed/chunked without one; normal request still works | pass (a first version answered 400 for the chunked case; middleware reworked) |
| | EDL limits: 2,000 segments / 50 titles accepted, 2,001 / 51 refused | pass |
| | Devices: list shows 2 sessions, other user's session id → 404, revoking signs that device out, revoking the current one signs me out; audited | pass |
| | Account deletion with storage down: account still deleted, cleanup failure audited | pass |
| | Flags: sign-ups off → 403, uploads off → 503, back on → works; unknown flag 404; 4 audit entries | pass |
| | Reaper: a job queued 2 h and a job running 2 h with no progress → failed `stuck`, credits returned (held 3 → 1, balance unchanged); fresh job untouched; second run reaps nothing | pass |
| | Admin health / analytics / errors / jobs / usage shapes; download names stripped of `"`, `/`, CR/LF; Devanagari kept | pass |
| 4 | Backend suite | **PASS 185/185**. The PC restarted mid-run: 112 tests passed before the restart, and the remaining 73 files' tests passed on a rerun |
| 5 | Browser suite `cd web; npx playwright test` | **PASS 8/8**. New: CSP/framing headers on pages; usage page; second device signed out from Account → devices (its API calls then 401); admin overview health/switches/"Stop stuck jobs", user search, jobs page; normal user sees "Admins only" and gets 403 |
| 6 | Web `npm run build`, `tsc --noEmit`, `eslint`; EDL unit tests | clean; **9/9** |
| 7 | Engine tests `python -m unittest discover -s tests` | **16/16** |

**Not tested:** an external penetration test; MFA (not built); CSP without `'unsafe-inline'`; Google sign-in and payment
providers against real accounts; the celery beat schedule running for days (the task itself is tested).

---

## Phase 9 — 2026-11-28 (branch `saas/phase-9-billing`)

Webhooks are replayed exactly as the providers send them, signed with test secrets using each provider's real
algorithm (Razorpay HMAC-SHA256 of the raw body; Stripe timestamped v1 signature via the official library). Outbound
provider API calls are replaced by a recording fake: **no real Razorpay/Stripe account or test keys were used.**

| # | Test | Result |
|---|---|---|
| 1 | Billing (`test_billing.py`, 12) | **PASS 12/12** |
| | **Frontend success without webhook grants nothing**: after checkout, the handler payload is refused unsigned; no confirm/success endpoint exists; plan stays Free, credits unchanged | pass |
| | **Duplicate events credit once**: exact replay → "duplicate"; same payment under a new event id → no second grant, one invoice; **6 simultaneous deliveries → 1 processed + 5 duplicates** | pass |
| | **Forged signatures rejected**: wrong secret, signature of a different body, forged Stripe signature, Stripe event 1 h old (replay window) → 400, nothing stored, 4 audit entries | pass |
| | Amount mismatch (Razorpay payment re-fetched from the API) never grants; the failed attempt rolls back so the provider's retry processes cleanly | pass |
| | Lifecycle: failed renewal → past due (still Pro) → retry succeeds → active, +600; cancel at period end → provider confirms → Free, paid credits kept; existing subscriber can't start a second checkout | pass |
| | Upgrade applies now (prorated), downgrade at renewal; plan switch applied when the provider confirms | pass |
| | Refund: admin-only; credits removed only when the provider confirms; only unused credits removed (130 of 600, 470 already used); no double refund | pass |
| | Stripe: checkout → session linked → invoice.paid (yearly = 12 months of credits) → replay duplicate → payment failed → past due → deleted → Free; wrong amount never grants | pass |
| | Plan limits (video length, clips per run); provider without keys → 503 and "not available"; admin billing RBAC; invoice page owner-only, escaped, strict CSP | pass |
| 2 | Backend suite `cd backend; .venv\Scripts\python.exe -m pytest -q` | **PASS 171/171** |
| 3 | Browser suite `cd web; npx playwright test` | **PASS 5/5** — new: billing page lists the 4 plans, shows "payments aren't set up", buttons disabled; forged webhook 400; checkout 503; credits unchanged |
| 4 | Migration `bcc50cdbe770` (payment credits, Stripe customer id, invoice number sequence); seed command idempotent | up/down/up; seed run twice: 16 created, then 4 updated |

**Not tested (needs the owner's provider accounts):** real Razorpay/Stripe test-mode checkout in a browser, real
webhook deliveries from the providers' dashboards, real refunds. The adapters use the official SDKs
(`razorpay` 2.0.1, `stripe` 17.1.0) but have not called the real APIs.

---

## Phase 8 — 2026-11-28 (branch `saas/phase-8-editor`)

| # | Test | Result |
|---|---|---|
| 1 | **Browser suite** `cd web; npx playwright test` (Edge, isolated stack) | **PASS 4/4** |
| | **Editor (exit criterion):** open editor → preview plays through the cut list → split at playhead (length unchanged) → delete a segment → undo restores, redo re-applies → drag a trim handle → caption style "boxed" + rewrite a word to "ZEBRA" → add a title → save = version 2 → export. Then via the API: **export duration within 0.1 s of the v2 EDL**, QC passed, and the **SRT's words are exactly the EDL's caption words** | pass |
| | Conflict: a second tab saves first; this tab's save is refused ("changed since you opened it") instead of overwriting | pass |
| | Phase 7 happy path + signed-out redirect | pass |
| 2 | EDL editing library `cd web; npm run test:unit` (Node test runner) | **PASS 9/9**: time mapping, trims re-time captions onto the same spoken words, trim bounds, split/delete, a trim through a word never leaves a caption past the end, aspect change keeps tracked centres, preview framing/zoom/caption cards, undo/redo |
| 3 | Backend `cd backend; .venv\Scripts\python.exe -m pytest -q` | **PASS 159/159** — new: an edited EDL (split, trim, rewritten word, title) renders to its exact duration (±1 frame) with SRT words = EDL words and the edited text burned in; out-of-order / overlapping segments refused; saved edits keep caption size; asset picker lists only the caller's own assets |
| 4 | Web `npm run build`, `tsc`, `lint` | clean |

**Bugs found and fixed:** a trim through a word left that caption past the clip end, so the server refused the save
(found by the browser test; fixed in the editing library + unit test); saved EDLs gained `font_size: 72`, shrinking
captions versus the AI version (found while building the caption controls; schema fixed + regression test);
segments in non-source order would have rendered in a different order than shown (now refused by the schema).

**Limits:** the preview plays the full-resolution source (no low-res proxy yet) and approximates fonts and b-roll
(placeholders); framing keyframes can't be edited by hand yet (aspect changes keep the tracked path); no waveform.

---

## Phase 7 — 2026-11-28 (branch `saas/phase-7-web`)

| # | Test | Result |
|---|---|---|
| 1 | **Browser end to end** (`cd web; npx playwright test`, Microsoft Edge, isolated stack: own DB, bucket, queue, ports 8100/3100) | **PASS 2/2** (~40 s) |
| | Happy path: landing → signup → verification link from the (file) outbox → sign in (30 credits) → resumable multipart upload straight to storage → live processing screen (transcribe → find moments) → candidates with 10-score breakdown → Make clip → automatic edit → clip page: player, QC passed, MP4 download (checked: real `ftyp` file) → listed in Exports. Credits 30 → 28 → 27 | pass |
| | Signed-out visitor to /dashboard is sent to /login?next=/dashboard | pass |
| 2 | Backend suite `cd backend; .venv\Scripts\python.exe -m pytest -q` | **PASS 154/154** |
| | New (`test_web_support.py`): resumable upload interrupted after part 1, resumed from the stored-part list, byte-identical download; completing with missing parts refused (400) and the upload stays resumable; browser CORS headers on part uploads; other user 404; abort; analyze auto-starts moments; dashboard counts and active jobs; brand kit; profile; providers; file mail backend refused in production | pass |
| 3 | Web build `npm run build`, `npx tsc --noEmit`, `npm run lint` | build OK (17 routes), 0 type errors, 0 lint errors |

**Found and fixed by the browser test:** the verification page sent the single-use token twice under React's
development double-effect, so the second request reported "invalid link" (now guarded to send once); score
dimensions displayed in database key order (now a fixed order). **Found by backend tests:** S3 accepts completing a
multipart upload with parts missing — the API now checks every part first.

**Not tested:** Google sign-in button (needs credentials); very large uploads in the browser (multipart path tested
in the backend with two parts; browser test uses a 21 MB file = 3 parts); mobile layouts beyond a visual check;
production build served by `next start` under the e2e test (dev server used).

---

## Phase 6 — 2026-11-28 (branch `saas/phase-6-editing`)

| # | Test | Result |
|---|---|---|
| 1 | Backend suite `cd backend; .venv\Scripts\python.exe -m pytest -q` | **PASS 149/149** (7.6 min) |
| | **All 10 presets** render a 9:16 clip from the real-speech test video and **pass QC**; loudness within 1 LU of each preset's target | 10/10 |
| | 1:1, 16:9 and 4:5 outputs pass QC at the right size | 3/3 |
| | **Caption sync** (exit criterion ≤ 50 ms): rendered clip re-transcribed, caption word times vs spoken times | **88/88 matched, median 27 ms**, p95 113 ms |
| | **Face framing** (exit criterion ≥ 95%): real face footage moving ±600 px across a 1920×1080 frame, reframed to 9:16; share of source-face samples where the output shows the face | **tracked 100%** vs centre crop 34% |
| | Music ducking, tapped inside the real render graph: music drops **11 dB** under speech vs the pause (test requires ≥ 8 dB); a music render passes QC | pass |
| | B-roll cut-in visible during its window and gone after | pass |
| | Units: Hinglish transliteration (5 cases), styles for all presets, 5 caption templates incl. Devanagari font, EDL decisions (cuts, no caption overlaps, punch-in spacing, safe-zone position, title), unsupported language refused, blur fallback without faces, piecewise expression | pass |
| | API: automatic edit job → clip v1 (author ai, QC PASS) → manual EDL edit → v2 (author user); stale base version 409, invalid EDL 422, source swap 422, another user's asset 404; export v2 → download; other user 404 on clip/export; music upload needs rights confirmation and real audio | pass |
| 2 | Migration `c32fb2721519` (edit job kind) | applied to dev DB |
| 3 | Engine regression | **PASS 16/16** |

**Found and fixed while testing:** the face tracker flipped between the speaker and a toy / restarted at every source
cut (fixed: tracks match against recent history, only foreground faces can be the subject); causal smoothing lagged
behind a moving face — 69% in frame (fixed: offline zero-lag smoothing, 100%); two flawed ducking measurements
(voice leaking into the measurement band) replaced by a tap on the real render graph.

**Not tested / limits:** face framing measured on one clip with synthetic motion of real footage, not a labelled
multi-speaker set; active speaker = mouth-motion estimate (no audio-visual diarization); "split" multi-speaker layout
not rendered yet; no licensed stock-footage provider connected (b-roll = user uploads + search suggestions);
English / Devanagari caption translation not available (refused, not faked).

---

## Phase 5 — 2026-11-28 (branch `saas/phase-5-moments`)

| # | Test | Result |
|---|---|---|
| 1 | Backend suite `cd backend; .venv\Scripts\python.exe -m pytest -q` | **PASS 118/118** |
| | Intelligence units (`test_intelligence.py`, 23): sentence split incl. Devanagari danda; thought units; housekeeping detection; refinement (cuts intro/sponsor, pulls in a needed setup, adds the answer to a closing question); candidates never contain housekeeping; all 10 dimensions with rationale + evidence; 10 presets valid; diverse picks never overlap; short sources relax length and say so | pass |
| | **Anti-fabrication** (7 cases): exact and shortened quotes accepted; altered "quote", invented number, ungrounded paraphrase, quote citing sentences outside the clip — all rejected; heuristic hooks are always verbatim | pass |
| | **LLM path with a fake provider**: model picks refined (intro cut), fabricated quote rejected and listed under `rejected_hooks`, out-of-range / reversed picks dropped, invalid evidence ids removed, cost recorded; provider failure/refusal → heuristic with a warning | pass |
| | End to end: analyze → moments job → ranked candidates (10 scores, hooks, transcript) → render from a candidate id (QC PASS); other user gets 404 on candidates and can't render them; heuristic run charged 1 credit, $0 AI cost | pass |
| | Benchmark gates (below) as a regression test | pass |
| 2 | Migration `673c2b1ece91` (moments job kind, candidate details) | up → down → up on the dev DB |
| 3 | Engine regression | **PASS 16/16** |

### Moment-detection benchmark (`benchmarks/eval_moments.py`, heuristic method)
Hand-written transcripts (EN, Hinglish, Hindi) with hand-labelled "good" moments and "avoid" spans; synthetic
speech timing; a hit = sentence-level IoU ≥ 0.5. **The same person wrote the labels and the rules**, so these numbers
check the selection logic, not real-world quality.

| Set | When labelled | recall@k | precision@k | exact boundaries | avoid violations | quotes verified |
|---|---|---|---|---|---|---|
| set_v1 (10 videos), first run | before any run | 0.79 | 0.79 | 0.58 | 8 | 71/71 |
| heldout_v1 (4 videos), before rule changes | after the first run, before changes | 0.875 | 0.875 | 0.625 | 3 | 18/18 |
| set_v1 after fixes | | **1.00** | **1.00** | 0.79 | 1 | 68/68 |
| **heldout_v1 after fixes** (never used for tuning) | | **1.00** | **1.00** | **1.00** | **0** | 18/18 |

Fixes made between the runs (general editorial rules, not per-video): housekeeping detection (greetings, sponsors,
channel asks, breaks, admin, outros; EN/Hinglish/Hindi) cut from edges and never allowed inside a clip; a
completeness penalty per extra thought unit. Remaining known miss: one story clip in set_v1 runs into
"So that's the story / share it" — left as is rather than adding a rule for one video.

**Not tested:** the real Claude path (no API key on this machine) — only its plumbing, with a fake provider;
real footage with labels; speaker diarization (not built).

---

## Phase 4 — 2026-11-28 (branch `saas/phase-4-jobs`)

Real services (Docker), real ffmpeg, real faster-whisper on the RTX 3050 (large-v3-turbo, CUDA fp16).

| # | Test | Result |
|---|---|---|
| 1 | Backend suite `cd backend; .venv\Scripts\python.exe -m pytest -q` | **PASS 95/95** |
| | Analyze end to end: credits held (1) → captured; transcript language `en`, >60 words; progress only moves forward; duplicate delivery skipped | pass |
| | **Same file, two users → two separate transcripts** under each user's storage prefix; the other user gets 404 on job, cancel, outputs, list (engine finding E1) | pass |
| | Render: refused with `needs_analysis` before analysis (no charge); then 2 clips → QC PASS, 1080x1920, downloadable, thumbnails; credits 30 → 27 | pass |
| | **Seeked render = unseeked render** (picture mean diff < 2/255, audio error < 10% of level, same length) (E5) | pass |
| | **Cancel a running render → ffmpeg process tree killed within 10 s**, no ffmpeg left, credits released, temp dir deleted | pass |
| | Cancel a queued job → immediate, credits released; a late worker delivery skips it; retry works | pass |
| | Storage loses the source → transient error → automatic retries → failed after 3 attempts; 3 holds and 3 releases; retry refused | pass |
| | No credits → 402; **8 simultaneous submits with 3 credits → exactly 3 accepted** (row lock) | pass |
| | Idempotency key returns the same job; render validation (6 cases); SSE stream ends with final state; admin credit adjustment idempotent + RBAC; engine `sys.exit` → `EngineError` | pass |
| | Regressions: runner returns ffprobe stdout; a worker crash fails the job and releases credits | pass |
| | **Real Celery worker** (`--pool=solo`, Redis broker) runs analyze then render from the queue | pass |
| 2 | **2-hour source** (`benchmarks/long_transcribe.py`, narration looped under a test pattern) | see below |
| 3 | Engine regression `python -m unittest discover -s tests` | **PASS 16/16** |

### 2-hour transcription benchmark (run 2, after warming the models; raw numbers: `docs/benchmarks-phase4-2h.json`)
| Measure | Chunked (platform) | Engine style (whole file in RAM) |
|---|---|---|
| Transcription time | 204 s for 7,200 s of speech (**35× real time**, GPU) | not run (memory only) |
| Process memory after each 10-min chunk | 868, 872, 877, 882, 883, 883, 883, 884, 884, 884, 885, 885 MB — **flat (+17 MB over 2 h)** | — |
| Peak memory | 1,293 MB (inference spikes; baseline with models loaded 717 MB) | 1,812 MB |
| Audio held in RAM | one chunk (~38 MB) | **659 MB, growing with length** (~3.3 GB for 10 h) |
| Words | 12,343, in order, last word at 7,199.98 s | — |
| Words per 10-min window | 980–1,060 in all 12 windows (**no loss at chunk boundaries**) | — |

Run 1 (models loaded during the run) gave the same speed and word count; its higher "growth" figure was the one-time
language-detector load, which is why run 2 loads models first.

**Bugs found by these tests and fixed:** the progress runner dropped ffprobe's stdout (QC got empty JSON); a crash
before job pick-up left the job queued forever with credits held; credit hold/release keys collided after a retry
(found in review before running); the `pipeline` package wasn't importable from the celery launcher (moved into `app/`).

**Not tested:** real multi-hour footage with music/crosstalk (only looped narration); Hinglish across chunk
boundaries; two GPU workers at once; Linux prefork workers.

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
