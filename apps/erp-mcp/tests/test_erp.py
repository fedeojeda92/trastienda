from datetime import date
from decimal import Decimal

import pytest
from mcp import Client
from starlette.testclient import TestClient

from erp_mcp.app import create_app, parse_tokens
from erp_mcp.server import build_server
from erp_mcp.store import ErpStore, OrderLine

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def store() -> ErpStore:
    return ErpStore.load("suministros-bahia")


# --- store ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("sacos de cemento", "CEM-GR-25"),
        ("cemento blanco", "CEM-BL-25"),
        ("placas de pladur", "PLA-BA-13"),
        ("porcelanico 60x60", "AZU-POR-60"),
        ("palé de ladrillo hueco doble", "LAD-HD-24"),
        ("arena lavada", "ARE-LAV-BB"),
        ("sacos de mortero", "MOR-M75-25"),
        ("rollos de tela asfáltica", "IMP-ASF-10"),
    ],
)
def test_search_finds_the_right_product(store: ErpStore, query: str, expected: str) -> None:
    best, _ = store.search_products(query)[0]
    assert best.sku == expected


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        # Real query written by the LLM from a photo: "aire acondicionado" is shared by
        # several products, "instalación" only by one, so IDF must make it win clearly.
        ("instalacion estandar aire acondicionado", "INS-SPL"),
        ("2 instalaciones estándar", "INS-SPL"),
        ("aire acondicionado split 3500 frigorias", "SPL-35-INV"),
        ("metros adicionales de linea frigorifica", "MET-ADI"),
    ],
)
def test_search_prefers_specific_words(query: str, expected: str) -> None:
    results = ErpStore.load("climasur").search_products(query, limit=2)
    best, best_score = results[0]
    second_score = results[1][1] if len(results) > 1 else 0.0
    assert best.sku == expected
    assert best_score - second_score >= 0.04  # clear winner, not "ambiguous"


def test_search_scores_unrelated_text_low(store: ErpStore) -> None:
    results = store.search_products("bicicleta de montaña")
    assert all(score < 0.3 for _, score in results)


def test_customer_discount_is_applied(store: ErpStore) -> None:
    # Construcciones Pérez has 8%: 6.20 * 0.92 = 5.704 -> 5.70
    assert store.unit_price("CEM-GR-25", "C-1001") == Decimal("5.70")
    assert store.unit_price("CEM-GR-25", None) == Decimal("6.20")


def test_create_order_is_idempotent(store: ErpStore) -> None:
    lines = [OrderLine(sku="CEM-GR-25", quantity=Decimal("10"), unit_price_eur=Decimal("5.70"))]
    first, created = store.create_order("C-1001", lines, idempotency_key="k1")
    again, created_again = store.create_order("C-1001", lines, idempotency_key="k1")

    assert created and not created_again
    assert first.id == again.id
    assert first.total_eur == Decimal("57.00")
    assert store.get_product("CEM-GR-25").stock == 410  # type: ignore[union-attr]


def test_create_order_rejects_missing_stock(store: ErpStore) -> None:
    lines = [OrderLine(sku="ADH-C2TE-25", quantity=Decimal("1"), unit_price_eur=Decimal("9"))]
    with pytest.raises(ValueError, match="stock"):
        store.create_order("C-1001", lines, idempotency_key="k2")


def test_overdue_invoices(store: ErpStore) -> None:
    overdue = store.overdue_invoices(date(2026, 12, 23))
    assert {i.id for i in overdue} == {"F-24-1180", "F-24-1102"}


# --- MCP protocol -----------------------------------------------------------


async def test_tools_are_listed_with_annotations(store: ErpStore) -> None:
    async with Client(build_server("suministros-bahia", store)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}

    assert set(tools) == {
        "search_products",
        "get_prices",
        "find_customer",
        "get_order_status",
        "list_overdue_invoices",
        "create_order",
    }
    assert tools["search_products"].annotations.read_only_hint is True  # type: ignore[union-attr]
    assert tools["create_order"].annotations.read_only_hint is False  # type: ignore[union-attr]


async def test_search_over_mcp(store: ErpStore) -> None:
    async with Client(build_server("suministros-bahia", store)) as client:
        result = await client.call_tool("search_products", {"query": "pladur"})

    assert not result.is_error
    assert result.structured_content["matches"][0]["sku"] == "PLA-BA-13"


async def test_order_status_is_only_visible_to_its_customer(store: ErpStore) -> None:
    async with Client(build_server("suministros-bahia", store)) as client:
        own = await client.call_tool(
            "get_order_status", {"order_id": "P-24-0311", "customer_id": "C-1001"}
        )
        other = await client.call_tool(
            "get_order_status", {"order_id": "P-24-0311", "customer_id": "C-1002"}
        )

    assert own.structured_content["found"] is True
    assert other.structured_content["found"] is False


async def test_unknown_sku_is_a_tool_error(store: ErpStore) -> None:
    async with Client(build_server("suministros-bahia", store)) as client:
        result = await client.call_tool("get_prices", {"skus": ["NOPE"]})
    assert result.is_error


# --- HTTP app ---------------------------------------------------------------


def test_parse_tokens() -> None:
    assert parse_tokens("a:1, b:2") == {"a": "1", "b": "2"}
    with pytest.raises(ValueError):
        parse_tokens("a")


def test_endpoints_require_the_tenant_token() -> None:
    app = create_app({"suministros-bahia": "s3cret", "climasur": "other"})
    with TestClient(app) as http:
        assert http.get("/health").json()["tenants"] == ["climasur", "suministros-bahia"]
        assert http.post("/suministros-bahia/mcp", json={}).status_code == 401
        wrong = {"Authorization": "Bearer other"}  # ClimaSur's token on Bahía's ERP
        assert http.post("/suministros-bahia/mcp", json={}, headers=wrong).status_code == 401


def test_erp_screen_shows_data_and_orders_created_through_mcp() -> None:
    app = create_app({"suministros-bahia": "s3cret", "climasur": "other"})
    with TestClient(app) as http:
        page = http.get("/ui/suministros-bahia")
        assert page.status_code == 200
        assert "Construcciones Pérez Ruiz" in page.text  # customers
        assert "CEM-GR-25" in page.text  # catalogue and stock
        assert "vía Trastienda" not in page.text  # no agent orders yet
        assert http.get("/ui/nope").status_code == 404
        assert http.get("/ui", follow_redirects=False).status_code == 307


def test_orders_created_through_mcp_are_tagged(store: ErpStore) -> None:
    lines = [OrderLine(sku="CEM-GR-25", quantity=Decimal("2"), unit_price_eur=Decimal("5.70"))]
    order, _ = store.create_order("C-1001", lines, idempotency_key="k9")
    assert order.source == "mcp"
    assert all(o.source == "erp" for o in store.data.orders if o.id != order.id)
