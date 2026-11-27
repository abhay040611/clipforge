"""ClipForge AI API. Phase 2: health only. Feature routers arrive in Phase 3 (see API_DOCUMENTATION.md)."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text

from app.core.config import get_settings

app = FastAPI(title="ClipForge AI API", version="0.2.0", docs_url="/api/docs", openapi_url="/api/openapi.json")
_engine = None


def engine():
    global _engine
    if _engine is None:
        _engine = create_engine(get_settings().sqlalchemy_url(), pool_pre_ping=True,
                                connect_args={"connect_timeout": 3})
    return _engine


@app.get("/api/v1/health", tags=["system"])
def health():
    """Liveness + database reachability and migration revision. Never returns connection details."""
    try:
        with engine().connect() as c:
            rev = c.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
        return {"status": "ok", "database": "ok", "schema_revision": rev}
    except Exception:  # noqa: BLE001 - don't leak internals
        return JSONResponse(status_code=503, content={"status": "degraded", "database": "unreachable"})
