"""HTTP entry point: one MCP endpoint per company, each behind its own bearer token.

    /suministros-bahia/mcp   -> ERP of Suministros Bahía
    /climasur/mcp            -> ERP of ClimaSur

In real life each company has its own ERP somewhere else; here one process plays all
of them so the demo runs anywhere. The platform only knows each tenant's URL + token.
"""

import contextlib
import hmac
import os
from collections.abc import AsyncIterator

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.types import ASGIApp, Receive, Scope, Send

from erp_mcp.server import build_server
from erp_mcp.store import ErpStore
from erp_mcp.ui import render


class BearerTokenGuard:
    """Rejects any request without the company's token (constant-time comparison)."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            given = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(given, self.expected):
                response = JSONResponse({"error": "unauthorized"}, status_code=401)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def parse_tokens(raw: str) -> dict[str, str]:
    """'slug-a:token-a,slug-b:token-b' -> {'slug-a': 'token-a', 'slug-b': 'token-b'}."""
    tokens: dict[str, str] = {}
    for pair in raw.split(","):
        if pair.strip():
            slug, _, token = pair.strip().partition(":")
            if not token:
                raise ValueError(f"ERP_TOKENS entry without token: {slug!r}")
            tokens[slug] = token
    return tokens


DEFAULT_ALLOWED_HOSTS = "127.0.0.1:*,localhost:*"


def create_app(tokens: dict[str, str], allowed_hosts: list[str] | None = None) -> Starlette:
    """`allowed_hosts`: Host headers accepted (DNS-rebinding protection), e.g. 'erp:*'."""
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts or DEFAULT_ALLOWED_HOSTS.split(","),
    )
    stores = {slug: ErpStore.load(slug) for slug in tokens}
    servers: dict[str, MCPServer] = {slug: build_server(slug, st) for slug, st in stores.items()}

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        async with contextlib.AsyncExitStack() as stack:
            for server in servers.values():
                await stack.enter_async_context(server.session_manager.run())
            yield

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "tenants": sorted(servers)})

    async def ui_home(_: Request) -> Response:
        return RedirectResponse(f"/ui/{next(iter(stores))}")

    async def ui_company(request: Request) -> Response:
        slug = request.path_params["slug"]
        if slug not in stores:
            return HTMLResponse("Empresa no encontrada", status_code=404)
        return HTMLResponse(render(slug, stores))

    routes: list[Route | Mount] = [
        Route("/health", health),
        # Demo screen of the ERP itself (read-only, local only: not behind the tunnel).
        Route("/ui", ui_home),
        Route("/ui/{slug}", ui_company),
    ]
    for slug, server in servers.items():
        mcp_app = server.streamable_http_app(
            stateless_http=True, json_response=True, transport_security=security
        )
        routes.append(Mount(f"/{slug}", app=BearerTokenGuard(mcp_app, tokens[slug])))

    return Starlette(routes=routes, lifespan=lifespan)


def main() -> None:
    tokens = parse_tokens(os.environ.get("ERP_TOKENS", ""))
    if not tokens:
        raise SystemExit("Set ERP_TOKENS, e.g. 'suministros-bahia:secret1,climasur:secret2'")
    hosts = os.environ.get("ERP_ALLOWED_HOSTS", DEFAULT_ALLOWED_HOSTS)
    uvicorn.run(
        create_app(tokens, [h.strip() for h in hosts.split(",") if h.strip()]),
        host=os.environ.get("ERP_HOST", "127.0.0.1"),
        port=int(os.environ.get("ERP_PORT", "8100")),
    )


if __name__ == "__main__":
    main()
