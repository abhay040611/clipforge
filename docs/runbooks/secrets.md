# Runbook: secrets and rotation

All secrets live in `infra/prod/prod.env` and `infra/prod/s3.json` on the server (git-ignored; keep a copy in your
password manager). They reach containers as environment variables; the app never logs them.
`C` = `docker compose -f infra/compose.prod.yml --env-file infra/prod/prod.env`

| Secret | Rotate how | Effect |
|---|---|---|
| `POSTGRES_PASSWORD` | `C exec postgres psql -U clipforge -c "ALTER USER clipforge PASSWORD '<new>'"`, update prod.env, `C up -d` | brief API restart |
| `REDIS_PASSWORD` | update prod.env, `C up -d` (redis restarts with the new password) | queued Celery messages survive (append-only file) |
| `S3_ACCESS_KEY` / `S3_SECRET_KEY` | add the new key to `s3.json` next to the old one, `C restart objectstore`, update prod.env, `C up -d`, then remove the old key | presigned URLs issued with the old key stop working (15 min lifetime) |
| `RAZORPAY_*`, `STRIPE_*` | create the new key / webhook secret in the provider dashboard, update prod.env, `C up -d api`, then revoke the old one | webhooks signed with the old secret are refused until it is updated |
| `ANTHROPIC_API_KEY` | new key in the console, update, `C up -d worker-gpu worker-cpu` | moments fall back to the heuristic if the key is missing |
| `GOOGLE_CLIENT_SECRET` | new secret in Google Cloud, update, `C up -d api` | — |
| `SMTP_PASSWORD` | provider dashboard, update, `C up -d` | — |
| `GRAFANA_ADMIN_PASSWORD` | `C exec grafana grafana cli admin reset-admin-password <new>`, update prod.env | — |
| `SENTRY_DSN`, `METRICS_TOKEN` | update, `C up -d` | — |
| User sessions | all users: `C exec postgres psql -U clipforge -c "update sessions set revoked_at = now() where revoked_at is null"` | everyone signs in again |

After a suspected leak: rotate the secret, check the audit log (Admin → audit) and the provider's logs for its use.
