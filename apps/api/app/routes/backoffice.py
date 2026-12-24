"""Back-office API for the company's staff: login, approvals, conversations, metrics.

Every query runs in a tenant session: even an endpoint that forgot to filter by
tenant would only ever see the logged-in user's company (RLS).
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.db.models import AgentRun, Approval, AuditEvent, ChatMessage, Conversation
from app.db.session import tenant_session
from app.security.auth import CurrentUser, CurrentUserDep, authenticate, require_role
from app.services import approvals as approval_service
from app.services.metrics import Metrics, compute_metrics
from app.services.platform import Platform, get_platform
from app.tenants.service import get_tenant

router = APIRouter(prefix="/api/v1", tags=["backoffice"])
Staff = Annotated[CurrentUser, require_role("admin", "operator")]


# --- auth -------------------------------------------------------------------


class LoginIn(BaseModel):
    email: str
    password: str


class MeOut(BaseModel):
    email: str
    name: str
    role: str
    tenant: str
    tenant_name: str


def _me(cu: CurrentUser) -> MeOut:
    return MeOut(
        email=cu.user.email,
        name=cu.user.name,
        role=cu.user.role,
        tenant=cu.tenant.slug,
        tenant_name=cu.tenant.name,
    )


@router.post("/auth/login", response_model=MeOut, tags=["auth"])
async def login(body: LoginIn, request: Request) -> MeOut:
    user = await authenticate(body.email, body.password)
    if user is None:
        raise HTTPException(status_code=401, detail="Email o contraseña incorrectos")
    tenant = await get_tenant(user.tenant_id)
    assert tenant is not None
    request.session.clear()
    request.session.update({"user_id": str(user.id), "tenant_id": str(user.tenant_id)})
    return _me(CurrentUser(user, tenant))


@router.post("/auth/logout", status_code=204, tags=["auth"])
async def logout(request: Request) -> None:
    request.session.clear()


@router.get("/me", response_model=MeOut, tags=["auth"])
async def me(cu: CurrentUserDep) -> MeOut:
    return _me(cu)


# --- approvals --------------------------------------------------------------


class ApprovalOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    kind: str
    status: str
    payload: dict[str, Any]
    reasons: list[Any]
    result: dict[str, Any] | None
    created_at: datetime
    decided_at: datetime | None

    model_config = {"from_attributes": True}


class RejectIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@router.get("/approvals", response_model=list[ApprovalOut])
async def list_approvals(cu: Staff, status: str = "pending") -> list[Approval]:
    async with tenant_session(cu.tenant.id) as s:
        rows = await s.scalars(
            select(Approval)
            .where(Approval.status == status)
            .order_by(Approval.created_at.desc())
            .limit(100)
        )
        return list(rows)


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalOut)
async def approve(
    approval_id: uuid.UUID, cu: Staff, platform: Annotated[Platform, Depends(get_platform)]
) -> Approval:
    try:
        return await approval_service.approve(platform, cu.tenant, approval_id, cu.user)
    except approval_service.ApprovalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/approvals/{approval_id}/reject", response_model=ApprovalOut)
async def reject(approval_id: uuid.UUID, body: RejectIn, cu: Staff) -> Approval:
    try:
        return await approval_service.reject(cu.tenant, approval_id, cu.user, body.reason)
    except approval_service.ApprovalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


# --- conversations ----------------------------------------------------------


class ConversationOut(BaseModel):
    id: uuid.UUID
    channel: str
    contact: str
    contact_name: str | None
    erp_customer_id: str | None
    status: str
    updated_at: datetime
    model_config = {"from_attributes": True}


class MessageOut(BaseModel):
    id: uuid.UUID
    sender: str
    body: str
    attachments: list[Any]
    created_at: datetime
    model_config = {"from_attributes": True}


class RunOut(BaseModel):
    id: uuid.UUID
    agent: str
    intent: str | None
    outcome: str
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    latency_ms: int
    trace_id: str | None
    detail: dict[str, Any]
    created_at: datetime
    model_config = {"from_attributes": True}


class ConversationDetailOut(BaseModel):
    conversation: ConversationOut
    messages: list[MessageOut]
    runs: list[RunOut]


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(cu: Staff) -> list[Conversation]:
    async with tenant_session(cu.tenant.id) as s:
        rows = await s.scalars(
            select(Conversation).order_by(Conversation.updated_at.desc()).limit(100)
        )
        return list(rows)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailOut)
async def get_conversation(conversation_id: uuid.UUID, cu: Staff) -> ConversationDetailOut:
    async with tenant_session(cu.tenant.id) as s:
        conv = await s.get(Conversation, conversation_id)
        if conv is None:  # also what another tenant's id looks like: RLS hides it
            raise HTTPException(status_code=404, detail="Conversación no encontrada")
        messages = await s.scalars(
            select(ChatMessage)
            .where(ChatMessage.conversation_id == conv.id)
            .order_by(ChatMessage.created_at)
        )
        runs = await s.scalars(
            select(AgentRun)
            .where(AgentRun.conversation_id == conv.id)
            .order_by(AgentRun.created_at)
        )
        return ConversationDetailOut(
            conversation=ConversationOut.model_validate(conv),
            messages=[MessageOut.model_validate(m) for m in messages],
            runs=[RunOut.model_validate(r) for r in runs],
        )


# --- metrics and audit ------------------------------------------------------


@router.get("/metrics", response_model=Metrics)
async def metrics(cu: Staff, days: int = 30) -> Metrics:
    return await compute_metrics(cu.tenant.id, days=max(1, min(days, 365)))


class AuditOut(BaseModel):
    actor: str
    action: str
    detail: dict[str, Any]
    created_at: datetime
    model_config = {"from_attributes": True}


@router.get("/audit", response_model=list[AuditOut])
async def audit(cu: Annotated[CurrentUser, require_role("admin")]) -> list[AuditEvent]:
    async with tenant_session(cu.tenant.id) as s:
        rows = await s.scalars(select(AuditEvent).order_by(AuditEvent.created_at.desc()).limit(200))
        return list(rows)
