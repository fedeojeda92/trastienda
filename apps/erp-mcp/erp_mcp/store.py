"""In-memory ERP data for one company: catalogue, customers, orders and invoices.

This plays the role of the SME's own management software. Our platform never
touches this data directly: it only talks to it through the MCP tools in server.py.
"""

import difflib
import json
import math
import threading
import unicodedata
from collections.abc import Callable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from pydantic import BaseModel, Field

DATA_DIR = Path(__file__).parent / "data"
CENT = Decimal("0.01")
STOPWORDS = {
    "de",
    "del",
    "la",
    "el",
    "los",
    "las",
    "un",
    "una",
    "para",
    "con",
    "por",
    "y",
    "en",
    "me",
    "mi",
}


class Product(BaseModel):
    sku: str
    name: str
    unit: str
    price_eur: Decimal
    stock: int
    keywords: list[str] = Field(default_factory=list)


class Customer(BaseModel):
    id: str
    name: str
    phone: str | None = None
    email: str | None = None
    discount_pct: Decimal = Decimal("0")
    payment_terms_days: int = 0


class OrderLine(BaseModel):
    sku: str
    quantity: Decimal
    unit_price_eur: Decimal


class Order(BaseModel):
    id: str
    customer_id: str
    status: str
    delivery_date: date | None = None
    total_eur: Decimal
    created_at: date
    lines: list[OrderLine] = Field(default_factory=list)
    notes: str | None = None
    # Who created it: staff in the ERP itself, or an external system through MCP.
    source: str = "erp"


class Invoice(BaseModel):
    id: str
    customer_id: str
    amount_eur: Decimal
    issued: date
    due: date
    paid: bool


class CompanyData(BaseModel):
    company: str
    currency: str = "EUR"
    products: list[Product]
    customers: list[Customer]
    orders: list[Order] = Field(default_factory=list)
    invoices: list[Invoice] = Field(default_factory=list)


def normalize(text: str) -> str:
    """Lowercase and strip accents, so 'Porcelánico' matches 'porcelanico'."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _tokens(text: str) -> set[str]:
    cleaned = "".join(c if c.isalnum() else " " for c in normalize(text))
    return {t for t in cleaned.split() if len(t) > 1 and t not in STOPWORDS}


def same_word(a: str, b: str) -> bool:
    """Tolerates plurals and small endings: 'sacos'~'saco', 'instalaciones'~'instalacion'."""
    if a == b:
        return True
    shorter, longer = sorted((a, b), key=len)
    return len(shorter) >= 4 and longer.startswith(shorter) and len(longer) - len(shorter) <= 2


def _covers(words: set[str], token: str) -> bool:
    return any(same_word(token, w) for w in words)


def product_words(product: Product) -> set[str]:
    return _tokens(product.name) | {t for k in product.keywords for t in _tokens(k)}


def match_score(query: str, product: Product, idf: Callable[[str], float]) -> float:
    """Score in [0, 1]: how well a free-text query describes a product.

    Mostly the share of the query's words found in the product (name + business
    keywords), weighted by IDF so that rare, specific words ('instalación', 'pladur')
    count more than words shared by many products ('aire', 'saco'). Plus a bonus
    for a full keyword phrase and a little fuzzy similarity as a tie-breaker.
    Deterministic and explainable, which matters more here than the last % of recall.
    """
    q_tokens = _tokens(query)
    if not q_tokens:
        return 0.0
    words = product_words(product)
    total = sum(idf(t) for t in q_tokens)
    coverage = sum(idf(t) for t in q_tokens if _covers(words, t)) / total
    if coverage == 0:
        return 0.0

    phrase = 0.0
    for keyword in product.keywords:
        k_tokens = _tokens(keyword)
        if k_tokens and all(_covers(q_tokens, t) for t in k_tokens):
            phrase = 1.0
            break
    fuzzy = difflib.SequenceMatcher(None, normalize(query), normalize(product.name)).ratio()
    return round(min(1.0, 0.7 * coverage + 0.15 * phrase + 0.15 * fuzzy), 3)


class ErpStore:
    """Thread-safe in-memory store for one tenant's ERP."""

    def __init__(self, data: CompanyData) -> None:
        self.data = data
        self._lock = threading.Lock()
        self._by_sku = {p.sku: p for p in data.products}
        self._idempotency: dict[str, str] = {}
        self._words = [product_words(p) for p in data.products]

    @classmethod
    def load(cls, slug: str) -> "ErpStore":
        raw = json.loads((DATA_DIR / f"{slug}.json").read_text(encoding="utf-8"))
        return cls(CompanyData.model_validate(raw))

    # --- read ---------------------------------------------------------------

    def idf(self, token: str) -> float:
        """Inverse document frequency over the catalogue: rarer words weigh more."""
        df = sum(1 for words in self._words if _covers(words, token))
        return math.log((len(self._words) + 1) / (df + 1)) + 1

    def search_products(self, query: str, limit: int = 5) -> list[tuple[Product, float]]:
        scored = [(p, match_score(query, p, self.idf)) for p in self.data.products]
        scored = [(p, s) for p, s in scored if s > 0]
        scored.sort(key=lambda ps: ps[1], reverse=True)
        return scored[:limit]

    def get_product(self, sku: str) -> Product | None:
        return self._by_sku.get(sku)

    def find_customer(self, phone: str | None = None, email: str | None = None) -> Customer | None:
        for c in self.data.customers:
            if phone and c.phone and c.phone.replace(" ", "") == phone.replace(" ", ""):
                return c
            if email and c.email and c.email.lower() == email.lower():
                return c
        return None

    def get_customer(self, customer_id: str) -> Customer | None:
        return next((c for c in self.data.customers if c.id == customer_id), None)

    def unit_price(self, sku: str, customer_id: str | None) -> Decimal:
        """Net unit price for a customer: list price minus the customer's discount."""
        product = self._by_sku[sku]
        customer = self.get_customer(customer_id) if customer_id else None
        discount = customer.discount_pct if customer else Decimal("0")
        net = product.price_eur * (Decimal("100") - discount) / Decimal("100")
        return net.quantize(CENT, rounding=ROUND_HALF_UP)

    def get_order(self, order_id: str) -> Order | None:
        return next((o for o in self.data.orders if o.id == order_id), None)

    def overdue_invoices(self, as_of: date) -> list[Invoice]:
        return [i for i in self.data.invoices if not i.paid and i.due < as_of]

    # --- write --------------------------------------------------------------

    def create_order(
        self,
        customer_id: str,
        lines: list[OrderLine],
        idempotency_key: str,
        delivery_date: date | None = None,
        notes: str | None = None,
        today: date | None = None,
    ) -> tuple[Order, bool]:
        """Create an order. Returns (order, created). Same key twice -> same order, created=False.

        Idempotency matters because the caller (an agent platform) may retry after a timeout:
        without it, a retry would create a duplicate order in the customer's real system.
        """
        with self._lock:
            if idempotency_key in self._idempotency:
                existing = self.get_order(self._idempotency[idempotency_key])
                assert existing is not None
                return existing, False

            if self.get_customer(customer_id) is None:
                raise ValueError(f"Unknown customer {customer_id}")
            for line in lines:
                product = self._by_sku.get(line.sku)
                if product is None:
                    raise ValueError(f"Unknown SKU {line.sku}")
                if product.stock < line.quantity:
                    raise ValueError(f"Not enough stock for {line.sku}")

            for line in lines:
                self._by_sku[line.sku].stock -= int(line.quantity)

            created_on = today or date.today()
            order = Order(
                id=f"P-{created_on:%y}-{len(self.data.orders) + 1001:04d}",
                customer_id=customer_id,
                status="confirmado",
                delivery_date=delivery_date,
                total_eur=sum(
                    ((ln.quantity * ln.unit_price_eur) for ln in lines), Decimal("0")
                ).quantize(CENT),
                created_at=created_on,
                lines=lines,
                notes=notes,
                source="mcp",
            )
            self.data.orders.append(order)
            self._idempotency[idempotency_key] = order.id
            return order, True
