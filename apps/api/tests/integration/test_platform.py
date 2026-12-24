"""The platform end to end over HTTP, with Postgres RLS doing the tenant isolation."""

import json
import uuid

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db.models import Conversation
from app.db.session import tenant_session
from tests.conftest import KNOWN_PHONE, extraction
from tests.integration.conftest import KEYS, FakePlatform, login, tenant_id

pytestmark = [pytest.mark.anyio, pytest.mark.db]

BAHIA_URL = "/api/v1/channels/webchat/suministros-bahia/messages"


def routed(intent: str) -> str:
    return json.dumps({"intent": intent, "confidence": 0.95, "summary": "pedido de material"})


def send(
    http: httpx.AsyncClient, text_: str, *, contact: str = KNOWN_PHONE, key: str | None = None
):  # type: ignore[no-untyped-def]
    return http.post(
        BAHIA_URL,
        json={"contact": contact, "text": text_},
        headers={"X-Channel-Key": key or KEYS["suministros-bahia"]},
    )


# --- Row Level Security -----------------------------------------------------


async def test_a_tenant_cannot_see_another_tenants_rows() -> None:
    bahia, climasur = await tenant_id("suministros-bahia"), await tenant_id("climasur")
    async with tenant_session(bahia) as s:
        s.add(Conversation(id=uuid.uuid4(), tenant_id=bahia, channel="webchat", contact="+341"))

    async with tenant_session(climasur) as s:
        # No WHERE tenant_id = ... on purpose: Postgres filters it.
        rows = (await s.scalars(select(Conversation))).all()
    assert rows == []


async def test_a_tenant_cannot_write_rows_for_another_tenant() -> None:
    bahia, climasur = await tenant_id("suministros-bahia"), await tenant_id("climasur")
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(climasur) as s:
            s.add(Conversation(id=uuid.uuid4(), tenant_id=bahia, channel="webchat", contact="+3"))


async def test_without_tenant_context_nothing_is_visible() -> None:
    bahia = await tenant_id("suministros-bahia")
    async with tenant_session(bahia) as s:
        s.add(Conversation(id=uuid.uuid4(), tenant_id=bahia, channel="webchat", contact="+349"))
        await s.flush()
        await s.execute(text("SELECT set_config('app.tenant_id', '', true)"))
        assert (await s.scalars(select(Conversation))).all() == []  # fails closed


# --- channel -> agent -> ERP ------------------------------------------------


async def test_wrong_channel_key_is_rejected(http: httpx.AsyncClient) -> None:
    r = await send(http, "hola", key="wrong")
    assert r.status_code == 401


async def test_small_order_is_confirmed_in_the_erp(
    http: httpx.AsyncClient, fake: FakePlatform
) -> None:
    fake.script(
        routed("order"),
        extraction([("20 sacos de cemento", "cemento gris saco", 20)]),
        "¡Hecho! Pedido confirmado: 114,00 € más IVA.",
    )
    r = await send(http, "Mándame 20 sacos de cemento")

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["outcome"] == "confirmed"
    assert len(fake.stores["suministros-bahia"].data.orders) == 3  # 2 seeded + this one

    await login(http, "mostrador@suministrosbahia.example")
    conv = (await http.get(f"/api/v1/conversations/{body['conversation_id']}")).json()
    assert [m["sender"] for m in conv["messages"]] == ["customer", "agent"]
    assert conv["conversation"]["erp_customer_id"] == "C-1001"
    assert conv["runs"][0]["outcome"] == "confirmed"


async def test_big_order_waits_for_approval_and_is_created_once(
    http: httpx.AsyncClient, fake: FakePlatform
) -> None:
    fake.script(
        routed("order"),
        extraction([("3 palés de ladrillo macizo", "ladrillo macizo perforado", 3)]),
        "Recibido, un compañero lo revisa.",
    )
    r = await send(http, "3 palés de ladrillo macizo para el viernes")
    approval_id = r.json()["approval_id"]
    assert r.json()["outcome"] == "pending_approval" and approval_id

    assert (await http.get("/api/v1/approvals")).status_code == 401  # needs login
    await login(http, "mostrador@suministrosbahia.example")
    pending = (await http.get("/api/v1/approvals")).json()
    assert [a["id"] for a in pending] == [approval_id]
    assert any("Importe superior" in reason for reason in pending[0]["reasons"])

    ok = await http.post(f"/api/v1/approvals/{approval_id}/approve")
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "approved"
    again = await http.post(f"/api/v1/approvals/{approval_id}/approve")
    assert again.status_code == 409
    assert len(fake.stores["suministros-bahia"].data.orders) == 3


async def test_other_company_staff_cannot_see_or_approve(
    http: httpx.AsyncClient, fake: FakePlatform
) -> None:
    fake.script(
        routed("order"),
        extraction([("3 palés de ladrillo macizo", "ladrillo macizo perforado", 3)]),
        "Recibido.",
    )
    approval_id = (await send(http, "3 palés de ladrillo macizo")).json()["approval_id"]

    await login(http, "admin@climasur.example")
    assert (await http.get("/api/v1/approvals")).json() == []
    r = await http.post(f"/api/v1/approvals/{approval_id}/approve")
    assert r.status_code == 404  # for ClimaSur, Bahía's approval does not exist


async def test_quote_then_confirmation(http: httpx.AsyncClient, fake: FakePlatform) -> None:
    fake.script(
        routed("quote"),
        extraction([("10 sacos de cemento", "cemento gris saco", 10)], request_type="quote"),
        "Le sale por 57,00 € más IVA. ¿Se lo preparamos?",
    )
    first = (await send(http, "¿Cuánto me salen 10 sacos de cemento?")).json()
    assert first["outcome"] == "quote_sent"

    fake.script(
        routed("confirm_quote"),
        extraction([("10 sacos de cemento", "cemento gris saco", 10)]),
        "¡Hecho! Pedido confirmado.",
    )
    second = (await send(http, "Sí, adelante")).json()
    assert second["outcome"] == "confirmed"
    # The extraction step received the pending quote as context.
    sent = " ".join(m.content for m in fake.llm.calls[1])
    assert "CEM-GR-25" in sent


async def test_urgent_message_is_escalated_without_running_the_order_agent(
    http: httpx.AsyncClient, fake: FakePlatform
) -> None:
    fake.script(routed("urgent"))
    r = (await send(http, "Se ha inundado la obra!!")).json()
    assert r["outcome"] == "escalated"
    assert "guardia" in r["reply"]


async def test_metrics_reflect_the_activity(http: httpx.AsyncClient, fake: FakePlatform) -> None:
    fake.script(
        routed("order"),
        extraction([("20 sacos de cemento", "cemento gris saco", 20)]),
        "Hecho: 114,00 € más IVA.",
    )
    await send(http, "20 sacos de cemento")
    await login(http, "admin@suministrosbahia.example")
    m = (await http.get("/api/v1/metrics")).json()

    assert m["runs"] == 1
    assert m["orders_auto_confirmed"] == 1
    assert m["resolved_without_human_pct"] == 100.0
    assert m["order_value_eur"] == "114.00"


async def test_ready_checks_the_database(http: httpx.AsyncClient) -> None:
    assert (await http.get("/ready")).status_code == 200
