"""ClipForge AI API."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api import account, admin, auth, billing, clips, google, jobs, projects
from app.core.config import get_settings
from app.db import session as dbs

settings = get_settings()
app = FastAPI(title="ClipForge AI API", version="0.3.0",
              docs_url=None if settings.env == "production" else "/api/docs",
              openapi_url=None if settings.env == "production" else "/api/openapi.json")

app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                   allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                   allow_headers=["Content-Type", "X-CSRF-Token"])


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Cache-Control", "no-store")
    if settings.cookie_secure:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):  # never leak stack traces or internals
    import logging
    logging.getLogger("clipforge.api").exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal error."})


for r in (auth.router, auth.me_router, google.router, projects.router, jobs.router, clips.router, account.router, billing.router, admin.router):
    app.include_router(r)


@app.get("/api/v1/health", tags=["system"])
def health():
    """Liveness + database reachability and migration revision. Never returns connection details."""
    try:
        with dbs.engine().connect() as c:
            rev = c.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
        return {"status": "ok", "database": "ok", "schema_revision": rev}
    except Exception:  # noqa: BLE001 - don't leak internals
        return JSONResponse(status_code=503, content={"status": "degraded", "database": "unreachable"})
