"""Integration fixtures: a real Postgres (separate test database), the real app, the
real ERP over MCP in memory, and a scripted LLM. Needs `make up`."""

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from erp_mcp.server import build_server
from erp_mcp.store import ErpStore
from sqlalchemy import text

from app.config import get_settings
from app.db import session as db_session
from app.erp.mcp_client import McpErp
from app.erp.port import ErpPort
from app.llm.fake import FakeProvider
from app.observability.tracing import Tracer
from app.services.platform import Platform, get_platform
from app.tenants.config import TenantConfig
from tests.conftest import TODAY

pytestmark = pytest.mark.db

PASSWORD = "test-password"
KEYS = {"suministros-bahia": "key-bahia", "climasur": "key-climasur"}


def _test_url() -> str:
    base = os.environ.get("DATABASE_URL", "postgresql+psycopg://postgres:localdev@localhost:5432/x")
    return base.rsplit("/", 1)[0] + "/trastienda_test"


@pytest.fixture(scope="session", autouse=True)
def test_database() -> None:
    url = _test_url()
    admin = url.replace("postgresql+psycopg", "postgresql").rsplit("/", 1)[0] + "/postgres"
    try:
        with psycopg.connect(admin, autocommit=True) as conn:
            exists = conn.execute("SELECT 1 FROM pg_database WHERE datname='trastienda_test'")
            if exists.fetchone() is None:
                conn.execute("CREATE DATABASE trastienda_test")
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres not available ({exc}); run `make up`")
    os.environ["DATABASE_URL"] = url
    get_settings.cache_clear()
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")


@pytest.fixture(autouse=True)
async def clean_db() -> AsyncIterator[None]:
    db_session.get_engine.cache_clear()
    db_session._sessions.cache_clear()
    async with db_session.system_session() as s:
        await s.execute(text("TRUNCATE tenants CASCADE"))
    os.environ["DEMO_PASSWORD"] = PASSWORD
    os.environ["DEMO_CHANNEL_KEY_SUMINISTROS_BAHIA"] = KEYS["suministros-bahia"]
    os.environ["DEMO_CHANNEL_KEY_CLIMASUR"] = KEYS["climasur"]
    from app.seed import seed

    await seed()
    yield
    await db_session.get_engine().dispose()


class FakePlatform:
    """Scripted LLM + one in-memory ERP per company, behind the real MCP protocol."""

    def __init__(self) -> None:
        self.stores = {slug: ErpStore.load(slug) for slug in KEYS}
        self.servers = {slug: build_server(slug, st) for slug, st in self.stores.items()}
        self.llm = FakeProvider(["(no script)"])

    def script(self, *responses: str) -> None:
        self.llm = FakeProvider(list(responses))
        self.platform.llm = self.llm

    @asynccontextmanager
    async def _erp(self, config: TenantConfig) -> AsyncIterator[ErpPort]:
        slug = config.erp.mcp_url.split("/")[-2]
        async with McpErp.connect(self.servers[slug]) as erp:
            yield erp

    @property
    def platform(self) -> Platform:
        if not hasattr(self, "_platform"):
            self._platform = Platform(
                llm=self.llm, tracer=Tracer(None), erp=self._erp, today=lambda: TODAY
            )
        return self._platform


@pytest.fixture
def fake() -> FakePlatform:
    return FakePlatform()


@pytest.fixture
async def http(fake: FakePlatform) -> AsyncIterator[httpx.AsyncClient]:
    from app.main import app

    app.dependency_overrides[get_platform] = lambda: fake.platform
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    app.dependency_overrides.clear()


async def login(http: httpx.AsyncClient, email: str) -> None:
    r = await http.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text


async def tenant_id(slug: str) -> uuid.UUID:
    from app.tenants.service import get_tenant_by_slug

    t = await get_tenant_by_slug(slug)
    assert t is not None
    return t.id
