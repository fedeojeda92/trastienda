"""What the agents need from a company's ERP, independent of how we reach it.

Agents depend on this Protocol, not on MCP. Today the only implementation is McpErp;
a client whose ERP has a REST API, or only a CSV export, gets another adapter and
the agents do not change (ports and adapters).
"""

from datetime import date
from decimal import Decimal
from typing import Protocol

from pydantic import BaseModel


class ProductMatch(BaseModel):
    sku: str
    name: str
    unit: str
    list_price_eur: Decimal
    stock: int
    score: float


class PriceItem(BaseModel):
    sku: str
    name: str
    unit: str
    unit_price_eur: Decimal
    stock: int


class ErpCustomer(BaseModel):
    id: str
    name: str
    phone: str | None = None
    email: str | None = None
    discount_pct: Decimal = Decimal(0)
    payment_terms_days: int = 0


class OrderLineIn(BaseModel):
    sku: str
    quantity: Decimal
    unit_price_eur: Decimal


class ErpOrder(BaseModel):
    id: str
    customer_id: str
    status: str
    delivery_date: date | None = None
    total_eur: Decimal
    created_at: date


class CreatedOrder(BaseModel):
    order: ErpOrder
    created: bool


class ErpError(Exception):
    """The ERP refused or failed an operation (unknown SKU, no stock, unreachable...)."""


class ErpPort(Protocol):
    async def search_products(self, query: str, limit: int = 5) -> list[ProductMatch]: ...

    async def get_prices(self, skus: list[str], customer_id: str | None) -> list[PriceItem]: ...

    async def find_customer(
        self, phone: str | None = None, email: str | None = None
    ) -> ErpCustomer | None: ...

    async def create_order(
        self,
        customer_id: str,
        lines: list[OrderLineIn],
        idempotency_key: str,
        delivery_date: date | None = None,
        notes: str | None = None,
    ) -> CreatedOrder: ...
