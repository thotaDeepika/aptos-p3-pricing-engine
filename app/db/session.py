"""Database session factory. DATABASE_URL read from environment."""
from __future__ import annotations
import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

_DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/pricing")

_engine = create_engine(
    _DATABASE_URL,
    pool_size=int(os.getenv("DB_POOL_SIZE", "10")),
    max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "5")),
    future=True,
)

SessionLocal: sessionmaker[Session] = sessionmaker(
    bind=_engine, autocommit=False, autoflush=False,
)


def get_db():
    """FastAPI dependency: yields a session and closes it when the request finishes."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
