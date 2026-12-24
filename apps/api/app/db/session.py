"""Database sessions with tenant isolation enforced by Postgres itself.

Two kinds of session:

- tenant_session(tenant_id): switches to the restricted `trastienda_app` role and sets
  `app.tenant_id` for the transaction. Row Level Security policies then filter every
  query, so a bug in our code (a forgotten WHERE tenant_id = ...) cannot leak another
  company's data. This is the session agents and API endpoints use.
- system_session(): the owner role, without RLS. Only for things that are cross-tenant
  by nature: resolving a tenant by slug, login by email, migrations and seeding.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import get_settings

APP_ROLE = "trastienda_app"


@lru_cache
def get_engine() -> AsyncEngine:
    return create_async_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        # Server-side prepared statements break behind transaction poolers (PgBouncer, Neon).
        connect_args={"prepare_threshold": None},
    )


@lru_cache
def _sessions() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


@asynccontextmanager
async def system_session() -> AsyncIterator[AsyncSession]:
    async with _sessions()() as session, session.begin():
        yield session


@asynccontextmanager
async def tenant_session(tenant_id: uuid.UUID) -> AsyncIterator[AsyncSession]:
    async with _sessions()() as session, session.begin():
        # SET LOCAL / is_local=true: both reset when the transaction ends,
        # so a pooled connection never carries one tenant's context into another request.
        await session.execute(text(f"SET LOCAL ROLE {APP_ROLE}"))
        await session.execute(
            text("SELECT set_config('app.tenant_id', :tid, true)"),
            {"tid": str(tenant_id)},
        )
        yield session
