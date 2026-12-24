"""What happens when a customer message arrives, whatever the channel.

    1. store the message                     (tenant transaction, short)
    2. guardrails + route + run the agent    (no transaction open: LLM/ERP calls are slow)
    3. store run, approval, reply, audit     (tenant transaction, short)

Keeping slow network calls outside database transactions avoids holding locks and
pool connections for seconds while a model thinks.
"""

import time
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app.agents.llm import MeteredLLM
from app.agents.orders.agent import OrderAgent, OrderRequest, quote_summary
from app.agents.orders.schemas import OrderRunResult
from app.agents.router import RouteDecision, route
from app.channels.base import InboundMessage
from app.db.models import AgentRun, Approval, AuditEvent, ChatMessage, Conversation
from app.db.session import tenant_session
from app.erp.port import ErpError
from app.llm.errors import LLMError
from app.security.injection import detect_injection
from app.services.platform import Platform
from app.tenants.service import TenantContext

ORDER_INTENTS = {"order", "quote", "confirm_quote"}

HANDOFF_REPLY = "Gracias por su mensaje. Le paso con un compañero que le atenderá enseguida."
URGENT_REPLY = (
    "Entendido, es urgente. Aviso ahora mismo al responsable de guardia para que le llame."
)


@dataclass(frozen=True)
class InboundResult:
    conversation_id: uuid.UUID
    run_id: uuid.UUID
    intent: str | None
    outcome: str
    reply: str
    approval_id: uuid.UUID | None
    trace_id: str | None


async def _store_incoming(
    tenant: TenantContext, msg: InboundMessage
) -> tuple[uuid.UUID, uuid.UUID, str | None]:
    """Returns (conversation_id, message_id, pending quote summary if any)."""
    async with tenant_session(tenant.id) as s:
        conv = await s.scalar(
            select(Conversation).where(
                Conversation.channel == msg.channel, Conversation.contact == msg.contact
            )
        )
        if conv is None:
            conv = Conversation(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                channel=msg.channel,
                contact=msg.contact,
                contact_name=msg.contact_name,
            )
            s.add(conv)
            await s.flush()
        message = ChatMessage(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            conversation_id=conv.id,
            sender="customer",
            body=msg.text,
            attachments=[a.metadata() for a in msg.attachments],
        )
        s.add(message)

        last_run = await s.scalar(
            select(AgentRun)
            .where(AgentRun.conversation_id == conv.id)
            .order_by(AgentRun.created_at.desc())
            .limit(1)
        )
        pending = None
        if last_run is not None and last_run.outcome == "quote_sent":
            pending = last_run.detail.get("quote_summary")
        return conv.id, message.id, pending


def _approval_payload(result: OrderRunResult, walk_in_id: str | None) -> dict[str, Any]:
    assert result.quote is not None and result.extraction is not None
    customer = result.customer
    return {
        "customer_id": customer.id if customer else walk_in_id,
        "customer_name": customer.name if customer else "Cliente no registrado",
        "lines": [
            {
                "sku": ln.sku,
                "name": ln.product_name,
                "quantity": str(ln.quantity),
                "unit_price_eur": str(ln.unit_price_eur),
                "line_total_eur": str(ln.line_total_eur),
                "status": ln.status,
                "stock": ln.stock,
            }
            for ln in result.quote.priced_lines
        ],
        "subtotal_eur": str(result.quote.subtotal_eur),
        "vat_eur": str(result.quote.vat_eur),
        "total_eur": str(result.quote.total_eur),
        "delivery_date": (
            result.extraction.delivery_date.isoformat() if result.extraction.delivery_date else None
        ),
        "notes": result.extraction.notes,
    }


async def handle_inbound(
    platform: Platform, tenant: TenantContext, msg: InboundMessage
) -> InboundResult:
    conversation_id, message_id, pending_quote = await _store_incoming(tenant, msg)
    run_id = uuid.uuid4()
    signals = detect_injection(msg.text)
    llm = MeteredLLM(platform.llm, platform.tracer)
    tracer = platform.tracer
    started = time.perf_counter()

    decision: RouteDecision | None = None
    order_result: OrderRunResult | None = None
    agent_name = "router"
    error: str | None = None

    with tracer.trace(
        "inbound_message",
        session_id=str(conversation_id),
        user_id=tenant.slug,
        tags=[tenant.slug, msg.channel],
        input={"text": msg.text, "attachments": [a.filename for a in msg.attachments]},
    ) as root:
        if signals:
            with tracer.observe("injection_check", as_type="guardrail") as obs:
                obs.update(output={"signals": signals}, level="WARNING")
        try:
            decision = await route(
                llm,
                company=tenant.name,
                description=tenant.config.business_description,
                text=msg.text,
                attachments=msg.attachment_parts(),
                has_pending_quote=pending_quote is not None,
            )
        except LLMError as exc:
            error = f"router: {exc}"

        if decision and decision.intent in ORDER_INTENTS and tenant.config.has_agent("orders"):
            agent_name = "orders"
            request = OrderRequest(
                run_id=str(run_id),
                company=tenant.name,
                config=tenant.config,
                channel=msg.channel_label,
                contact=msg.contact,
                text=msg.text,
                attachments=msg.attachment_parts(),
                today=platform.today(),
                injection_signals=tuple(signals),
                pending_quote_summary=pending_quote if decision.intent == "confirm_quote" else None,
            )
            try:
                async with platform.erp(tenant.config) as erp:
                    order_result = await OrderAgent(llm, erp, tracer).run(request)
            except ErpError as exc:  # could not even connect
                error = f"erp: {exc}"

        outcome: str
        if order_result is not None:
            outcome, reply = order_result.outcome, order_result.reply
            error = order_result.error or error
        elif decision is not None and decision.intent == "urgent":
            outcome, reply = "escalated", URGENT_REPLY
        elif error:
            outcome, reply = "error", HANDOFF_REPLY
        else:
            outcome, reply = "handoff", HANDOFF_REPLY
        root.update(output={"outcome": outcome, "reply": reply})
        trace_id = tracer.current_trace_id()

    latency_ms = int((time.perf_counter() - started) * 1000)
    detail: dict[str, Any] = {
        "route": decision.model_dump() if decision else None,
        "injection_signals": signals,
        "error": error,
    }
    if order_result is not None:
        detail.update(order_result.model_dump(mode="json", exclude={"reply"}))
        if order_result.outcome == "quote_sent" and order_result.quote:
            detail["quote_summary"] = quote_summary(order_result.quote)

    approval_id: uuid.UUID | None = None
    async with tenant_session(tenant.id) as s:
        s.add(
            AgentRun(
                id=run_id,
                tenant_id=tenant.id,
                conversation_id=conversation_id,
                message_id=message_id,
                agent=agent_name,
                intent=decision.intent if decision else None,
                outcome=outcome,
                detail=detail,
                input_tokens=llm.usage.input_tokens,
                output_tokens=llm.usage.output_tokens,
                cost_usd=Decimal(str(round(llm.cost_usd, 6))),
                latency_ms=latency_ms,
                trace_id=trace_id,
            )
        )
        await s.flush()
        if order_result is not None and order_result.outcome == "pending_approval":
            approval_id = uuid.uuid4()
            s.add(
                Approval(
                    id=approval_id,
                    tenant_id=tenant.id,
                    run_id=run_id,
                    conversation_id=conversation_id,
                    kind="create_order",
                    payload=_approval_payload(
                        order_result, tenant.config.orders.walk_in_customer_id
                    ),
                    reasons=order_result.decision.reasons if order_result.decision else [],
                )
            )
        s.add(
            ChatMessage(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                conversation_id=conversation_id,
                sender="agent",
                body=reply,
            )
        )
        if order_result is not None and order_result.customer is not None:
            conv = await s.get(Conversation, conversation_id)
            if conv is not None and conv.erp_customer_id is None:
                conv.erp_customer_id = order_result.customer.id
                conv.contact_name = conv.contact_name or order_result.customer.name
        s.add(
            AuditEvent(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                actor=f"agent:{agent_name}",
                action=f"message.{outcome}",
                detail={
                    "run_id": str(run_id),
                    "erp_order": order_result.erp_order.id
                    if order_result and order_result.erp_order
                    else None,
                    "approval_id": str(approval_id) if approval_id else None,
                },
            )
        )

    return InboundResult(
        conversation_id=conversation_id,
        run_id=run_id,
        intent=decision.intent if decision else None,
        outcome=outcome,
        reply=reply,
        approval_id=approval_id,
        trace_id=trace_id,
    )
