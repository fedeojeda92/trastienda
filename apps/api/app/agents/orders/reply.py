"""Step 5: write the reply to the customer, in the company's tone (LLM + guardrail).

The LLM drafts the text from facts we give it. Before sending, a guardrail checks
that every amount in the draft is one we computed, and that it does not claim the
order is confirmed when it is not. If the check fails we send a plain template:
less charming, always correct.
"""

import json
import re
from decimal import Decimal, InvalidOperation

from app.agents.llm import MeteredLLM
from app.agents.orders.schemas import Decision, Outcome, Quote
from app.erp.port import ErpOrder
from app.llm.errors import LLMError
from app.llm.types import Message
from app.observability.tracing import Tracer


def fmt_eur(value: Decimal) -> str:
    """Spanish format: 1234.5 -> '1.234,50 €'."""
    whole, _, cents = f"{value:,.2f}".partition(".")
    return f"{whole.replace(',', '.')},{cents} €"


_AMOUNT = re.compile(
    r"(\d{1,3}(?:\.\d{3})+,\d{2}|\d+,\d{2}|\d+\.\d{2}|\d+)\s?(?:€|eur(?:os)?\b)", re.IGNORECASE
)
_CONFIRMED_WORDS = re.compile(
    r"\b(confirmad[oa]|ya está en marcha|pedido realizado)\b", re.IGNORECASE
)


def _parse_amount(raw: str) -> Decimal | None:
    if "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def allowed_amounts(quote: Quote | None) -> set[Decimal]:
    if quote is None:
        return set()
    values = {quote.subtotal_eur, quote.vat_eur, quote.total_eur}
    for ln in quote.lines:
        values.update(v for v in (ln.unit_price_eur, ln.line_total_eur) if v is not None)
    return values


def check_reply(text: str, *, quote: Quote | None, outcome: Outcome) -> list[str]:
    """Problems found in a draft reply (empty list = safe to send)."""
    problems = []
    allowed = allowed_amounts(quote)
    for raw in _AMOUNT.findall(text):
        value = _parse_amount(raw)
        if value is None or value not in allowed:
            problems.append(f"importe no calculado por el sistema: {raw}")
    if outcome != "confirmed" and _CONFIRMED_WORDS.search(text):
        problems.append("dice que el pedido está confirmado y no lo está")
    if not text.strip():
        problems.append("respuesta vacía")
    return problems


def _quote_lines_text(quote: Quote) -> str:
    rows = [
        f"- {ln.quantity.normalize():f} x {ln.product_name}: {fmt_eur(ln.line_total_eur)}"
        for ln in quote.priced_lines
        if ln.line_total_eur is not None
    ]
    rows.append(f"Subtotal: {fmt_eur(quote.subtotal_eur)} · IVA: {fmt_eur(quote.vat_eur)}")
    rows.append(f"Total: {fmt_eur(quote.total_eur)}")
    return "\n".join(rows)


def template_reply(
    outcome: Outcome,
    *,
    quote: Quote | None,
    decision: Decision | None,
    order: ErpOrder | None,
) -> str:
    if outcome == "confirmed" and quote and order:
        return (
            f"¡Hecho! Su pedido {order.id} queda confirmado:\n{_quote_lines_text(quote)}\n"
            "Gracias por su confianza."
        )
    if outcome == "pending_approval" and quote:
        return (
            f"Hemos recibido su pedido:\n{_quote_lines_text(quote)}\n"
            "Un compañero lo revisa y se lo confirmamos en breve."
        )
    if outcome == "quote_sent" and quote:
        return (
            f"Este es su presupuesto:\n{_quote_lines_text(quote)}\n"
            "¿Quiere que se lo preparemos? Solo tiene que responder «sí»."
        )
    if outcome == "needs_clarification" and decision:
        doubts = "\n".join(f"- {r}" for r in decision.reasons)
        return f"Para preparar su pedido necesito aclarar:\n{doubts}\n¿Me lo puede indicar?"
    if outcome == "not_an_order":
        return "Gracias por su mensaje. Le paso con un compañero que le atenderá enseguida."
    return "Gracias por su mensaje. Ahora mismo no puedo procesarlo; un compañero le contactará."


REPLY_SYSTEM = """Eres quien atiende a los clientes de {company} por {channel}.
Tono: {tone}.

Redacta la respuesta al cliente a partir de estos HECHOS (son la única fuente de verdad):
{facts}

Reglas estrictas:
- Usa EXACTAMENTE los importes de los hechos, con formato español (1.234,50 €). No calcules nada.
- Si el estado no es "confirmed", NO digas que el pedido está confirmado.
- Si hay dudas que aclarar, pregúntalas de forma concreta, y ofrece las alternativas si las hay.
- Máximo 8 líneas. Sin firmar con un nombre inventado.
- Sin markdown: solo texto y saltos de línea."""


def _facts(
    outcome: Outcome,
    quote: Quote | None,
    decision: Decision | None,
    order: ErpOrder | None,
    customer_name: str | None,
) -> str:
    facts: dict[str, object] = {"estado": outcome, "cliente": customer_name}
    if order:
        facts["numero_pedido"] = order.id
        facts["fecha_entrega"] = order.delivery_date.isoformat() if order.delivery_date else None
    if quote:
        facts["lineas"] = [
            {
                "producto": ln.product_name or ln.description,
                "cantidad": f"{ln.quantity.normalize():f}",
                "precio_unidad": fmt_eur(ln.unit_price_eur) if ln.unit_price_eur else None,
                "importe": fmt_eur(ln.line_total_eur) if ln.line_total_eur else None,
                "estado": ln.status,
                "alternativas": [a.name for a in ln.alternatives],
            }
            for ln in quote.lines
        ]
        facts["subtotal"] = fmt_eur(quote.subtotal_eur)
        facts["iva"] = fmt_eur(quote.vat_eur)
        facts["total"] = fmt_eur(quote.total_eur)
    if decision and outcome in {"needs_clarification", "pending_approval"}:
        facts["motivo"] = (
            decision.reasons
            if outcome == "needs_clarification"
            else "un compañero lo revisa antes de confirmarlo"
        )
    if outcome == "quote_sent":
        facts["siguiente_paso"] = "preguntar si quiere que se lo preparemos (responder «sí»)"
    return json.dumps(facts, ensure_ascii=False, indent=2)


async def compose_reply(
    llm: MeteredLLM,
    tracer: Tracer,
    *,
    company: str,
    tone: str,
    channel: str,
    outcome: Outcome,
    quote: Quote | None,
    decision: Decision | None,
    order: ErpOrder | None,
    customer_name: str | None,
) -> tuple[str, list[str]]:
    """Returns (reply, guardrail problems). Problems non-empty means the template was used."""
    fallback = template_reply(outcome, quote=quote, decision=decision, order=order)
    system = REPLY_SYSTEM.format(
        company=company,
        channel=channel,
        tone=tone,
        facts=_facts(outcome, quote, decision, order, customer_name),
    )
    try:
        draft = await llm.text(
            "compose_reply",
            [
                Message(role="system", content=system),
                Message(role="user", content="Redacta."),
            ],
            max_tokens=600,
        )
    except LLMError as exc:
        return fallback, [f"LLM no disponible: {exc}"]

    with tracer.observe("reply_guardrail", as_type="guardrail", input=draft) as obs:
        problems = check_reply(draft, quote=quote, outcome=outcome)
        obs.update(
            output={"passed": not problems, "problems": problems},
            level="WARNING" if problems else "DEFAULT",
        )
    return (fallback, problems) if problems else (draft, [])
