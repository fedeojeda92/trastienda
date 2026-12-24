import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.middleware.sessions import SessionMiddleware

from app import __version__
from app.config import Settings, get_settings
from app.db.session import get_engine
from app.observability.tracing import get_tracer
from app.routes.backoffice import router as backoffice_router
from app.routes.channels import router as channels_router
from app.web.routes import router as panel_router

settings = get_settings()
logging.basicConfig(
    level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
)

if settings.is_production and settings.session_secret.get_secret_value() == "dev-only-change-me":
    raise RuntimeError("SESSION_SECRET must be set to a long random value outside local")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    get_tracer().flush()  # send pending traces before the process exits
    await get_engine().dispose()


app = FastAPI(
    title="Trastienda",
    version=__version__,
    description="Agentes de IA para el back office de pymes: pedidos, atención y cobros.",
    lifespan=lifespan,
)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret.get_secret_value(),
    session_cookie="trastienda_session",
    same_site="lax",
    https_only=settings.is_production,
    max_age=8 * 3600,
)
app.include_router(channels_router)
app.include_router(backoffice_router)
app.include_router(panel_router)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "web" / "static"), name="static")

SettingsDep = Annotated[Settings, Depends(get_settings)]


@app.middleware("http")
async def request_context(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse("/panel")


@app.get("/health", tags=["ops"])
def health(settings: SettingsDep) -> dict[str, str]:
    """Liveness: the process is up."""
    return {"status": "ok", "env": settings.app_env, "version": __version__}


@app.get("/ready", tags=["ops"])
async def ready() -> Response:
    """Readiness: dependencies reachable. Load balancers route traffic only when this is 200."""
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        return JSONResponse({"status": "unavailable", "db": str(exc)[:200]}, status_code=503)
    return JSONResponse({"status": "ready"})
