# Runbook: incidents

`C` = `docker compose -f infra/compose.prod.yml --env-file infra/prod/prod.env`. Dashboards: Grafana (SSH tunnel to
`127.0.0.1:3001`), Prometheus alerts (`127.0.0.1:9090/alerts`), Admin → Overview / Problems in the app.
First look for any incident: `C ps` (what is unhealthy), `C logs --since 30m <service>`.

## api-down
`ApiDown`. `C ps api`; `C logs --since 15m api`. Health check failing because the database is down → see *database*.
Crash loop after an upgrade → roll back (`deploy.md`). `C restart api` for a hung process.

## database
`DatabaseUnreachable`. `C ps postgres`, `C logs postgres`. Disk full is the usual cause: `df -h`, then free space
(old backups in the `backups` volume, Docker images: `docker image prune`). Never delete files in the Postgres volume.

## redis
`RedisUnreachable`. Logins and uploads return 503 on purpose (rate limits fail closed). `C restart redis`. Queued
work is not lost: job rows are in Postgres; the reaper fails jobs whose queue message was lost and returns credits.

## errors
`HighErrorRate` (5xx > 5%). Sentry/GlitchTip (if `SENTRY_DSN` is set) groups the exceptions; otherwise
`C logs --since 15m api | grep -i error`. A single route? Turn the feature off with a switch (Admin → Overview).

## backlog
`QueueBacklog`. Workers up? Admin → Overview → Workers. GPU queue: `C logs worker-gpu`, `nvidia-smi`. Render queue:
raise `RENDER_CONCURRENCY` (measured best 2 per GPU) or add a render machine with the same compose file
(only `worker-cpu`, pointing at the same database/redis/storage).

## stuck-jobs
`StuckJobs`. The reaper (beat, every 15 min) fails them and returns credits; if the alert stays, beat is down:
`C ps beat`, `C restart beat`, or Admin → Problems → "Stop stuck jobs".

## job-failures
`JobFailures`. Admin → Problems lists each failed job's error code. `transient` (storage/network) retries itself;
`engine`/`render` errors: reproduce with the job's source in staging. GPU errors (CUDA, out of memory): `nvidia-smi`,
`C restart worker-gpu`. NVENC busy falls back to CPU encoding by itself.

## webhooks
`WebhooksNotProcessed` — customers may have paid without getting credits. Admin → Problems → events
(`billing.webhook_failed` shows the reason). Fix the cause, then re-deliver the events from the provider's dashboard:
processing is idempotent (a payment credits once). Never add credits by hand for a payment that will be re-delivered.

## slow
`SlowRequests` (p95 > 2 s). Grafana → "Slowest routes". Database slow? `C exec postgres psql -U clipforge -c "select
pid, now()-query_start, query from pg_stat_activity where state <> 'idle' order by 2 desc limit 5"`.

## security
Suspected account compromise: Admin → Users → suspend (signs out everywhere). Leaked secret: `secrets.md`.
Abuse/heavy usage: Admin → Jobs; pause sign-ups/uploads with the switches while investigating.
