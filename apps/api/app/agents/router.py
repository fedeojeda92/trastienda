"""Router: decides which agent handles an incoming message.

A cheap, single structured-output call. Getting this wrong is recoverable (the
order agent double-checks `is_order`, and anything unclear goes to a human), so
it does not need the biggest model.
"""

from typing import Literal

from pydantic import BaseModel, Field

from app.agents.llm import MeteredLLM
from app.llm.types import Attachment, Message
from app.security.injection import UNTRUSTED_INPUT_RULE, wrap_untrusted

Intent = Literal["order", "quote", "confirm_quote", "support", "urgent", "billing", "other"]


class RouteDecision(BaseModel):
    intent: Intent
    confidence: float = Field(ge=0, le=1)
    summary: str = Field(description="Resumen de una línea de lo que pide el cliente")


SYSTEM = """Eres el clasificador de mensajes entrantes de {company}: {description}.

Clasifica el mensaje del cliente en UNA intención:
- order: quiere hacer un pedido o encargar productos/servicios ("necesito", "mándame", "quiero").
- quote: pide precio o presupuesto de productos/servicios concretos, sin encargarlos todavía.
- confirm_quote: acepta un presupuesto que ya se le envió ("sí", "adelante", "confírmalo").
  Solo es posible si hay un presupuesto pendiente: {pending_quote}.
- support: consulta general (horarios, condiciones, estado de un pedido, dudas).
- urgent: avería, fuga, emergencia o algo que no puede esperar.
- billing: facturas, pagos, cobros.
- other: saludo, spam o nada de lo anterior.

Si el mensaje trae una foto o PDF con una lista de materiales, normalmente es order o quote.

{untrusted_rule}"""


async def route(
    llm: MeteredLLM,
    *,
    company: str,
    description: str,
    text: str,
    attachments: tuple[Attachment, ...] = (),
    has_pending_quote: bool = False,
) -> RouteDecision:
    system = SYSTEM.format(
        company=company,
        description=description,
        pending_quote="sí, hay uno pendiente" if has_pending_quote else "no hay ninguno",
        untrusted_rule=UNTRUSTED_INPUT_RULE,
    )
    messages = [
        Message(role="system", content=system),
        Message(
            role="user",
            content=wrap_untrusted(text or "(sin texto)"),
            attachments=attachments,
        ),
    ]
    decision = await llm.structured("route", messages, RouteDecision, max_tokens=300)
    if decision.intent == "confirm_quote" and not has_pending_quote:
        # Nothing to confirm: treat it as a new order so the agent asks for details.
        decision = decision.model_copy(update={"intent": "order"})
    return decision
