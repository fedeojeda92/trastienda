"""The MCP server: the only door into one company's ERP.

Read tools are marked read-only; create_order is the single write tool, and it is
idempotent so a retried call never creates a duplicate order.
"""

from datetime import date
from decimal import Decimal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from erp_mcp.store import Customer, ErpStore, Invoice, Order, OrderLine

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)


class ProductMatch(BaseModel):
    sku: str
    name: str
    unit: str
    list_price_eur: Decimal
    stock: int
    score: float


class ProductSearch(BaseModel):
    query: str
    matches: list[ProductMatch]


class PriceItem(BaseModel):
    sku: str
    name: str
    unit: str
    unit_price_eur: Decimal
    stock: int


class PriceList(BaseModel):
    customer_id: str | None
    items: list[PriceItem]


class CustomerLookup(BaseModel):
    found: bool
    customer: Customer | None = None


class OrderResult(BaseModel):
    order: Order
    created: bool


class OrderStatus(BaseModel):
    found: bool
    order: Order | None = None


class OverdueInvoices(BaseModel):
    as_of: date
    invoices: list[Invoice]


def build_server(slug: str, store: ErpStore) -> MCPServer:
    server = MCPServer(
        name=f"erp-{slug}",
        title=f"ERP {store.data.company}",
        instructions=(
            f"Management software of {store.data.company}: catalogue, prices, stock, customers, "
            "orders and invoices. Prices are in EUR, before VAT."
        ),
        version="1.0.0",
    )

    @server.tool(annotations=READ_ONLY)
    def search_products(query: str, limit: int = 5) -> ProductSearch:
        """Search the catalogue with free text (e.g. 'sacos de cemento'). Returns scored matches."""
        found = store.search_products(query, limit=max(1, min(limit, 20)))
        return ProductSearch(
            query=query,
            matches=[
                ProductMatch(
                    sku=p.sku,
                    name=p.name,
                    unit=p.unit,
                    list_price_eur=p.price_eur,
                    stock=p.stock,
                    score=score,
                )
                for p, score in found
            ],
        )

    @server.tool(annotations=READ_ONLY)
    def get_prices(skus: list[str], customer_id: str | None = None) -> PriceList:
        """Net unit prices (customer discount applied) and current stock for the given SKUs."""
        items = []
        for sku in skus:
            product = store.get_product(sku)
            if product is None:
                raise ValueError(f"Unknown SKU: {sku}")
            items.append(
                PriceItem(
                    sku=sku,
                    name=product.name,
                    unit=product.unit,
                    unit_price_eur=store.unit_price(sku, customer_id),
                    stock=product.stock,
                )
            )
        return PriceList(customer_id=customer_id, items=items)

    @server.tool(annotations=READ_ONLY)
    def find_customer(phone: str | None = None, email: str | None = None) -> CustomerLookup:
        """Find a customer by phone (E.164) or email."""
        customer = store.find_customer(phone=phone, email=email)
        return CustomerLookup(found=customer is not None, customer=customer)

    @server.tool(annotations=READ_ONLY)
    def get_order_status(order_id: str, customer_id: str) -> OrderStatus:
        """Status of an order. Only returned if it belongs to the given customer."""
        order = store.get_order(order_id)
        if order is None or order.customer_id != customer_id:
            return OrderStatus(found=False)
        return OrderStatus(found=True, order=order)

    @server.tool(annotations=READ_ONLY)
    def list_overdue_invoices(as_of: date | None = None) -> OverdueInvoices:
        """Unpaid invoices whose due date is before `as_of` (default: today)."""
        day = as_of or date.today()
        return OverdueInvoices(as_of=day, invoices=store.overdue_invoices(day))

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        )
    )
    def create_order(
        customer_id: str,
        lines: list[OrderLine],
        idempotency_key: str,
        delivery_date: date | None = None,
        notes: str | None = None,
    ) -> OrderResult:
        """Create a confirmed order. Same idempotency_key twice returns the same order."""
        order, created = store.create_order(
            customer_id=customer_id,
            lines=lines,
            idempotency_key=idempotency_key,
            delivery_date=delivery_date,
            notes=notes,
        )
        return OrderResult(order=order, created=created)

    return server
