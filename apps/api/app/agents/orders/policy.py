"""Step 4: decide what happens with the order. Plain code, configured per tenant.

This is where the business rules live, readable by a non-developer and testable
without any LLM. The agent can be wrong about what the customer wrote; it cannot
decide on its own to commit the company to an order it should not.
"""

from app.agents.orders.schemas import Decision, OrderExtraction, Quote
from app.erp.port import ErpCustomer
from app.tenants.config import OrderRules


def decide(
    *,
    extraction: OrderExtraction,
    quote: Quote,
    customer: ErpCustomer | None,
    rules: OrderRules,
    injection_signals: list[str],
) -> Decision:
    unclear = [ln for ln in quote.lines if ln.status in {"ambiguous", "not_found"}]
    if not quote.lines or unclear:
        doubts = [f"No identifico con seguridad: «{ln.description}»" for ln in unclear]
        return Decision(action="needs_clarification", reasons=doubts or ["Pedido sin líneas"])

    if extraction.request_type == "quote":
        return Decision(action="send_quote", reasons=["El cliente pide presupuesto"])

    reasons: list[str] = []
    if injection_signals:
        reasons.append(
            "Mensaje con posibles instrucciones manipuladas: " + ", ".join(injection_signals)
        )
    if customer is None and rules.require_approval_for_unknown_customers:
        reasons.append("Cliente no registrado en el ERP")
    for ln in quote.lines:
        if ln.status == "no_stock":
            reasons.append(f"Sin stock: {ln.product_name}")
        elif ln.status == "partial_stock":
            reasons.append(f"Stock insuficiente: {ln.product_name} ({ln.stock} disponibles)")
    if len(quote.lines) > rules.max_lines:
        reasons.append(f"Pedido con más de {rules.max_lines} líneas")
    if extraction.unclear_points:
        reasons.extend(f"Duda: {p}" for p in extraction.unclear_points)
    if rules.auto_confirm_max_eur is None:
        reasons.append("Este cliente revisa todos los pedidos antes de confirmarlos")
    elif quote.subtotal_eur > rules.auto_confirm_max_eur:
        reasons.append(f"Importe superior a {rules.auto_confirm_max_eur} € sin IVA")

    if reasons:
        return Decision(action="needs_approval", reasons=reasons)
    return Decision(action="auto_confirm", reasons=["Cumple todas las reglas de confirmación"])
