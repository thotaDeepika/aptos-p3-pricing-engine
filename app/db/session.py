"""
Database session factory.

Engine and sessionmaker are created lazily on first use (so tests that
override get_db via dependency_overrides never trigger a real connection),
but are cached as module-level singletons after that so the connection pool
is shared across all requests in a worker, not re-created on every request.
"""
from __future__ import annotations
import os
from typing import Generator

from sqlalchemy import create_engine, Engine
from sqlalchemy.orm import sessionmaker, Session, Session as _Session

_engine: Engine | None = None
_SessionLocal: sessionmaker | None = None  # type: ignore[type-arg]


def _get_session_factory() -> sessionmaker:  # type: ignore[type-arg]
    global _engine, _SessionLocal
    if _SessionLocal is None:
        url = os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg2://postgres:postgres@localhost:5432/pricing",
        )
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+psycopg2://", 1)
        _engine = create_engine(
            url,
            pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
            max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "2")),
            pool_pre_ping=True,
            future=True,
        )
        _SessionLocal = sessionmaker(bind=_engine, autocommit=False, autoflush=False)
    return _SessionLocal


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency: yields a session and closes it after the request."""
    db = _get_session_factory()()
    try:
        yield db
    finally:
        db.close()
