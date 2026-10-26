"""Async SQLAlchemy engine/session management.

Serverless friendly: uses NullPool for Postgres (Neon's pooler does the
pooling) and disables server-side prepared statements so it also works behind
PgBouncer in transaction mode.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from app.config import get_settings


class Base(DeclarativeBase):
    pass


_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None
_initialised = False


def get_engine() -> AsyncEngine:
    global _engine, _sessionmaker
    if _engine is None:
        settings = get_settings()
        url = settings.sqlalchemy_url
        kwargs: dict = {"future": True}
        if url.startswith("postgresql"):
            kwargs["poolclass"] = NullPool
            kwargs["connect_args"] = {"prepare_threshold": None}
        _engine = create_async_engine(url, **kwargs)
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert _sessionmaker is not None
    return _sessionmaker


async def init_db() -> None:
    """Create tables if they do not exist (idempotent, cheap on cold start)."""
    global _initialised
    if _initialised:
        return
    from app.db import models  # noqa: F401  (register models)

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    _initialised = True


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    await init_db()
    session = get_sessionmaker()()
    try:
        yield session
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


async def get_session() -> AsyncIterator[AsyncSession]:
    async with session_scope() as s:
        yield s


async def reset_engine_for_tests() -> None:
    global _engine, _sessionmaker, _initialised
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None
    _initialised = False
