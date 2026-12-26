"""Inbound channel endpoints. Called by channel providers (or the panel's simulator),
authenticated with the tenant's channel key, never with a user session."""

import hmac
import json
import logging
import os
from typing import Annotated

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.channels.base import AttachmentError, InboundAttachment, InboundMessage
from app.channels.whatsapp import WhatsAppMessage, parse_webhook, to_inbound, verify_signature
from app.config import Settings, get_settings
from app.services.inbox import InboundResult, handle_inbound
from app.services.platform import Platform, get_platform
from app.tenants.service import TenantContext, get_tenant_by_slug

router = APIRouter(prefix="/api/v1/channels", tags=["channels"])


class AttachmentIn(BaseModel):
    filename: str = Field(max_length=200)
    mime_type: str
    data_base64: str


class WebchatMessageIn(BaseModel):
    contact: str = Field(
        min_length=3, max_length=320, description="Teléfono E.164 (+34...) o email"
    )
    contact_name: str | None = Field(default=None, max_length=200)
    text: str = Field(default="", max_length=4000)
    attachments: list[AttachmentIn] = Field(default_factory=list, max_length=5)


class InboundOut(BaseModel):
    conversation_id: str
    run_id: str
    intent: str | None
    outcome: str
    reply: str
    approval_id: str | None
    trace_id: str | None

    @classmethod
    def of(cls, r: InboundResult) -> "InboundOut":
        return cls(
            conversation_id=str(r.conversation_id),
            run_id=str(r.run_id),
            intent=r.intent,
            outcome=r.outcome,
            reply=r.reply,
            approval_id=str(r.approval_id) if r.approval_id else None,
            trace_id=r.trace_id,
        )


async def channel_tenant(
    slug: str, x_channel_key: Annotated[str | None, Header()] = None
) -> TenantContext:
    tenant = await get_tenant_by_slug(slug)
    # Same answer for "no such tenant" and "wrong key": do not reveal which tenants exist.
    if tenant is None or not tenant.accepts_channel_key(x_channel_key):
        raise HTTPException(status_code=401, detail="Clave de canal no válida")
    return tenant


@router.post("/webchat/{slug}/messages", response_model=InboundOut)
async def webchat_message(
    body: WebchatMessageIn,
    tenant: Annotated[TenantContext, Depends(channel_tenant)],
    platform: Annotated[Platform, Depends(get_platform)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> InboundOut:
    if not body.text.strip() and not body.attachments:
        raise HTTPException(status_code=422, detail="Mensaje vacío")
    try:
        attachments = tuple(
            InboundAttachment.from_base64(
                a.filename, a.mime_type, a.data_base64, max_bytes=settings.max_attachment_bytes
            )
            for a in body.attachments
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    message = InboundMessage(
        channel="webchat",
        contact=body.contact.strip(),
        contact_name=body.contact_name,
        text=body.text.strip(),
        attachments=attachments,
    )
    return InboundOut.of(await handle_inbound(platform, tenant, message))


# --- WhatsApp Cloud API (Meta) ------------------------------------------------

log = logging.getLogger(__name__)


@router.get("/whatsapp/{slug}/webhook", response_class=PlainTextResponse)
async def whatsapp_verify(slug: str, request: Request) -> PlainTextResponse:
    """Meta's one-time check when the webhook is registered: echo the challenge."""
    tenant = await get_tenant_by_slug(slug)
    wa = tenant.config.whatsapp if tenant else None
    expected = os.environ.get(wa.verify_token_env, "") if wa else ""
    params = request.query_params
    if (
        not expected
        or params.get("hub.mode") != "subscribe"
        or not hmac.compare_digest(params.get("hub.verify_token", ""), expected)
    ):
        raise HTTPException(status_code=403, detail="Verificación no válida")
    return PlainTextResponse(params.get("hub.challenge", ""))


async def _process_whatsapp(
    platform: Platform, tenant: TenantContext, messages: list[WhatsAppMessage], max_bytes: int
) -> None:
    client = platform.whatsapp(tenant.config)
    if client is None:
        return
    for msg in messages:
        if not platform.seen_whatsapp.first_time(msg.message_id):
            continue  # Meta retried a delivery we already handled
        try:
            inbound = await to_inbound(msg, client, max_bytes=max_bytes)
            result = await handle_inbound(platform, tenant, inbound)
            await client.send_text(msg.wa_id, result.reply)
        except (AttachmentError, httpx.HTTPError) as exc:
            log.warning("WhatsApp message %s not processed: %s", msg.message_id, exc)


@router.post("/whatsapp/{slug}/webhook")
async def whatsapp_webhook(
    slug: str,
    request: Request,
    background: BackgroundTasks,
    platform: Annotated[Platform, Depends(get_platform)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, str]:
    tenant = await get_tenant_by_slug(slug)
    wa = tenant.config.whatsapp if tenant else None
    secret = os.environ.get(wa.app_secret_env, "") if wa else ""
    body = await request.body()
    if (
        tenant is None
        or not secret
        or not verify_signature(secret, body, request.headers.get("X-Hub-Signature-256"))
    ):
        raise HTTPException(status_code=401, detail="Firma no válida")
    messages = parse_webhook(json.loads(body or b"{}"))
    # Acknowledge now; the agent takes seconds and Meta retries slow deliveries.
    background.add_task(
        _process_whatsapp, platform, tenant, messages, settings.max_attachment_bytes
    )
    return {"status": "received"}
