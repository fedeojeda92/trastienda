"""The platform's shared dependencies, built once and injected everywhere.

Tests replace pieces (a scripted LLM, an in-memory ERP) without touching the code
under test: that is the point of passing them in instead of importing globals.
"""

import os
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

from app.channels.whatsapp import SeenMessages, WhatsAppClient
from app.config import get_settings
from app.erp.mcp_client import McpErp
from app.erp.port import ErpError, ErpPort
from app.llm.base import LLMProvider
from app.llm.factory import build_gateway
from app.observability.tracing import Tracer, get_tracer
from app.tenants.config import TenantConfig

ErpConnector = Callable[[TenantConfig], AbstractAsyncContextManager[ErpPort]]
MADRID = ZoneInfo("Europe/Madrid")


@asynccontextmanager
async def mcp_erp_connector(config: TenantConfig) -> AsyncIterator[ErpPort]:
    """Connect to the tenant's ERP over MCP, with the token from the environment."""
    token = os.environ.get(config.erp.token_env)
    if not token:
        raise ErpError(f"Missing ERP token: set {config.erp.token_env}")
    url = config.erp.mcp_url.replace("{ERP_BASE_URL}", get_settings().erp_base_url)
    async with McpErp.connect(url, token) as erp:
        yield erp


def whatsapp_from_env(config: TenantConfig) -> WhatsAppClient | None:
    """The company's WhatsApp client, or None if it has no WhatsApp configured."""
    wa = config.whatsapp
    token = os.environ.get(wa.token_env) if wa else None
    if wa is None or not token:
        return None
    return WhatsAppClient(token, wa.phone_number_id, get_settings().whatsapp_graph_url)


def today_in_spain() -> date:
    """'Mañana' means tomorrow in Spain, not in the server's timezone."""
    return datetime.now(MADRID).date()


@dataclass
class Platform:
    llm: LLMProvider
    tracer: Tracer
    erp: ErpConnector = mcp_erp_connector
    today: Callable[[], date] = field(default=today_in_spain)
    whatsapp: Callable[[TenantConfig], WhatsAppClient | None] = whatsapp_from_env
    seen_whatsapp: SeenMessages = field(default_factory=SeenMessages)


@lru_cache
def get_platform() -> Platform:
    return Platform(llm=build_gateway(get_settings()), tracer=get_tracer())
