"""Data the order agent works with, step by step.

extraction (LLM) -> quote lines (ERP) -> quote totals (code) -> decision (policy) -> reply (LLM)
"""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.erp.port import ErpCustomer, ErpOrder, ProductMatch

# --- step 1: what the customer asked for (LLM structured output) -------------


class ExtractedLine(BaseModel):
    description: str = Field(description="El producto tal como lo escribió el cliente")
    search_query: str = Field(
        description="Descripción limpia del producto para buscar en el catálogo, "
        "sin cantidades (ej. 'cemento gris saco 25 kg')"
    )
    quantity: Decimal = Field(gt=0, description="Cantidad en unidades de venta")
    unit: str | None = Field(default=None, description="Unidad mencionada: sacos, palés, m²...")


class OrderExtraction(BaseModel):
    is_order: bool = Field(description="False si el mensaje no pide productos ni servicios")
    request_type: Literal["order", "quote"] = Field(
        description="order si quiere encargarlo ya; quote si solo pregunta precio"
    )
    lines: list[ExtractedLine] = Field(default_factory=list)
    delivery_date: date | None = Field(default=None, description="Fecha de entrega pedida")
    delivery_address: str | None = None
    customer_name: str | None = None
    notes: str | None = Field(default=None, description="Indicaciones de entrega u otras notas")
    unclear_points: list[str] = Field(
        default_factory=list, description="Dudas que habría que preguntar al cliente"
    )


# --- step 2-3: the quote, built from ERP data (never from the LLM) ----------

LineStatus = Literal["ok", "ambiguous", "not_found", "no_stock", "partial_stock"]


class QuoteLine(BaseModel):
    description: str
    quantity: Decimal
    status: LineStatus
    sku: str | None = None
    product_name: str | None = None
    unit: str | None = None
    unit_price_eur: Decimal | None = None
    line_total_eur: Decimal | None = None
    stock: int | None = None
    match_score: float = 0.0
    alternatives: list[ProductMatch] = Field(default_factory=list)


class Quote(BaseModel):
    lines: list[QuoteLine]
    subtotal_eur: Decimal
    vat_rate: Decimal
    vat_eur: Decimal
    total_eur: Decimal

    @property
    def priced_lines(self) -> list[QuoteLine]:
        return [ln for ln in self.lines if ln.sku is not None and ln.unit_price_eur is not None]


# --- step 4: what to do with it (deterministic policy) ----------------------

Action = Literal["auto_confirm", "needs_approval", "needs_clarification", "send_quote"]


class Decision(BaseModel):
    action: Action
    reasons: list[str] = Field(default_factory=list)


# --- result of the whole run ------------------------------------------------

Outcome = Literal[
    "confirmed",
    "pending_approval",
    "needs_clarification",
    "quote_sent",
    "not_an_order",
    "error",
]


class OrderRunResult(BaseModel):
    outcome: Outcome
    reply: str
    extraction: OrderExtraction | None = None
    quote: Quote | None = None
    decision: Decision | None = None
    customer: ErpCustomer | None = None
    erp_order: ErpOrder | None = None
    tool_calls: list[str] = Field(default_factory=list)
    guardrail_flags: list[str] = Field(default_factory=list)
    error: str | None = None
