"""The WhatsApp webhook end to end: Meta (faked) → agent → reply sent back through Meta."""

import json
import os

import httpx
import pytest
from sqlalchemy import select

from app.channels.whatsapp import WhatsAppClient
from app.db.models import Tenant
from app.db.session import system_session
from tests.conftest import extraction
from tests.integration.conftest import FakePlatform
from tests.test_whatsapp import fake_meta, sign, text_payload

pytestmark = [pytest.mark.anyio, pytest.mark.db]

URL = "/api/v1/channels/whatsapp/suministros-bahia/webhook"
SECRET = "meta-app-secret"


@pytest.fixture
async def whatsapp_on(fake: FakePlatform) -> list[dict]:  # type: ignore[type-arg]
    """Configure WhatsApp for Bahía and point the platform at a fake Meta."""
    os.environ.update(
        WA_TOKEN_BAHIA="wa-token", WA_SECRET_BAHIA=SECRET, WA_VERIFY_BAHIA="verify-me"
    )
    async with system_session() as s:
        tenant = await s.scalar(select(Tenant).where(Tenant.slug == "suministros-bahia"))
        assert tenant is not None
        tenant.config = {
            **tenant.config,
            "whatsapp": {
                "phone_number_id": "PHONE-ID",
                "token_env": "WA_TOKEN_BAHIA",
                "app_secret_env": "WA_SECRET_BAHIA",
                "verify_token_env": "WA_VERIFY_BAHIA",
            },
        }
    sent: list[dict] = []  # type: ignore[type-arg]
    fake.platform.whatsapp = lambda _cfg: WhatsAppClient(
        "wa-token", "PHONE-ID", "https://graph", client=fake_meta(sent)
    )
    return sent


async def test_meta_verification_handshake(
    http: httpx.AsyncClient,
    whatsapp_on: list[dict],  # type: ignore[type-arg]
) -> None:
    ok = await http.get(
        URL,
        params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"},
    )
    assert ok.status_code == 200 and ok.text == "42"
    bad = await http.get(
        URL, params={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "42"}
    )
    assert bad.status_code == 403


async def test_unsigned_or_forged_webhooks_are_rejected(
    http: httpx.AsyncClient,
    whatsapp_on: list[dict],  # type: ignore[type-arg]
) -> None:
    body = json.dumps(text_payload("hola")).encode()
    assert (await http.post(URL, content=body)).status_code == 401
    forged = {"X-Hub-Signature-256": sign("not-the-secret", body)}
    assert (await http.post(URL, content=body, headers=forged)).status_code == 401


async def test_whatsapp_order_gets_a_reply_sent_back_once(
    http: httpx.AsyncClient,
    fake: FakePlatform,
    whatsapp_on: list[dict],  # type: ignore[type-arg]
) -> None:
    fake.script(
        '{"intent": "order", "confidence": 0.9, "summary": "pedido"}',
        extraction([("20 sacos de cemento", "cemento gris saco", 20)]),
        "¡Hecho! Pedido confirmado: 114,00 € más IVA.",
    )
    body = json.dumps(text_payload("Mándame 20 sacos de cemento")).encode()
    headers = {"X-Hub-Signature-256": sign(SECRET, body), "content-type": "application/json"}

    first = await http.post(URL, content=body, headers=headers)
    retried = await http.post(URL, content=body, headers=headers)  # Meta retries the same id

    assert first.status_code == retried.status_code == 200
    assert whatsapp_on == [
        {
            "messaging_product": "whatsapp",
            "to": "34600111222",
            "type": "text",
            "text": {"body": "¡Hecho! Pedido confirmado: 114,00 € más IVA."},
        }
    ]
    orders = fake.stores["suministros-bahia"].data.orders
    assert len(orders) == 3  # 2 seeded + 1: the retry did not create another
