"""Monitoring (Phase 12): Prometheus metrics and Sentry-compatible error reporting.

Metrics (GET /metrics on the API, scraped by Prometheus on the internal network; the proxy never exposes it and
METRICS_TOKEN, when set, is required as a bearer token):
  clipforge_http_requests_total{method,route,status}   request count, by route TEMPLATE (never raw ids)
  clipforge_http_request_seconds{method,route}         latency histogram
  clipforge_jobs{kind,status}                          jobs per state (read from the database at scrape time)
  clipforge_jobs_stuck                                 queued > 60 min or running with no event for 30 min
  clipforge_queue_length{queue}                        Celery broker queue lengths
  clipforge_webhooks_unprocessed                       payment webhooks received but not processed
  clipforge_job_seconds{kind}                          duration of jobs finished in the last hour (summary)

Errors: SENTRY_DSN (any Sentry-protocol server: Sentry, GlitchTip, self-hosted) enables reporting from the API and the
workers. No personal data is sent: user info, cookies, bodies, query strings, frame variables and all but two
headers are not collected, and a scrubber removes them again before sending.
"""
from __future__ import annotations

import time

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily, SummaryMetricFamily

REGISTRY = CollectorRegistry()
REQUESTS = Counter("clipforge_http_requests_total", "HTTP requests", ["method", "route", "status"], registry=REGISTRY)
LATENCY = Histogram("clipforge_http_request_seconds", "HTTP request latency", ["method", "route"], registry=REGISTRY,
                    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10))


class DBCollector:
    """Job/queue state read at scrape time, so it is always the truth in Postgres/Redis (no counters to drift)."""

    def collect(self):
        from sqlalchemy import func, select, text

        from app.db import session as dbs
        from app.db.models import Job, PaymentEvent
        jobs = GaugeMetricFamily("clipforge_jobs", "Jobs by kind and status", labels=["kind", "status"])
        stuck = GaugeMetricFamily("clipforge_jobs_stuck", "Jobs that look stuck (see the reaper)")
        hooks = GaugeMetricFamily("clipforge_webhooks_unprocessed", "Payment webhooks not processed")
        dur = SummaryMetricFamily("clipforge_job_seconds", "Duration of jobs finished in the last hour", labels=["kind"])
        queues = GaugeMetricFamily("clipforge_queue_length", "Broker queue length", labels=["queue"])
        up = GaugeMetricFamily("clipforge_dependency_up", "1 if the dependency answered the scrape", labels=["name"])
        try:
            dbs.engine()
            with dbs._factory() as db:
                for kind, status, n in db.execute(select(Job.kind, Job.status, func.count()).group_by(Job.kind, Job.status)):
                    jobs.add_metric([kind, status], n)
                stuck.add_metric([], db.scalar(text(
                    "SELECT count(*) FROM jobs j WHERE (j.status = 'queued' AND j.created_at < now() - interval '60 min')"
                    " OR (j.status = 'running' AND coalesce((SELECT max(e.created_at) FROM job_events e"
                    " WHERE e.job_id = j.id), j.started_at) < now() - interval '30 min')")) or 0)
                hooks.add_metric([], db.scalar(select(func.count()).select_from(PaymentEvent)
                                               .where(PaymentEvent.processed_at.is_(None))) or 0)
                for kind, n, total in db.execute(text(
                        "SELECT kind, count(*), coalesce(sum(extract(epoch from finished_at - started_at)), 0) FROM jobs"
                        " WHERE finished_at > now() - interval '1 hour' AND started_at IS NOT NULL GROUP BY kind")):
                    dur.add_metric([kind], count_value=n, sum_value=float(total))
            up.add_metric(["database"], 1)
        except Exception:  # noqa: BLE001 - a scrape never fails; the dependency gauge says what is down
            up.add_metric(["database"], 0)
        try:
            import redis

            from app.core.config import get_settings
            s = get_settings()
            r = redis.Redis(host=s.redis_host, port=s.redis_port, password=s.redis_password.get_secret_value() or None,
                            db=s.broker_db, socket_timeout=2)
            for q in ("gpu", "cpu"):
                queues.add_metric([q], r.llen(q))
            up.add_metric(["redis"], 1)
        except Exception:  # noqa: BLE001
            up.add_metric(["redis"], 0)
        yield from (jobs, stuck, hooks, dur, queues, up)


REGISTRY.register(DBCollector())


def route_of(request) -> str:
    r = request.scope.get("route")
    return getattr(r, "path", None) or "unmatched"  # template like /api/v1/jobs/{job_id}: ids never become labels


async def middleware(request, call_next):
    t0 = time.perf_counter()
    status = 500
    try:
        resp = await call_next(request)
        status = resp.status_code
        return resp
    finally:
        route = route_of(request)
        if route != "/metrics":
            REQUESTS.labels(request.method, route, str(status)).inc()
            LATENCY.labels(request.method, route).observe(time.perf_counter() - t0)


def metrics_response(request):
    from fastapi import HTTPException
    from fastapi.responses import Response

    from app.core.config import get_settings
    token = get_settings().metrics_token.get_secret_value()
    if token:
        from app.core.security import same
        got = request.headers.get("authorization", "")
        if not same(got, f"Bearer {token}"):
            raise HTTPException(401, "Not allowed.")
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


def _scrub(event, hint):
    req = event.get("request") or {}
    for k in ("cookies", "data", "env"):
        req.pop(k, None)
    hdrs = req.get("headers") or {}
    for h in list(hdrs):
        if h.lower() in ("cookie", "authorization", "x-csrf-token", "x-razorpay-signature", "stripe-signature"):
            hdrs[h] = "[removed]"
    if "query_string" in req:
        req["query_string"] = "[removed]"  # reset/verify tokens can travel in links
    event.pop("user", None)
    return event


def init_errors(component: str) -> bool:
    from app.core.config import get_settings
    s = get_settings()
    dsn = s.sentry_dsn.get_secret_value()
    if not dsn:
        return False
    import logging

    import sentry_sdk
    if not dsn.startswith(("http://", "https://")):  # a typo in prod.env must not take the API down
        logging.getLogger("clipforge").error("SENTRY_DSN is not a valid DSN; error reporting is OFF")
        return False
    off = {"mode": "off"}
    sentry_sdk.init(dsn=dsn, environment=s.env, release=s.release or None, traces_sample_rate=None,
                    before_send=_scrub, server_name=component,
                    # sentry-sdk 3: collect nothing personal. Frame variables are off too: locals hold emails/tokens.
                    data_collection={"user_info": False, "cookies": off, "http_bodies": [], "url_query_params": off,
                                     "http_headers": {"request": {"mode": "allowlist",
                                                                  "terms": ["user-agent", "content-type"]}},
                                     "stack_frame_variables": False, "database_query_data": False})
    return True
