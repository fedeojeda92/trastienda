"""WhatsApp Cloud API adapter: signatures, webhook parsing, sending and media download."""

import hashlib
import hmac
import json

import httpx
import pytest

from app.channels.whatsapp import (
    SeenMessages,
    WhatsAppClient,
    parse_webhook,
    to_inbound,
    verify_signature,
)

pytestmark = pytest.mark.anyio


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def text_payload(text: str, msg_id: str = "wamid.1", sender: str = "34600111222") -> dict:  # type: ignore[type-arg]
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "contacts": [{"wa_id": sender, "profile": {"name": "Obra Pérez"}}],
                            "messages": [
                                {
                                    "id": msg_id,
                                    "from": sender,
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ]
            }
        ],
    }


def test_signature_must_match_the_raw_body() -> None:
    body = b'{"hello": "meta"}'
    assert verify_signature("app-secret", body, sign("app-secret", body))
    assert not verify_signature("app-secret", body, sign("other-secret", body))
    assert not verify_signature("app-secret", body + b" ", sign("app-secret", body))
    assert not verify_signature("app-secret", body, None)


def test_parse_text_message_with_contact_name() -> None:
    [msg] = parse_webhook(text_payload("20 sacos de cemento"))
    assert (msg.message_id, msg.wa_id, msg.name, msg.text) == (
        "wamid.1",
        "34600111222",
        "Obra Pérez",
        "20 sacos de cemento",
    )


def test_parse_image_and_ignore_status_updates() -> None:
    payload = text_payload("x")
    value = payload["entry"][0]["changes"][0]["value"]
    value["messages"] = [
        {
            "id": "wamid.2",
            "from": "34600111222",
            "type": "image",
            "image": {"id": "media-9", "mime_type": "image/jpeg", "caption": "lo de la obra"},
        },
        {"id": "wamid.3", "from": "34600111222", "type": "sticker", "sticker": {}},
    ]
    value["statuses"] = [{"id": "wamid.0", "status": "read"}]

    [msg] = parse_webhook(payload)
    assert msg.media_id == "media-9" and msg.media_mime == "image/jpeg"
    assert msg.text == "lo de la obra"


def test_seen_messages_only_once() -> None:
    seen = SeenMessages(capacity=2)
    assert seen.first_time("a") and not seen.first_time("a")
    seen.first_time("b")
    seen.first_time("c")  # "a" falls out of the window
    assert seen.first_time("a")


def fake_meta(sent: list[dict]) -> httpx.AsyncClient:  # type: ignore[type-arg]
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer wa-token"
        if request.method == "POST":
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={"messages": [{"id": "wamid.out"}]})
        if request.url.path.endswith("/media-9"):
            return httpx.Response(
                200, json={"url": "https://lookaside.example/f", "mime_type": "image/jpeg"}
            )
        return httpx.Response(200, content=b"\xff\xd8 fake jpeg")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://graph")


async def test_send_text_uses_the_cloud_api_format() -> None:
    sent: list[dict] = []  # type: ignore[type-arg]
    client = WhatsAppClient("wa-token", "PHONE-ID", "https://graph", client=fake_meta(sent))
    await client.send_text("34600111222", "Pedido confirmado")
    assert sent == [
        {
            "messaging_product": "whatsapp",
            "to": "34600111222",
            "type": "text",
            "text": {"body": "Pedido confirmado"},
        }
    ]


async def test_photo_is_downloaded_and_becomes_an_attachment() -> None:
    client = WhatsAppClient("wa-token", "PHONE-ID", "https://graph", client=fake_meta([]))
    payload = text_payload("x")
    payload["entry"][0]["changes"][0]["value"]["messages"] = [
        {
            "id": "wamid.2",
            "from": "34600111222",
            "type": "image",
            "image": {"id": "media-9", "mime_type": "image/jpeg"},
        }
    ]
    [msg] = parse_webhook(payload)
    inbound = await to_inbound(msg, client, max_bytes=1_000_000)

    assert inbound.channel == "whatsapp"
    assert inbound.contact == "+34600111222"  # E.164, like the ERP stores phones
    assert inbound.attachments[0].mime_type == "image/jpeg"
    assert inbound.attachments[0].data == b"\xff\xd8 fake jpeg"
