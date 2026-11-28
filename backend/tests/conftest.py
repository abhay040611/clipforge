"""Tests run against real services from infra/docker-compose.yml, isolated per run:
- a throwaway Postgres database (created, migrated, dropped)
- a throwaway S3 bucket (created, emptied, deleted)
- a unique Redis key prefix for rate limits
- emails captured in memory
"""
import os
import secrets

RUN = secrets.token_hex(4)
import tempfile  # noqa: E402

os.environ.update({"ENV": "test", "MAIL_BACKEND": "memory", "RATE_LIMIT_PREFIX": f"cf:test:{RUN}:",
                   "QUEUE_MODE": "manual", "BROKER_DB": "3", "LLM_PROVIDER": "none",
                   "WORKER_SCRATCH": os.path.join(tempfile.gettempdir(), f"clipforge-test-{RUN}"),
                   "S3_BUCKET": f"clipforge-test-{RUN}", "GOOGLE_CLIENT_ID": "test-client.apps.googleusercontent.com",
                   "GOOGLE_CLIENT_SECRET": "test-secret"})

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.core.config import get_settings  # noqa: E402

get_settings.cache_clear()
BACKEND = Path(__file__).resolve().parents[1]


def _admin_engine():
    return create_engine(get_settings().sqlalchemy_url(db="postgres"), isolation_level="AUTOCOMMIT")


def alembic_cfg(url: str) -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    cfg.attributes["url"] = url
    return cfg


@pytest.fixture(scope="session")
def db_url():
    s = get_settings()
    if not s.postgres_password.get_secret_value():
        pytest.skip("no Postgres configured (infra/.env)")
    name = f"clipforge_test_{RUN}"
    admin = _admin_engine()
    try:
        with admin.connect() as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Postgres not reachable: {e.__class__.__name__}")
    yield s.sqlalchemy_url(db=name)
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture(scope="session")
def migrated(db_url):
    command.upgrade(alembic_cfg(db_url), "head")
    return db_url


@pytest.fixture()
def conn(migrated):
    """A connection inside a transaction that is rolled back after each test."""
    eng = create_engine(migrated)
    with eng.connect() as c:
        tx = c.begin()
        yield c
        tx.rollback()
    eng.dispose()


@pytest.fixture(scope="session")
def bucket():
    from app.services import storage
    storage.ensure_bucket()
    yield get_settings().s3_bucket
    storage.delete_prefix("")
    storage.s3().delete_bucket(Bucket=get_settings().s3_bucket)


@pytest.fixture()
def api(migrated, bucket):
    """FastAPI app bound to the test DB; all tables emptied after each test; Redis test keys removed."""
    from app.core import ratelimit
    from app.db import session as dbs
    from app.db.models import Base
    from app.services import mail
    dbs.configure(migrated)
    mail.OUTBOX.clear()
    yield
    tables = ", ".join(f'"{t}"' for t in Base.metadata.tables)
    eng = create_engine(migrated)
    with eng.begin() as c:
        c.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    eng.dispose()
    r = ratelimit.client()
    for k in r.scan_iter(f"{get_settings().rate_limit_prefix}*"):
        r.delete(k)
    from app.services import storage
    storage.delete_prefix("users/")
