"""How internal values are shown to staff: Spanish labels and colours, in one place."""

from decimal import Decimal
from typing import Any

OUTCOMES: dict[str, tuple[str, str]] = {
    "confirmed": ("Confirmado en el ERP", "ok"),
    "pending_approval": ("Esperando aprobación", "warn"),
    "quote_sent": ("Presupuesto enviado", ""),
    "needs_clarification": ("Pregunta al cliente", ""),
    "not_an_order": ("Pasado a una persona", ""),
    "handoff": ("Pasado a una persona", ""),
    "escalated": ("Urgencia: aviso a guardia", "bad"),
    "error": ("Error técnico", "bad"),
}

INTENTS = {
    "order": "Pedido",
    "quote": "Presupuesto",
    "confirm_quote": "Acepta presupuesto",
    "support": "Consulta",
    "urgent": "Urgencia",
    "billing": "Facturación",
    "other": "Otro",
}

LINE_STATUS: dict[str, tuple[str, str]] = {
    "ok": ("OK", "ok"),
    "ambiguous": ("Dudoso", "warn"),
    "not_found": ("No encontrado", "bad"),
    "no_stock": ("Sin stock", "bad"),
    "partial_stock": ("Stock insuficiente", "warn"),
}

APPROVAL_STATUS: dict[str, tuple[str, str]] = {
    "pending": ("Pendiente", "warn"),
    "approved": ("Aprobado", "ok"),
    "rejected": ("Rechazado", "bad"),
    "failed": ("Falló", "bad"),
}


def outcome_label(value: str) -> str:
    return OUTCOMES.get(value, (value, ""))[0]


def outcome_class(value: str) -> str:
    return OUTCOMES.get(value, (value, ""))[1]


def eur(value: Any) -> str:
    """'1234.5' -> '1.234,50 €' (also accepts Decimal or None)."""
    if value in (None, ""):
        return "—"
    whole, _, cents = f"{Decimal(str(value)):,.2f}".partition(".")
    return f"{whole.replace(',', '.')},{cents} €"


def usd(value: Any) -> str:
    return f"${Decimal(str(value or 0)):.4f}"


def register(env: Any) -> None:
    env.filters.update(
        outcome_label=outcome_label,
        outcome_class=outcome_class,
        intent_label=lambda v: INTENTS.get(v or "", v or "—"),
        line_label=lambda v: LINE_STATUS.get(v, (v, ""))[0],
        line_class=lambda v: LINE_STATUS.get(v, (v, ""))[1],
        approval_label=lambda v: APPROVAL_STATUS.get(v, (v, ""))[0],
        approval_class=lambda v: APPROVAL_STATUS.get(v, (v, ""))[1],
        eur=eur,
        usd=usd,
    )
