"""The staff panel: server-rendered HTML (Jinja) with HTMX for partial updates.

Same session and same tenant-scoped database access as the JSON API: the panel is
just another way to use the same services, not a second backend.
"""

import uuid
from dataclasses import dataclass
from decimal import Decimal
from html import escape
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on

from app.channels.base import AttachmentError, Channel, InboundAttachment, InboundMessage
from app.config import Settings, get_settings
from app.db.models import AgentRun, Approval, ChatMessage, Conversation, User
from app.db.session import tenant_session
from app.security.auth import CurrentUser, authenticate, current_user
from app.services import approvals as approval_service
from app.services.inbox import handle_inbound
from app.services.metrics import compute_metrics
from app.services.platform import Platform, get_platform
from app.tenants.service import get_tenant
from app.web import labels

router = APIRouter(prefix="/panel", include_in_schema=False)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
labels.register(templates.env)


async def panel_user(request: Request) -> CurrentUser | None:
    """The logged-in user, or None (pages then redirect to the login)."""
    try:
        return await current_user(request)
    except HTTPException:
        return None


def to_login() -> RedirectResponse:
    return RedirectResponse("/panel/login", status_code=303)


async def pending_count(cu: CurrentUser) -> int:
    async with tenant_session(cu.tenant.id) as s:
        n = await s.scalar(
            select(func.count()).select_from(Approval).where(Approval.status == "pending")
        )
    return n or 0


async def page(request: Request, cu: CurrentUser, name: str, active: str, **ctx: Any) -> Response:
    context = {"cu": cu, "active": active, "pending_count": await pending_count(cu), **ctx}
    return templates.TemplateResponse(request, name, context)


# --- login ------------------------------------------------------------------


@router.get("/login", response_class=HTMLResponse)
async def login_form(request: Request) -> Response:
    return templates.TemplateResponse(request, "login.html", {})


@router.post("/login", response_class=HTMLResponse)
async def login(
    request: Request, email: Annotated[str, Form()], password: Annotated[str, Form()]
) -> Response:
    user = await authenticate(email, password)
    if user is None or (tenant := await get_tenant(user.tenant_id)) is None:
        ctx = {"error": "Email o contraseña incorrectos", "email": email}
        return templates.TemplateResponse(request, "login.html", ctx, status_code=401)
    request.session.clear()  # new session id on login: no session fixation
    request.session.update({"user_id": str(user.id), "tenant_id": str(tenant.id)})
    return RedirectResponse("/panel", status_code=303)


@router.post("/logout")
async def logout(request: Request) -> Response:
    request.session.clear()
    return to_login()


# --- pages ------------------------------------------------------------------


@router.get("", response_class=HTMLResponse)
async def inicio(request: Request) -> Response:
    cu = await panel_user(request)
    if cu is None:
        return to_login()
    return await page(request, cu, "inicio.html", "inicio")


# --- simulador de WhatsApp ----------------------------------------------------

# Demo customers per company (their phones exist in each simulated ERP), plus one
# unknown number to show the "new customer" path.
DEMO_CONTACTS: dict[str, list[dict[str, str]]] = {
    "suministros-bahia": [
        {"phone": "+34600111222", "label": "Construcciones Pérez Ruiz (8% dto.)"},
        {"phone": "+34600333444", "label": "Reformas Atlántico (5% dto.)"},
        {"phone": "+34600555666", "label": "Juan Moreno (particular)"},
        {"phone": "+34699000111", "label": "Número desconocido"},
    ],
    "climasur": [
        {"phone": "+34611222333", "label": "Hostal La Caleta (10% dto.)"},
        {"phone": "+34611444555", "label": "María López (particular)"},
        {"phone": "+34699000222", "label": "Número desconocido"},
    ],
}
SIM_CHANNEL: Channel = "whatsapp"


def _contacts(cu: CurrentUser) -> list[dict[str, str]]:
    return DEMO_CONTACTS.get(cu.tenant.slug, [])


async def _thread(cu: CurrentUser, contact: str) -> tuple[list[ChatMessage], AgentRun | None]:
    async with tenant_session(cu.tenant.id) as s:
        conv = await s.scalar(
            select(Conversation).where(
                Conversation.channel == SIM_CHANNEL, Conversation.contact == contact
            )
        )
        if conv is None:
            return [], None
        messages = list(
            await s.scalars(
                select(ChatMessage)
                .where(ChatMessage.conversation_id == conv.id)
                .order_by(ChatMessage.created_at)
            )
        )
        last_run = await s.scalar(
            select(AgentRun)
            .where(AgentRun.conversation_id == conv.id)
            .order_by(AgentRun.created_at.desc())
            .limit(1)
        )
        return messages, last_run


@router.get("/simulador", response_class=HTMLResponse)
async def simulador(request: Request, contact: str | None = None) -> Response:
    cu = await panel_user(request)
    if cu is None:
        return to_login()
    contacts = _contacts(cu)
    chosen = next((c for c in contacts if c["phone"] == contact), contacts[0])
    messages, run = await _thread(cu, chosen["phone"])
    return await page(
        request,
        cu,
        "simulador.html",
        "simulador",
        contacts=contacts,
        contact=chosen["phone"],
        contact_label=chosen["label"],
        messages=messages,
        run=run,
        oob=False,
    )


@router.post("/simulador/enviar", response_class=HTMLResponse)
async def simulador_enviar(
    request: Request,
    platform: Annotated[Platform, Depends(get_platform)],
    settings: Annotated[Settings, Depends(get_settings)],
    contact: Annotated[str, Form()],
    text: Annotated[str, Form()] = "",
    file: UploadFile | None = None,
) -> Response:
    cu = await panel_user(request)
    if cu is None:
        return HTMLResponse("", status_code=401, headers={"HX-Redirect": "/panel/login"})
    if contact not in {c["phone"] for c in _contacts(cu)}:
        return HTMLResponse("Contacto no válido", status_code=422)

    attachments: tuple[InboundAttachment, ...] = ()
    try:
        if file is not None and file.filename:
            data = await file.read(settings.max_attachment_bytes + 1)
            attachments = (
                InboundAttachment.checked(
                    file.filename,
                    file.content_type or "",
                    data,
                    max_bytes=settings.max_attachment_bytes,
                ),
            )
    except AttachmentError as exc:
        return HTMLResponse(f'<div class="flash bad small">{escape(str(exc))}</div>')
    if not text.strip() and not attachments:
        return HTMLResponse(
            '<div class="flash bad small">Escribe un mensaje o adjunta un archivo.</div>'
        )

    message = InboundMessage(
        channel=SIM_CHANNEL,
        contact=contact,
        text=text.strip(),
        attachments=attachments,
    )
    result = await handle_inbound(platform, cu.tenant, message)

    async with tenant_session(cu.tenant.id) as s:
        new_messages = list(
            await s.scalars(
                select(ChatMessage)
                .where(ChatMessage.conversation_id == result.conversation_id)
                .order_by(ChatMessage.created_at.desc())
                .limit(2)
            )
        )[::-1]
        run = await s.get(AgentRun, result.run_id)
    ctx = {"messages": new_messages, "run": run, "oob": True, "approval_id": result.approval_id}
    bubbles = templates.get_template("_bubbles.html").render(ctx)
    detail = templates.get_template("_run.html").render(ctx)
    return HTMLResponse(bubbles + detail)


# --- aprobaciones -------------------------------------------------------------

APPROVAL_STATES = {"pending", "approved", "rejected"}


async def _approval_with_conv(
    cu: CurrentUser, approval_id: uuid.UUID
) -> tuple[Approval, Conversation] | None:
    async with tenant_session(cu.tenant.id) as s:
        row = (
            await s.execute(
                select(Approval, Conversation)
                .join(Conversation, Conversation.id == Approval.conversation_id)
                .where(Approval.id == approval_id)
            )
        ).first()
    return (row[0], row[1]) if row else None


async def _approval_card(
    request: Request, cu: CurrentUser, approval_id: uuid.UUID, error: str | None = None
) -> Response:
    found = await _approval_with_conv(cu, approval_id)
    if found is None:  # unknown id, or another company's (RLS hides it)
        return HTMLResponse(
            '<div class="flash bad">Aprobación no encontrada</div>', status_code=404
        )
    a, conv = found
    ctx = {"a": a, "conv": conv, "cu": cu, "error": error, "oob": True}
    ctx["pending_count"] = await pending_count(cu)
    return templates.TemplateResponse(request, "_approval.html", ctx)


@router.get("/aprobaciones", response_class=HTMLResponse)
async def aprobaciones(request: Request, estado: str = "pending") -> Response:
    cu = await panel_user(request)
    if cu is None:
        return to_login()
    estado = estado if estado in APPROVAL_STATES else "pending"
    async with tenant_session(cu.tenant.id) as s:
        rows = (
            await s.execute(
                select(Approval, Conversation)
                .join(Conversation, Conversation.id == Approval.conversation_id)
                .where(Approval.status == estado)
                .order_by(Approval.created_at.desc())
                .limit(50)
            )
        ).all()
    return await page(
        request, cu, "aprobaciones.html", "aprobaciones", rows=rows, estado=estado, oob=False
    )


@router.post("/aprobaciones/{approval_id}/aprobar", response_class=HTMLResponse)
async def aprobar(
    request: Request,
    approval_id: uuid.UUID,
    platform: Annotated[Platform, Depends(get_platform)],
) -> Response:
    cu = await panel_user(request)
    if cu is None:
        return HTMLResponse("", status_code=401, headers={"HX-Redirect": "/panel/login"})
    try:
        await approval_service.approve(platform, cu.tenant, approval_id, cu.user)
    except approval_service.ApprovalError as exc:
        return await _approval_card(request, cu, approval_id, error=str(exc))
    return await _approval_card(request, cu, approval_id)


@router.post("/aprobaciones/{approval_id}/rechazar", response_class=HTMLResponse)
async def rechazar(
    request: Request, approval_id: uuid.UUID, reason: Annotated[str, Form()]
) -> Response:
    cu = await panel_user(request)
    if cu is None:
        return HTMLResponse("", status_code=401, headers={"HX-Redirect": "/panel/login"})
    if len(reason.strip()) < 3:
        return await _approval_card(request, cu, approval_id, error="Escribe el motivo del rechazo")
    try:
        await approval_service.reject(cu.tenant, approval_id, cu.user, reason.strip())
    except approval_service.ApprovalError as exc:
        return await _approval_card(request, cu, approval_id, error=str(exc))
    return await _approval_card(request, cu, approval_id)


# --- conversaciones -------------------------------------------------------------


@router.get("/conversaciones", response_class=HTMLResponse)
async def conversaciones(request: Request) -> Response:
    cu = await panel_user(request)
    if cu is None:
        return to_login()
    async with tenant_session(cu.tenant.id) as s:
        stats = (
            select(
                ChatMessage.conversation_id.label("cid"),
                func.max(ChatMessage.created_at).label("last_at"),
                func.count().label("n"),
            )
            .group_by(ChatMessage.conversation_id)
            .subquery()
        )
        # Last outcome per conversation (Postgres DISTINCT ON).
        last_run = (
            select(AgentRun.conversation_id.label("cid"), AgentRun.outcome)
            .ext(distinct_on(AgentRun.conversation_id))
            .order_by(AgentRun.conversation_id, AgentRun.created_at.desc())
            .subquery()
        )
        rows = (
            await s.execute(
                select(Conversation, stats.c.last_at, stats.c.n, last_run.c.outcome)
                .join(stats, stats.c.cid == Conversation.id)
                .outerjoin(last_run, last_run.c.cid == Conversation.id)
                .order_by(stats.c.last_at.desc())
                .limit(100)
            )
        ).all()
    return await page(request, cu, "conversaciones.html", "conversaciones", rows=rows)


@router.get("/conversaciones/{conversation_id}", response_class=HTMLResponse)
async def conversacion(request: Request, conversation_id: uuid.UUID) -> Response:
    cu = await panel_user(request)
    if cu is None:
        return to_login()
    async with tenant_session(cu.tenant.id) as s:
        conv = await s.get(Conversation, conversation_id)
        if conv is None:  # unknown, or another company's: RLS makes them look the same
            return HTMLResponse("Conversación no encontrada", status_code=404)
        messages = list(
            await s.scalars(
                select(ChatMessage)
                .where(ChatMessage.conversation_id == conv.id)
                .order_by(ChatMessage.created_at)
            )
        )
        runs = list(
            await s.scalars(
                select(AgentRun)
                .where(AgentRun.conversation_id == conv.id)
                .order_by(AgentRun.created_at)
            )
        )
        approvals = (
            await s.execute(
                select(Approval, User)
                .outerjoin(User, User.id == Approval.decided_by)
                .where(Approval.conversation_id == conv.id)
                .order_by(Approval.created_at.desc())
            )
        ).all()
    return await page(
        request,
        cu,
        "conversacion.html",
        "conversaciones",
        conv=conv,
        messages=messages,
        runs=runs,
        runs_by_message={r.message_id: r for r in runs},
        approvals=approvals,
        total_cost=sum((r.cost_usd for r in runs), Decimal(0)),
    )


# --- piloto (KPIs) --------------------------------------------------------------

# Outcomes grouped into what the business owner cares about. Fixed order = fixed colour.
OUTCOME_GROUPS = [
    ("Resuelto solo", {"confirmed", "quote_sent", "needs_clarification", "not_an_order"}),
    ("Revisado por tu equipo", {"pending_approval"}),
    ("Pasado a una persona", {"handoff", "escalated"}),
    ("Error técnico", {"error"}),
]


def _human_time(minutes: Decimal) -> str:
    """6 -> '6 min', 90 -> '1 h 30 min', 3000 -> '50 h': easier to read than '0,1 h'."""
    total = int(minutes.to_integral_value())
    hours, mins = divmod(total, 60)
    if not hours:
        return f"{mins} min"
    return f"{hours} h" + (f" {mins} min" if mins else "")


@dataclass(frozen=True)
class OutcomeGroup:
    slot: int  # categorical colour slot, fixed by the group's position
    label: str
    n: int
    pct: int


@router.get("/piloto", response_class=HTMLResponse)
async def piloto(
    request: Request,
    dias: int = 30,
    minutos: float | None = None,
    coste_hora: float | None = None,
) -> Response:
    cu = await panel_user(request)
    if cu is None:
        return to_login()
    m = await compute_metrics(cu.tenant.id, days=dias if dias in (7, 30, 90) else 30)
    groups = [
        OutcomeGroup(
            slot=slot,
            label=label,
            n=(n := sum(m.outcomes.get(o, 0) for o in outs)),
            pct=round(100 * n / m.runs) if m.runs else 0,
        )
        for slot, (label, outs) in enumerate(OUTCOME_GROUPS, start=1)
    ]

    ahorro = None
    if minutos and coste_hora and minutos > 0 and coste_hora > 0:
        mensajes = groups[0].n
        # Exact hours first; round only for display (rounding first would distort the euros).
        horas = Decimal(mensajes) * Decimal(str(min(minutos, 240))) / Decimal(60)
        ahorro = {
            "mensajes": mensajes,
            "tiempo": _human_time(horas * 60),
            "euros": (horas * Decimal(str(min(coste_hora, 500)))).quantize(Decimal("0.01")),
        }
    return await page(
        request,
        cu,
        "piloto.html",
        "piloto",
        m=m,
        groups=groups,
        ahorro=ahorro,
        minutos=minutos,
        coste_hora=coste_hora,
    )
