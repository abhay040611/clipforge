# Deployment

_Status (Phase 12): production images and a single-machine compose stack (TLS proxy, API, web, GPU + render workers,
scheduler, backups, Prometheus, Grafana) exist and were deployed to a clean staging stack on this machine by
following the steps below (`TEST_REPORT.md`, Phase 12). Not yet done: a deploy on a real server with a real domain,
Kubernetes manifests, multi-machine scaling. Development setup (venvs, local services) is further below._

## Production / staging (Phase 12)
```
infra/compose.prod.yml            the stack                infra/docker/*.Dockerfile   images
infra/prod/prod.env.example       settings (copy -> prod.env, git-ignored)
infra/prod/s3.json.example        storage keys (copy -> s3.json, git-ignored)
infra/prod/Caddyfile              TLS proxy: app site + storage site
infra/prod/prometheus.yml, alerts.yml, grafana/   monitoring
docs/runbooks/                    deploy/upgrade/rollback, backup-restore, incidents, secrets
```

| Service | Image | Role |
|---|---|---|
| `proxy` | caddy:2.11.9-alpine | the only published ports: TLS (Let's Encrypt, or Caddy's internal CA for staging), HSTS, `/api/*` → api, rest → web, storage site → object store; `/metrics` never routed |
| `web` | clipforge-web | Next.js standalone server (non-root) |
| `api` | clipforge-backend (cpu) | FastAPI behind the proxy (`--proxy-headers`), health-checked |
| `migrate` | clipforge-backend | one-shot on every deploy: `alembic upgrade head` + `app.cli bootstrap` (plans, bucket, CORS) |
| `worker-gpu` | clipforge-backend-gpu | transcription queue, 1 per GPU, CUDA libraries inside, models in a volume |
| `worker-cpu` | clipforge-backend (cpu) | renders + proxies, `RENDER_CONCURRENCY` (2), NVENC through the NVIDIA runtime (`video` capability) |
| `beat` | clipforge-backend | stuck-job reaper every 15 min |
| `backup` | clipforge-backend | `pg_dump` every 24 h + SHA-256 (+ off-machine bucket), `restore-check` |
| `postgres`, `redis`, `objectstore` | postgres:16, redis:7, SeaweedFS | on an internal network with no internet and no published ports |
| `prometheus`, `grafana` | v3.16.0, 13.3.2 | bound to 127.0.0.1 (SSH tunnel); 9 alert rules, provisioned dashboard |
| `mailsink` (profile `staging`) | clipforge-backend | STARTTLS SMTP sink with its own certificate, so staging runs the real SMTP code |

### Images
From the repository root (tag with the release, e.g. `git describe --tags`):
```powershell
docker build -f infra/docker/backend.Dockerfile --target cpu --build-arg RELEASE=<ver> -t clipforge-backend:<ver> .
docker build -f infra/docker/backend.Dockerfile --target gpu --build-arg RELEASE=<ver> -t clipforge-backend-gpu:<ver> .
docker build -f infra/docker/web.Dockerfile --build-arg S3_PUBLIC_ORIGIN=https://<STORAGE_HOST> -t clipforge-web:<ver> .
```
Sizes: backend 2.1 GB (ffmpeg 7.1, fonts, Python deps), backend-gpu 5.7 GB (+ CUDA cuBLAS/cuDNN), web 0.4 GB.

### Production on a server
Requirements: Linux with Docker Engine + Compose v2, NVIDIA driver + NVIDIA Container Toolkit for the GPU, DNS for
`APP_HOST` and `STORAGE_HOST`, ports 80/443 open. Steps: `docs/runbooks/deploy.md` → "First deploy". In short:
```
cp infra/prod/prod.env.example infra/prod/prod.env    # replace every CHANGE_ME
cp infra/prod/s3.json.example infra/prod/s3.json      # same storage keys
docker compose -f infra/compose.prod.yml --env-file infra/prod/prod.env up -d --wait
docker compose -f infra/compose.prod.yml --env-file infra/prod/prod.env exec api python -m app.cli make-admin you@example.com
```
`ENV=production` refuses the console/file mail backends, hides API docs and internal error details, and needs
`COOKIE_SECURE=true` (set by the compose file). Email goes over SMTP with a verified STARTTLS certificate.

### Staging on one machine (the Phase 12 exit test)
The production stack with Caddy's internal CA on `https://localhost:8443` (app) and `:8444` (storage), the mail sink,
and the machine's existing Whisper model cache mounted read-only (no model download). From the repository root:
```powershell
# 1. images (above), tagged "staging"
# 2. fresh random secrets -> infra/prod/prod.env + s3.json (refuses to overwrite)
backend\.venv\Scripts\python.exe infra/staging/make_env.py --model-cache $env:USERPROFILE\.cache\huggingface\hub
# 3. start
docker compose -f infra/compose.prod.yml --env-file infra/prod/prod.env --profile staging up -d --wait
# 4. end-to-end check through the TLS proxy (upload -> analyse -> clip -> export -> proxy, monitoring, backup/restore)
backend\.venv\Scripts\python.exe infra/staging/smoke.py
# 5. remove everything (containers, volumes, secrets)
docker compose -f infra/compose.prod.yml --env-file infra/prod/prod.env --profile staging down -v
Remove-Item infra/prod/prod.env, infra/prod/s3.json
```
Grafana: `http://127.0.0.1:3001` (user `admin`, password `GRAFANA_ADMIN_PASSWORD` in prod.env). Prometheus:
`http://127.0.0.1:9090`. To trust the staging certificate in a browser, import
`infra/staging/state/caddy-root.crt` (written by smoke.py) or accept the warning.

### Not built (yet)
- Kubernetes manifests (the compose file is the source of truth; services map 1:1 to Deployments + a Job for `migrate`).
- Alertmanager (rules are evaluated and visible in Prometheus; wire an Alertmanager for email/Slack/pager).
- Off-machine media backup (use the storage provider's versioning/replication; see `docs/runbooks/backup-restore.md`).
- Log shipping (containers log JSON/stdout; collect with your platform's log driver).

## Local development infrastructure (Phase 2, working)
```powershell
copy infra\.env.example infra\.env          # then replace every CHANGE_ME
copy infra\s3.json.example infra\s3.json    # same S3 keys as in .env
docker compose -f infra/docker-compose.yml --env-file infra/.env up -d --wait
python -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.lock.txt
cd backend; .venv\Scripts\python.exe -m alembic upgrade head; .venv\Scripts\python.exe -m pytest -q
```
Ports (localhost only): Postgres 55432, Redis 56379, S3 58333. If Docker Desktop shows `WSL_E_USER_NOT_FOUND`,
quit it, run `wsl --unregister docker-desktop`, and start it again (it rebuilds its internal distro).

## Backend settings (environment variables)
| Variable | Default | Production |
|---|---|---|
| `ENV` | development | `production` (disables `/api/docs`, forbids console email) |
| `COOKIE_SECURE` | false | **true** (HTTPS only) |
| `APP_BASE_URL` / `API_BASE_URL` / `CORS_ORIGINS` | localhost | your domains |
| `MAIL_BACKEND` | console (prints emails to the log) | `smtp` + `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM` |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | unset (Google sign-in off) | from Google Cloud console; redirect URI `API_BASE_URL/api/v1/auth/google/callback` |
| `S3_ENDPOINT`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET`, `S3_REGION` | local SeaweedFS | your S3 provider |
| `LLM_PROVIDER` / `LLM_MODEL` / `LLM_EFFORT` | anthropic / claude-opus-5-5 / high | `none` = heuristic only (no AI cost) |
| `ANTHROPIC_API_KEY` | unset → heuristic method | put it in `backend/.env` (git-ignored) or the secret store; transcripts are sent to Anthropic |
| `DATABASE_URL` or `POSTGRES_*`, `REDIS_*` | compose values | managed services |

Behind a reverse proxy run `uvicorn app.main:app --proxy-headers --forwarded-allow-ips=<proxy ip>` so rate limits
and the audit log see real client IPs.

## Workers (Phase 4)
From `backend/` with the services running:
```powershell
.venv\Scripts\celery.exe -A app.workers.celery_app worker -Q gpu --pool=solo -n gpu@%h   # transcription (one per GPU)
.venv\Scripts\celery.exe -A app.workers.celery_app worker -Q cpu --pool=solo -n cpu@%h   # rendering (add more for throughput)
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```
One worker can take both queues for local use: `-Q gpu,cpu`. Windows needs `--pool=solo`; Linux containers can use
prefork. Temporary job files go to `WORKER_SCRATCH` (default `work/saas/<job id>`) and are deleted after each job.
Job settings: `WHISPER_MODEL` (auto), `TRANSCRIBE_CHUNK_S` (600), `MAX_CLIPS_PER_JOB` (20), `FREE_SIGNUP_CREDITS` (30).

**Scheduler (Phase 10).** Run one `celery beat` next to the workers so stuck jobs are cleaned up every 15 minutes
(queued > 60 min, or running with no progress for 30 min → failed, credits returned):
```powershell
.venv\Scripts\celery.exe -A app.workers.celery_app beat
```
Without it, an admin can do the same from Admin → Problems → "Stop stuck jobs".

**Feature switches.** Admin → Overview: pause sign-ups, pause uploads (maintenance), turn off AI moment detection
(heuristic only, no AI cost). All default on; every change is in the audit log.

## Web app (Phase 7)
```powershell
cd web
npm ci
npm run dev            # http://localhost:3000, proxies /api to API_URL (default http://127.0.0.1:8000)
npm run build; npm run start   # production
npx playwright test    # browser end-to-end test on an isolated stack (uses installed Microsoft Edge)
```
`API_URL` points the `/api` rewrite at the backend. The browser uploads directly to object storage, so the bucket's
CORS rules (set by `ensure_bucket()` from `CORS_ORIGINS`) must list the web app's origin.
`S3_PUBLIC_ORIGIN` (build time) is the storage origin the browser uses; the Content-Security-Policy only allows uploads
to, and media from, that origin (default `http://127.0.0.1:58333`). Set it to the public storage/CDN origin in production.

## Payments (Phase 9)
1. Create plans/prices in the Razorpay and Stripe dashboards (test mode first) matching `backend/app/billing/catalog.py`
   (set your real prices there first).
2. Set `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`, `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`,
   and one id per price: `RAZORPAY_PLAN_<PLAN>_<MONTH|YEAR>`, `STRIPE_PRICE_<PLAN>_<MONTH|YEAR>`; `INVOICE_SELLER`
   (JSON: name, address, tax id).
3. `cd backend; .venv\Scripts\python.exe -m app.billing.seed`
4. Webhook URLs: `https://<api>/api/v1/webhooks/razorpay` (events: subscription.*, payment.failed, refund.processed)
   and `https://<api>/api/v1/webhooks/stripe` (checkout.session.completed, invoice.paid, invoice.payment_failed,
   customer.subscription.updated/deleted, charge.refunded).
5. Run one test-mode purchase, renewal, cancellation and refund end to end before going live (not yet done).

## Editing assets
The face detector model ships in the repo: `backend/models/face_detection_yunet_2023mar.onnx` (OpenCV Zoo, MIT,
SHA-256 `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`). Caption fonts: Windows uses Arial /
Arial Black / Nirmala UI (Devanagari); Linux worker images must install `fonts-noto` (Noto Sans Devanagari) and an
Arial-compatible font (e.g. `fonts-liberation`), or captions fall back to a default font.

## Capacity planning (measured in Phase 11 on one laptop: RTX 3050 6 GB, 16 CPU threads)
Benchmarks: `backend/benchmarks/throughput.py` (5 videos, 10 clips), `encoder_quality.py`, `transcribe_ab.py`;
results in `backend/benchmarks/perf/`. Numbers are for this machine only; measure again on the real servers.

| Step | Measured |
|---|---|
| Transcription (GPU, large-v3-turbo) | 30-min video in ~51 s (median, ~36× real time); 2 h in 204 s (Phase 4) |
| Clip render, 9:16, captions, QC (1 at a time) | **4.4 s per clip** on average (baseline before Phase 11: 21.5 s); 3.7 s of output per wall-clock second |
| Renders in parallel (NVENC) | 2 at once: 4.7 s of output per second (best value); 3 at once: +9% more for +32% latency per clip |
| Renders in parallel (x264, no GPU) | saturates the CPU at 2 renders (2.8 s of output per second) |
| Editor proxy | 30-min 1080p source → 540p proxy in 72 s (GPU), 1.2 Mbps; runs in the background after analysis |
| Failure rate | 0 of 10 benchmark clips in every configuration (11 runs, 110 renders) |

**Recommended per GPU machine:** one `gpu` worker (transcription) and **two `cpu` workers** (renders + proxies) with
`VIDEO_ENCODER=auto`. Without a GPU: two `cpu` workers per 16 threads.

**Performance settings (Phase 11):**
| Setting | Default | Meaning |
|---|---|---|
| `VIDEO_ENCODER` | `auto` | `auto` = NVENC when the GPU can open a session, else x264; `x264`; `nvenc`. A refused GPU session falls back to x264 for that render |
| `SOURCE_CACHE_GB` | `0` (off) | worker-local cache of downloaded sources; set e.g. `50` on render workers so each clip of a long video doesn't download the whole source again |
| `SOURCE_CACHE_TTL_H` | `6` | cached sources unused this long are removed (also bounds how long a deleted user's media can stay on a worker) |
| `SOURCE_CACHE_DIR` | `work/source-cache` | put it on the worker's local SSD |
| `TRANSCRIBE_PARALLEL` | `1` | chunks transcribed at once on a GPU; 2 was only ~2% faster on the RTX 3050 (more GPU memory) |

