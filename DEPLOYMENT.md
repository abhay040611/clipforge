# Deployment

_Status (Phase 1): **nothing deployable exists yet** beyond the local CLIs. Production deployment is Phase 12._

## Today: local only
See `PROJECT_STATUS.md` §5 (installation) and `ENGINE_README.md`. Requires FFmpeg on PATH, Python 3.12, Node 24 for
Remotion, and optionally CUDA 12 cuBLAS + cuDNN 9 for GPU transcription.

## Planned topology
| Service | Image | Scale | Notes |
|---|---|---|---|
| `web` | Next.js standalone | horizontal | static + SSR |
| `api` | FastAPI (uvicorn) | horizontal | stateless |
| `worker-cpu` | Python + FFmpeg | horizontal | ingest, scenes, render |
| `worker-gpu` | CUDA runtime + faster-whisper + ONNX Runtime GPU | 1 per GPU | transcription, faces |
| `worker-ai` | Python | horizontal | LLM calls (I/O bound) |
| `postgres` | PostgreSQL 16 | 1 + backups | managed DB recommended |
| `redis` | Redis 7 | 1 | broker, rate limits |
| object storage | MinIO (dev) / any S3-compatible (prod) | — | lifecycle rules for temp + renders |
| reverse proxy | Caddy or nginx | 1+ | TLS, upload size limits |

Local development will use `infra/docker-compose.yml` (Phase 2). Docker Desktop is installed on the dev PC but its
daemon was not running during the Phase 1 audit.

## Capacity planning (to be measured in Phase 11)
Phase 1 measurement on RTX 3050 6 GB: a 66 s source → transcription (large-v3-turbo, GPU) + 9:16 render + QC in
~47 s end to end. Multi-hour throughput is not yet measured; no throughput promises until it is.
