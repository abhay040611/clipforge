# syntax=docker/dockerfile:1
# ClipForge AI backend image (Phase 12). Build context: the repository root.
#   docker build -f infra/docker/backend.Dockerfile --target cpu -t clipforge-backend:<ver> .
#   docker build -f infra/docker/backend.Dockerfile --target gpu -t clipforge-backend-gpu:<ver> .
# cpu: API, render workers (NVENC works through the NVIDIA runtime's driver libraries), scheduler, backups.
# gpu: + CUDA libraries (cuBLAS, cuDNN) for faster-whisper transcription on an NVIDIA GPU.
# The engine (engine/, config/presets.json) is copied unchanged next to the backend, as in the repository.

FROM python:3.12-slim-trixie AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# ffmpeg 7.x (filter scripts via -/filter_complex, libass subtitles, NVENC); Noto Devanagari + Liberation for captions;
# postgresql-client for backups; openssl for the staging mail sink's certificate; tini as PID 1
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-noto-core fonts-liberation2 fontconfig \
      postgresql-client openssl ca-certificates tini \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 10001 --create-home --home-dir /home/app app
WORKDIR /app

FROM base AS deps-cpu
COPY backend/requirements.lock.txt /tmp/requirements.lock.txt
# CPU image: everything except the CUDA wheels (~2 GB) and Windows-only helpers
RUN grep -viE '^(nvidia-|colorama==)' /tmp/requirements.lock.txt > /tmp/req.txt && pip install -r /tmp/req.txt

FROM deps-cpu AS deps-gpu
RUN grep -iE '^nvidia-' /tmp/requirements.lock.txt > /tmp/req-gpu.txt && pip install -r /tmp/req-gpu.txt

FROM deps-cpu AS cpu
ARG RELEASE=dev
ENV RELEASE=${RELEASE} WORKER_SCRATCH=/scratch SOURCE_CACHE_DIR=/scratch/source-cache HF_HOME=/models/hf
COPY engine /app/engine
COPY config /app/config
COPY backend/app /app/backend/app
COPY backend/migrations /app/backend/migrations
COPY backend/models /app/backend/models
COPY backend/schemas /app/backend/schemas
COPY backend/alembic.ini /app/backend/alembic.ini
COPY infra/staging/smtp_sink.py /app/infra/staging/smtp_sink.py
RUN mkdir -p /scratch /backups && chown app:app /scratch /backups
WORKDIR /app/backend
USER app
ENTRYPOINT ["tini", "--"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]

FROM cpu AS gpu
USER root
COPY --from=deps-gpu /usr/local/lib/python3.12/site-packages/nvidia /usr/local/lib/python3.12/site-packages/nvidia
# Linux finds the pip-installed CUDA libraries through the loader path (on Windows engine/transcribe adds DLL dirs)
ENV LD_LIBRARY_PATH=/usr/local/lib/python3.12/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.12/site-packages/nvidia/cudnn/lib:/usr/local/lib/python3.12/site-packages/nvidia/cuda_nvrtc/lib
USER app
