# ClipForge AI — Cloud migration plan (audit + implementation plan)

_2026-11-28 · status: **proposal, nothing deployed or purchased** · input: the founder's "cloud-first SaaS" brief_

## 1. Audit result in one paragraph
Most of the target architecture already exists and is tested: Next.js frontend, FastAPI backend, PostgreSQL, Redis +
Celery queue, separate GPU (transcription) and CPU/NVENC (render) workers, S3-compatible storage with resumable
multipart uploads straight from the browser, a browser editor, Docker images, monitoring (Prometheus/Grafana/Sentry-
protocol) and verified backups (Phases 1–12). What is **missing** is not the product but the **place it runs**:
today everything runs on the founder's laptop (staging + a temporary Cloudflare quick tunnel). The migration is
therefore mostly infrastructure: remote servers, real object storage (R2), a domain, CI from GitHub, three separate
environments — plus the new visual identity. No rewrite is needed.

## 2. Requirement-by-requirement audit
| # | Requirement | Today | Gap / work |
|---|---|---|---|
| 1 | Works in any modern browser | ✅ Next.js web app, tested in Edge (Playwright) | add Chrome/Firefox/Safari to the browser test matrix |
| 2 | Users need no Docker | ✅ users only use a browser | — (Docker is only for servers) |
| 3 | Users need no Python/FFmpeg/Node | ✅ all processing is server-side | — |
| 4 | Founder's laptop can be OFF | ❌ staging + public link run on the laptop | move all services to remote servers (M3–M5) |
| 5 | Backend + workers remote | ❌ (images exist, no remote host) | provision app server + GPU worker host (M3, M4) |
| 6 | Docker Engine on cloud servers | ✅ images + `infra/compose.prod.yml` ready | split the single-machine compose into **app** and **worker** roles (M2) |
| 7 | Public 24/7 | ❌ quick-tunnel link, changes on restart, laptop-bound | domain + DNS + TLS on the app server (M3) |
| 8 | Large resumable uploads | ✅ S3 multipart, 8 MB parts, resumes after a closed tab, up to 20 GB | verify against R2 (multipart, CORS, presigned URLs, checksums) (M1) |
| 9 | Cloud AI clipping + rendering | ✅ code ready (heuristic + Claude path, GPU/NVENC renders) | GPU host; Claude path needs `ANTHROPIC_API_KEY` (never run against the real API yet) |
| 10 | Premium browser editor | ✅ functional editor (Phase 8) | premium pass: new design system, waveform, proxy-first scrubbing, keyboard UX (M6) |
| — | Design: charcoal/black, violet + blue, Inter/Geist, dark **and light** | ⚠️ dark-only "ember" orange theme; Geist already used | new tokens + light mode + component refresh (M6) |
| — | Next.js / FastAPI / Postgres / Redis | ✅ | — |
| — | Remote Docker Engine, independent CPU/GPU workers | ⚠️ workers independent in code (queues), same machine in compose | worker compose role joins over a private network (M2/M4) |
| — | Cloudflare R2 or equivalent | ⚠️ SeaweedFS (S3 API) | R2 via the existing S3 code: config change + verification (M1) |
| — | GitHub source control | ⚠️ remote exists; `origin/main` has only the initial commit; 12 phase branches local, **never pushed** | push branches + PR into `main` (needs founder OK); add CI (M0) |
| — | Monitoring + backups | ✅ Prometheus (9 alerts), Grafana, Sentry-protocol errors, daily verified `pg_dump` | alert delivery (none yet), off-site backups to R2, uptime check from outside (M5) |
| — | Separate dev / staging / prod | ❌ one laptop | three environments (section 4) |

## 3. Target architecture
```
                    users' browsers (any laptop/desktop)
                                │ HTTPS
            ┌───────────────────┴─────────────────────┐
   app.<domain> (Cloudflare DNS, proxied)      media.<domain> / R2 endpoint
            │                                         │  presigned PUT/GET (multipart, resumable)
   ┌────────▼──────── APP SERVER (CPU, always on) ─────▼───────┐
   │ Caddy TLS · web (Next.js) · api (FastAPI) · beat · backup │      Cloudflare R2
   │ Postgres* · Redis* · Prometheus · Grafana                 │      (uploads, renders,
   └────────▲──────────────────────────────────────────────────┘       proxies, backups)
            │ private network (WireGuard/Tailscale or provider VPC): Postgres, Redis only
   ┌────────┴──────── GPU WORKER HOST(S) ─────────────────────┐
   │ worker-gpu (transcription) · worker-cpu (render + NVENC)  │  ← scale out, or start on demand
   └───────────────────────────────────────────────────────────┘
   * managed Postgres/Redis are a drop-in alternative (DATABASE_URL / REDIS_*)
```
- **Storage moves to R2** (no egress fees for downloads/plays; S3 API = no code rewrite). Browser uploads go straight
  to R2 (never through Cloudflare's 100 MB proxied-request limit or the app server).
- **Workers never take public traffic**; they only reach Postgres/Redis over the private network and R2 over HTTPS.
- **GPU is the main cost.** Phase 11 measured one RTX 3050 laptop: 30-min video transcribed in ~51 s, a clip rendered in
  ~4.4 s, 2 renders at once per GPU. A single modest GPU serves early traffic; scale-to-zero (start the GPU host when
  the queue is non-empty) is planned as an option to cut idle cost.

## 4. Environments
| | Development | Staging | Production |
|---|---|---|---|
| Where | founder's laptop **or** a remote dev box (Claude Code over SSH / cloud session) | small cloud server(s), can be stopped when idle | always-on app server + GPU worker host |
| Data | local Postgres/Redis/SeaweedFS (Phase 2 compose) | own DB, own R2 bucket, fake mail sink, no real payments | own DB, own R2 bucket, real SMTP, real payment keys |
| Domain | localhost | `staging.<domain>` (access-restricted) | `app.<domain>` |
| Deploys | manual | automatic from `main` after CI | manual promotion of a tested image tag (same image as staging) |
| Secrets | `infra/.env` | provider secret store / `prod.env` on the host | provider secret store / `prod.env` on the host, separate keys |

The laptop is never part of staging or production after M5.

## 5. Implementation phases (each ends with a measured exit test; nothing is bought without approval)
| Phase | Work | Exit test | Needs from founder |
|---|---|---|---|
| **M0 Source control + CI** | push the 12 phase branches; one PR into `main`; GitHub Actions: backend tests (CPU parts), web build/tsc/lint/unit, engine tests, pip/npm audit, image builds; GPU/video tests stay a manual pre-release gate | `main` builds green in CI | OK to push + open PR |
| **M1 R2 storage** | `S3_ENDPOINT`/`S3_PUBLIC_ENDPOINT`/region `auto`; bucket CORS; lifecycle rule for abandoned multipart uploads; test upload/resume/download/presign/checksum against a free-tier R2 bucket | full upload→clip→export test against R2 from a dev machine | Cloudflare account + R2 bucket + API token |
| **M2 Split deploy roles** | `compose.app.yml` (proxy, web, api, beat, backup, monitoring, optional db/redis) and `compose.worker.yml` (gpu/cpu workers); private-network settings; Postgres/Redis TLS or private-only binding; image registry (GHCR) | both roles start against each other locally | — |
| **M3 Staging in the cloud** | small CPU server for app role + GPU host (or one GPU server) for staging; Caddy + Let's Encrypt on `staging.<domain>`; deploy from GHCR images | staging smoke test (the existing 32 checks) passes with the laptop OFF | domain, provider choice, **approval of a cost estimate** |
| **M4 Production** | production app server + GPU worker host, separate DB/R2/keys; real SMTP; Sentry DSN; payments in test mode first | production smoke test; 24-h soak with laptop off | provider/plan approval, SMTP provider, Sentry/GlitchTip |
| **M5 Operations** | alert delivery (email/Slack), external uptime check, off-site DB backups to R2 + restore drill, deploy/rollback via CI, cost dashboard; optional GPU scale-to-zero | restore drill from R2; alert received on a forced failure | alert channel |
| **M6 Design system + editor** | new identity (section 6): tokens, light/dark, components, landing; editor premium pass (waveform, proxy scrubbing, shortcuts, timeline polish); browser test matrix | visual review by founder; all browser tests pass in Chrome/Firefox/Safari | design sign-off |
| **M7 Launch readiness** | MFA for admins, external security review/pen test, load test (uploads + queue), real prices/plans, legal pages | launch checklist complete | prices, legal text, pen-test vendor |

M6 can run in parallel with M1–M3 (it touches only `web/`). Every phase is on its own branch with tests, as before.

## 6. Design direction (M6)
- **Tokens, not colours in components.** The current theme names its accent `ember` (orange) across components; it
  becomes semantic tokens (`--accent`, `--accent-2`, `--surface-1..3`, `--text`, `--muted`, `--border`) so dark and
  light modes are a token swap.
- **Dark:** deep charcoal background (#0b0b10 range), black surfaces with 1-px borders, electric violet accent (#7c5cff
  range) with subtle blue highlights (#3b82f6 range) for focus/progress. **Light:** off-white surfaces, same violet.
- **Type:** Geist is already in use (Inter as an alternative); tighter type scale, tabular numbers in the editor.
- **Motion:** short (120–200 ms) transitions with the existing Motion library; respects `prefers-reduced-motion`.
- **Icons:** Lucide (already in use), one stroke width.
- **Theme switch:** system default + manual toggle, stored per user; contrast checked (WCAG AA) in both modes.

## 7. Risks and how they're handled
| Risk | Handling |
|---|---|
| GPU cost runs away | quotes before purchase; one GPU first; queue-based scale-to-zero option; usage dashboards (Phase 10) |
| R2 differences from S3 (checksums, CORS, multipart details) | M1 tests every storage call against real R2 before anything else moves |
| Data loss during the move | nothing to migrate yet except demo data; production starts empty; backups verified before launch |
| Breaking working features | no rewrites; same images/tests; staging must pass the full smoke test before production |
| Secrets leaking via GitHub | secret scan before every push (as in every phase); `.env`/`prod.env` git-ignored; CI uses GitHub secrets |
| Laptop still secretly in the path | M3/M4 exit tests run with the laptop switched off |

## 8. Decisions and approvals the founder must give (nothing proceeds past each line without it)
1. **Push to GitHub:** OK to push the 12 branches and open one PR into `main`? (private repo recommended)
2. **Domain:** which domain (e.g. `clipforge.ai` or similar) — buy it yourself, or approve a specific purchase.
3. **Cloud provider + budget:** I will collect current quotes (app server, GPU options, managed DB optional) and
   present 2–3 options with monthly totals; you pick one. No purchase without your written OK.
4. **Cloudflare account** for R2 + DNS (free tier is enough to start); you create it and share an API token
   scoped to one bucket.
5. **Email provider** (transactional SMTP), **error reporting** (Sentry/GlitchTip), **alert channel**.
6. **Claude API key** and monthly AI budget (or stay on the free heuristic at first).
7. **Design sign-off** for M6 before it ships.

## 9. Recommended first steps (no cost, no outside accounts)
1. M0 locally: CI workflow files + the split compose roles (M2) — reviewable on branches before anything is pushed.
2. M6 design tokens + light/dark mode on a branch, with screenshots for your review.
3. In parallel, you: create the Cloudflare account (for R2), decide on the domain, and approve pushing to GitHub.
