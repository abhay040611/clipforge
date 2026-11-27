from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

_engine = None
_factory: sessionmaker | None = None


def configure(url: str | None = None) -> None:
    """(Re)bind the engine. Tests call this with a throwaway database URL."""
    global _engine, _factory
    if _engine is not None:
        _engine.dispose()
    _engine = create_engine(url or get_settings().sqlalchemy_url(), pool_pre_ping=True,
                            connect_args={"connect_timeout": 3})
    _factory = sessionmaker(_engine, expire_on_commit=False)


def engine():
    if _engine is None:
        configure()
    return _engine


def get_db() -> Iterator[Session]:
    if _factory is None:
        configure()
    db = _factory()
    try:
        yield db
    finally:
        db.close()
