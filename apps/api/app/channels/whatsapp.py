"""WhatsApp Cloud API adapter (Meta): receive messages from the webhook, send replies.

Inbound: Meta POSTs a JSON webhook signed with the app secret (X-Hub-Signature-256).
We verify the signature, turn each message into an InboundMessage (text, photo or PDF),
and answer 200 at once: the agent runs in the background, because Meta retries
deliveries that are not acknowledged quickly.

Outbound: the agent's reply goes back with POST /{phone_number_id}/messages.

API reference: https://developers.facebook.com/docs/whatsapp/cloud-api
"""

import hashlib
import hmac
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.channels.base import AttachmentError, InboundAttachment, InboundMessage

MEDIA_TYPES = {"image", "document"}


def verify_signature(app_secret: str, body: bytes, header: str | None) -> bool:
    """Meta signs the raw body with HMAC-SHA256 using the app secret."""
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


@dataclass(frozen=True)
class WhatsAppMessage:
    """One incoming message as Meta describes it, before downloading any media."""

    message_id: str
    wa_id: str  # sender's number without '+', as Meta sends it
    name: str | None
    text: str
    media_id: str | None = None
    media_mime: str | None = None
    media_filename: str | None = None


def parse_webhook(payload: dict[str, Any]) -> list[WhatsAppMessage]:
    """Extract the messages from a webhook payload. Statuses (sent, read...) are ignored."""
    found: list[WhatsAppMessage] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            names = {
                c.get("wa_id"): c.get("profile", {}).get("name") for c in value.get("contacts", [])
            }
            for msg in value.get("messages", []):
                kind = msg.get("type")
                sender = msg.get("from", "")
                if kind == "text":
                    text = msg.get("text", {}).get("body", "")
                    found.append(WhatsAppMessage(msg["id"], sender, names.get(sender), text))
                elif kind in MEDIA_TYPES:
                    media = msg.get(kind, {})
                    found.append(
                        WhatsAppMessage(
                            msg["id"],
                            sender,
                            names.get(sender),
                            media.get("caption", ""),
                            media_id=media.get("id"),
                            media_mime=media.get("mime_type"),
                            media_filename=media.get("filename") or f"{kind}-{msg['id']}",
                        )
                    )
                # Other types (audio, location, stickers...) are not handled yet.
    return found


@dataclass
class SeenMessages:
    """Remembers recent message ids so a webhook retried by Meta is processed once.

    In memory and per process: enough for one instance. With several replicas it would
    be a UNIQUE column on the messages table.
    """

    capacity: int = 10_000
    _ids: OrderedDict[str, None] = field(default_factory=OrderedDict)

    def first_time(self, message_id: str) -> bool:
        if message_id in self._ids:
            return False
        self._ids[message_id] = None
        if len(self._ids) > self.capacity:
            self._ids.popitem(last=False)
        return True


class WhatsAppClient:
    def __init__(
        self,
        token: str,
        phone_number_id: str,
        base_url: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._headers = {"Authorization": f"Bearer {token}"}
        self._phone_number_id = phone_number_id
        self._client = client or httpx.AsyncClient(base_url=base_url, timeout=20.0)

    async def send_text(self, to: str, body: str) -> None:
        response = await self._client.post(
            f"/{self._phone_number_id}/messages",
            headers=self._headers,
            json={
                "messaging_product": "whatsapp",
                "to": to,
                "type": "text",
                "text": {"body": body[:4096]},
            },
        )
        response.raise_for_status()

    async def download_media(self, media_id: str, *, max_bytes: int) -> tuple[bytes, str]:
        """Media comes in two steps: ask for a temporary URL, then download it."""
        meta = await self._client.get(f"/{media_id}", headers=self._headers)
        meta.raise_for_status()
        info = meta.json()
        if int(info.get("file_size", 0)) > max_bytes:
            raise AttachmentError("El adjunto es demasiado grande")
        data = await self._client.get(info["url"], headers=self._headers)
        data.raise_for_status()
        return data.content, info.get("mime_type", "")


async def to_inbound(
    msg: WhatsAppMessage, client: WhatsAppClient, *, max_bytes: int
) -> InboundMessage:
    attachments: tuple[InboundAttachment, ...] = ()
    if msg.media_id:
        data, mime = await client.download_media(msg.media_id, max_bytes=max_bytes)
        attachments = (
            InboundAttachment.checked(
                msg.media_filename or "adjunto", msg.media_mime or mime, data, max_bytes=max_bytes
            ),
        )
    return InboundMessage(
        channel="whatsapp",
        contact=f"+{msg.wa_id}",
        contact_name=msg.name,
        text=msg.text.strip(),
        attachments=attachments,
    )
