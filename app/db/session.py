"""
Database session factory.

Engine is created lazily on first use so that test modules can import
app code without requiring a running PostgreSQL. The bare `postgresql://`
scheme is normalised to `postgresql+psycopg2://` to prevent SQLAlchemy 2.1+
from defaulting to the psycopg v3 driver.
"""
from __future__ import annotations
import os
from typing import Generator

from sqlalchemy import create_engine, Engine
from sqlalchemy.orm import sessionmaker, Session

_engine: Engine | None = None


def _get_engine() -> Engine:
    global _engine
    if _engine is None:
        url = os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg2://postgres:postgres@localhost:5432/pricing",
        )
        # Upgrade bare postgresql:// to explicit psycopg2 driver (SA 2.1 default is psycopg v3)
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+psycopg2://", 1)
        _engine = create_engine(
            url,
            pool_size=int(os.getenv("DB_POOL_SIZE", "10")),
            max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "5")),
            future=True,
        )
    return _engine


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency: yields a session and closes it after the request."""
    factory = sessionmaker(bind=_get_engine(), autocommit=False, autoflush=False)
    db = factory()
    try:
        yield db
    finally:
        db.close()
