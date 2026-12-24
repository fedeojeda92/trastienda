"""The order agent: from a customer message to an order in the ERP (or a reasoned stop).

    extract (LLM) -> identify customer (ERP) -> match + price (ERP + code)
      -> decide (policy) -> [create order (ERP) if auto-confirmed] -> reply (LLM + guardrail)

This is a workflow with the LLM in two well-bounded steps, not a free-roaming agent:
the path is predictable, each step is traced and testable, and the one write
operation is executed by code after a deterministic decision.
"""

from dataclasses import dataclass
from datetime import date

from app.agents.llm import MeteredLLM
from app.agents.orders.extract import extract_order
from app.agents.orders.policy import decide
from app.agents.orders.quoting import match_lines, price_lines
from app.agents.orders.reply import compose_reply
from app.agents.orders.schemas import (
    Decision,
    OrderExtraction,
    OrderRunResult,
    Outcome,
    Quote,
)
from app.erp.port import ErpCustomer, ErpError, ErpOrder, ErpPort, OrderLineIn
from app.llm.errors import LLMError
from app.llm.types import Attachment
from app.observability.tracing import Tracer
from app.tenants.config import TenantConfig


@dataclass(frozen=True)
class OrderRequest:
    run_id: str
    company: str
    config: TenantConfig
    channel: str
    contact: str
    text: str
    attachments: tuple[Attachment, ...]
    today: date
    injection_signals: tuple[str, ...] = ()
    pending_quote_summary: str | None = None


def quote_summary(quote: Quote) -> str:
    """Compact text version of a quote, kept so the customer can later confirm it."""
    return "\n".join(
        f"- {ln.quantity.normalize():f} x {ln.product_name} ({ln.sku})" for ln in quote.priced_lines
    )


class OrderAgent:
    def __init__(self, llm: MeteredLLM, erp: ErpPort, tracer: Tracer) -> None:
        self.llm = llm
        self.erp = erp
        self.tracer = tracer

    async def run(self, req: OrderRequest) -> OrderRunResult:
        try:
            return await self._run(req)
        except (LLMError, ErpError) as exc:
            # Infrastructure failure: never leave the customer without an answer.
            return OrderRunResult(
                outcome="error",
                reply=(
                    "Gracias por su mensaje. Estamos teniendo un problema técnico; "
                    "un compañero revisa su pedido y le contesta enseguida."
                ),
                error=f"{type(exc).__name__}: {exc}",
            )

    async def _run(self, req: OrderRequest) -> OrderRunResult:
        cfg = req.config
        extraction = await extract_order(
            self.llm,
            company=req.company,
            description=cfg.business_description,
            text=req.text,
            attachments=req.attachments,
            today=req.today,
            pending_quote_summary=req.pending_quote_summary,
        )
        if not extraction.is_order or not extraction.lines:
            if extraction.is_order:  # wants something but we could not read what
                decision = Decision(
                    action="needs_clarification",
                    reasons=["No he podido identificar qué productos necesita"],
                )
                return await self._finish(req, "needs_clarification", extraction, decision=decision)
            return await self._finish(req, "not_an_order", extraction)

        with self.tracer.observe("identify_customer", as_type="tool", input=req.channel) as obs:
            phone = req.contact if req.contact.startswith("+") else None
            email = req.contact if "@" in req.contact else None
            customer = await self.erp.find_customer(phone=phone, email=email)
            obs.update(output={"found": customer is not None, "id": customer and customer.id})

        with self.tracer.observe("match_catalog", as_type="tool") as obs:
            lines = await match_lines(
                self.erp, extraction.lines, min_score=cfg.orders.min_match_score
            )
            quote = await price_lines(
                self.erp,
                lines,
                customer_id=customer.id if customer else None,
                vat_rate=cfg.vat_rate,
            )
            obs.update(output=quote.model_dump(mode="json"))

        with self.tracer.observe("policy", as_type="guardrail") as obs:
            decision = decide(
                extraction=extraction,
                quote=quote,
                customer=customer,
                rules=cfg.orders,
                injection_signals=list(req.injection_signals),
            )
            obs.update(output=decision.model_dump())

        outcome: Outcome
        order: ErpOrder | None = None
        if decision.action == "auto_confirm":
            assert customer is not None  # policy never auto-confirms unknown customers
            with self.tracer.observe("create_order", as_type="tool") as obs:
                created = await self.erp.create_order(
                    customer_id=customer.id,
                    lines=[
                        OrderLineIn(
                            sku=ln.sku,
                            quantity=ln.quantity,
                            unit_price_eur=ln.unit_price_eur,
                        )
                        for ln in quote.priced_lines
                        if ln.sku and ln.unit_price_eur is not None
                    ],
                    idempotency_key=f"run:{req.run_id}",
                    delivery_date=extraction.delivery_date,
                    notes=extraction.notes,
                )
                obs.update(output=created.model_dump(mode="json"))
            order = created.order
            outcome = "confirmed"
        elif decision.action == "needs_approval":
            outcome = "pending_approval"
        elif decision.action == "send_quote":
            outcome = "quote_sent"
        else:
            outcome = "needs_clarification"

        return await self._finish(
            req,
            outcome,
            extraction,
            quote=quote,
            decision=decision,
            customer=customer,
            order=order,
        )

    async def _finish(
        self,
        req: OrderRequest,
        outcome: Outcome,
        extraction: OrderExtraction,
        *,
        quote: Quote | None = None,
        decision: Decision | None = None,
        customer: ErpCustomer | None = None,
        order: ErpOrder | None = None,
    ) -> OrderRunResult:
        customer_name = customer.name if customer else extraction.customer_name
        reply, problems = await compose_reply(
            self.llm,
            self.tracer,
            company=req.company,
            tone=req.config.tone,
            channel=req.channel,
            outcome=outcome,
            quote=quote,
            decision=decision,
            order=order,
            customer_name=customer_name,
        )
        return OrderRunResult(
            outcome=outcome,
            reply=reply,
            extraction=extraction,
            quote=quote,
            decision=decision,
            customer=customer,
            erp_order=order,
            tool_calls=list(getattr(self.erp, "calls", [])),
            guardrail_flags=problems,
        )
