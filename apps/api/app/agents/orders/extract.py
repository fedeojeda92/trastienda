"""Step 1: turn a message, photo or PDF into a structured order (LLM)."""

from datetime import date

from app.agents.llm import MeteredLLM
from app.agents.orders.schemas import OrderExtraction
from app.llm.types import Attachment, Message
from app.security.injection import UNTRUSTED_INPUT_RULE, wrap_untrusted

SYSTEM = """Eres el asistente de pedidos de {company} ({description}).

Tu única tarea es EXTRAER los datos del pedido o de la petición de presupuesto del cliente.
No calcules precios ni decidas nada: eso lo hace el sistema con los datos del ERP.

Reglas:
- Una línea por producto. Cantidad en unidades de venta (si dice "2 palés de ladrillo",
  quantity=2 y unit="palé"). Si no indica cantidad, usa 1 y añade la duda en unclear_points.
- search_query: el producto descrito de forma limpia para buscarlo en el catálogo.
- Fechas relativas ("el jueves", "mañana") se resuelven respecto a hoy: {today} ({weekday}).
- Si hay una foto o PDF, lee de ahí la lista (puede ser manuscrita o un plano con mediciones).
- No inventes productos ni cantidades que no aparezcan.

{untrusted_rule}"""

WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


async def extract_order(
    llm: MeteredLLM,
    *,
    company: str,
    description: str,
    text: str,
    attachments: tuple[Attachment, ...],
    today: date,
    pending_quote_summary: str | None = None,
) -> OrderExtraction:
    system = SYSTEM.format(
        company=company,
        description=description,
        today=today.isoformat(),
        weekday=WEEKDAYS[today.weekday()],
        untrusted_rule=UNTRUSTED_INPUT_RULE,
    )
    messages = [Message(role="system", content=system)]
    if pending_quote_summary:
        # The customer is confirming a quote: the quote is trusted data from our own system.
        messages.append(
            Message(
                role="system",
                content=(
                    "El cliente está respondiendo a este presupuesto que le enviamos. Si lo "
                    "acepta, extrae sus líneas como pedido (request_type=order), aplicando los "
                    f"cambios que pida:\n{pending_quote_summary}"
                ),
            )
        )
    messages.append(
        Message(
            role="user",
            content=wrap_untrusted(text or "(sin texto)"),
            attachments=attachments,
        )
    )
    return await llm.structured("extract_order", messages, OrderExtraction)
