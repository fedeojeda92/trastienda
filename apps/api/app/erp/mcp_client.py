"""ErpPort over MCP: every ERP operation is a tool call to the company's MCP server.

One MCP session is opened per agent run (`async with McpErp.connect(...)`) and reused
for all the tool calls of that run.
"""

from collections.abc import AsyncIterator, Generator
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import date
from typing import Any

import httpx2
from mcp import Client
from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel

from app.erp.port import (
    CreatedOrder,
    ErpCustomer,
    ErpError,
    OrderLineIn,
    PriceItem,
    ProductMatch,
)


class _Bearer(httpx2.Auth):
    def __init__(self, token: str) -> None:
        self._token = token

    def auth_flow(
        self, request: httpx2.Request
    ) -> Generator[httpx2.Request, httpx2.Response, None]:
        request.headers["Authorization"] = f"Bearer {self._token}"
        yield request


class _Matches(BaseModel):
    matches: list[ProductMatch]


class _Prices(BaseModel):
    items: list[PriceItem]


class _Lookup(BaseModel):
    found: bool
    customer: ErpCustomer | None = None


class McpErp:
    def __init__(self, client: Client) -> None:
        self._client = client
        self.calls: list[str] = []  # tool names, in order: handy for traces and tests

    @classmethod
    @asynccontextmanager
    async def connect(
        cls, server: str | MCPServer, token: str | None = None, timeout: float = 15.0
    ) -> AsyncIterator["McpErp"]:
        """`server` is a URL in production, or an in-process MCPServer in tests."""
        if isinstance(server, str):
            client = Client(
                server,
                auth=_Bearer(token or ""),
                read_timeout_seconds=timeout,
                cache=None,
                # A network error fails the call (and we map it to ErpError) instead of
                # tearing down the whole session with an ExceptionGroup.
                keep_open_on_network_error=True,
            )
        else:
            client = Client(server, cache=None)

        async with AsyncExitStack() as stack:
            # Only connection problems become ErpError here; errors raised by the code
            # using the session propagate untouched.
            try:
                await stack.enter_async_context(client)
            except Exception as exc:  # refused, 401, DNS, protocol mismatch...
                raise ErpError(f"ERP unreachable: {exc}") from exc
            yield cls(client)

    async def _call(self, tool: str, args: dict[str, Any]) -> Any:
        self.calls.append(tool)
        try:
            result = await self._client.call_tool(tool, args)
        except Exception as exc:  # timeout, connection closed, MCP protocol error
            raise ErpError(f"{tool} failed: {exc}") from exc
        if result.is_error:
            detail = " ".join(getattr(c, "text", "") for c in result.content)
            raise ErpError(f"{tool} failed: {detail}")
        return result.structured_content

    async def search_products(self, query: str, limit: int = 5) -> list[ProductMatch]:
        data = await self._call("search_products", {"query": query, "limit": limit})
        return _Matches.model_validate(data).matches

    async def get_prices(self, skus: list[str], customer_id: str | None) -> list[PriceItem]:
        data = await self._call("get_prices", {"skus": skus, "customer_id": customer_id})
        return _Prices.model_validate(data).items

    async def find_customer(
        self, phone: str | None = None, email: str | None = None
    ) -> ErpCustomer | None:
        data = await self._call("find_customer", {"phone": phone, "email": email})
        return _Lookup.model_validate(data).customer

    async def create_order(
        self,
        customer_id: str,
        lines: list[OrderLineIn],
        idempotency_key: str,
        delivery_date: date | None = None,
        notes: str | None = None,
    ) -> CreatedOrder:
        data = await self._call(
            "create_order",
            {
                "customer_id": customer_id,
                "lines": [line.model_dump(mode="json") for line in lines],
                "idempotency_key": idempotency_key,
                "delivery_date": delivery_date.isoformat() if delivery_date else None,
                "notes": notes,
            },
        )
        return CreatedOrder.model_validate(data)
