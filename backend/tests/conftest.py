"""DB tests run against a throwaway database created on the compose Postgres and dropped afterwards."""
import secrets
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.core.config import get_settings

BACKEND = Path(__file__).resolve().parents[1]


def _admin_engine():
    s = get_settings()
    return create_engine(s.sqlalchemy_url(db="postgres"), isolation_level="AUTOCOMMIT")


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
    name = f"clipforge_test_{secrets.token_hex(4)}"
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
