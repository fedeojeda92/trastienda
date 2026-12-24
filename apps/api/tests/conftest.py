import json
from collections.abc import AsyncIterator, Sequence
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from erp_mcp.server import build_server
from erp_mcp.store import ErpStore

from app.agents.llm import MeteredLLM
from app.erp.mcp_client import McpErp
from app.llm.fake import FakeProvider
from app.observability.tracing import Tracer
from app.tenants.config import ErpConnection, OrderRules, TenantConfig

TODAY = date(2026, 12, 23)  # a Wednesday
KNOWN_PHONE = "+34600111222"  # Construcciones Pérez Ruiz, 8% discount


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def bahia_config() -> TenantConfig:
    return TenantConfig(
        business_description="almacén de materiales de construcción en Cádiz",
        erp=ErpConnection(mcp_url="memory://", token_env="UNUSED"),
        orders=OrderRules(auto_confirm_max_eur=Decimal("300")),
    )


@pytest.fixture
def bahia_store() -> ErpStore:
    return ErpStore.load("suministros-bahia")


@pytest.fixture
async def erp(bahia_store: ErpStore) -> AsyncIterator[McpErp]:
    async with McpErp.connect(build_server("suministros-bahia", bahia_store)) as client:
        yield client


@pytest.fixture
def tracer() -> Tracer:
    return Tracer(None)


def extraction(
    lines: Sequence[tuple[str, str, int | str]],
    *,
    request_type: str = "order",
    is_order: bool = True,
    **extra: Any,
) -> str:
    """JSON the fake LLM returns for the extraction step."""
    return json.dumps(
        {
            "is_order": is_order,
            "request_type": request_type,
            "lines": [
                {"description": d, "search_query": q, "quantity": str(n)} for d, q, n in lines
            ],
            **extra,
        }
    )


def scripted_llm(*responses: str, tracer: Tracer | None = None) -> MeteredLLM:
    return MeteredLLM(FakeProvider(list(responses)), tracer or Tracer(None))
