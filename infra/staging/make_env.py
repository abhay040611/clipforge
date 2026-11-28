"""Write a staging prod.env + s3.json with fresh random secrets (Phase 12 staging deploy on one machine).

    python infra/staging/make_env.py [--model-cache <path to huggingface/hub>]

Staging = the production stack with: TLS from Caddy's internal CA on https://localhost:8443 (app) and :8444
(storage), the STARTTLS mail sink instead of a real SMTP server, and an existing local model cache mounted read-only.
Refuses to overwrite an existing prod.env. Secrets are random and never printed.
"""
from __future__ import annotations

import argparse
import json
import secrets
from pathlib import Path

PROD = Path(__file__).resolve().parents[1] / "prod"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-cache", default=None)
    ap.add_argument("--tag", default="staging")
    a = ap.parse_args()
    env, s3 = PROD / "prod.env", PROD / "s3.json"
    if env.exists() or s3.exists():
        raise SystemExit(f"{env} or {s3} already exists; delete them first to make new staging secrets")
    tok = lambda: secrets.token_urlsafe(24)  # noqa: E731
    access, secret = "cf" + secrets.token_hex(8), tok()
    text = (PROD / "prod.env.example").read_text(encoding="utf-8")
    values = {
        "STACK_NAME": "clipforge-staging", "BACKEND_IMAGE": f"clipforge-backend:{a.tag}",
        "BACKEND_GPU_IMAGE": f"clipforge-backend-gpu:{a.tag}", "WEB_IMAGE": f"clipforge-web:{a.tag}",
        "APP_HOST": "localhost", "STORAGE_HOST": "localhost", "APP_PORT": "8443", "STORAGE_PORT": "8444",
        "HTTP_PORT": "8080", "TLS_ISSUER": "internal",
        "POSTGRES_PASSWORD": tok(), "REDIS_PASSWORD": tok(), "S3_ACCESS_KEY": access, "S3_SECRET_KEY": secret,
        "MAIL_FROM": "ClipForge Staging <no-reply@clipforge.staging>", "SMTP_HOST": "mailsink", "SMTP_PORT": "2525",
        "SMTP_USER": "", "SMTP_PASSWORD": "", "GRAFANA_ADMIN_PASSWORD": tok(),
    }
    lines = []
    for line in text.splitlines():
        key = line.split("=", 1)[0].strip()
        if "=" in line and not line.lstrip().startswith("#") and key in values:
            line = f"{key}={values[key]}"
        elif line.startswith("# SMTP_CA_FILE="):
            line = "SMTP_CA_FILE=/mailcert/sink.crt"
        lines.append(line)
    lines += ["", "# staging: the mail sink writes every email here (read by infra/staging/smoke.py)",
              "MAIL_OUT=./staging/state/mail"]
    if a.model_cache:
        cache = {"MODEL_CACHE": Path(a.model_cache).resolve().as_posix(), "HF_HUB_OFFLINE": "1"}
        lines = [f"{ln.split('=', 1)[0]}={cache[ln.split('=', 1)[0]]}" if ln.split("=", 1)[0] in cache else ln
                 for ln in lines]
        lines += ["", "# staging: the machine's existing model cache, mounted read-only (no downloads)",
                  "MODEL_CACHE_MODE=:ro"]
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    s3.write_text(json.dumps({"identities": [{"name": "clipforge-app",
                                              "credentials": [{"accessKey": access, "secretKey": secret}],
                                              "actions": ["Admin", "Read", "Write", "List", "Tagging"]}]}, indent=1),
                  encoding="utf-8")
    left = [ln for ln in lines if "CHANGE_ME" in ln and not ln.lstrip().startswith("#")]
    print(f"wrote {env} and {s3}" + (f"; still CHANGE_ME: {left}" if left else ""))


if __name__ == "__main__":
    main()
