"""The normalised message every channel adapter produces.

WhatsApp, email and the web chat all speak different formats; each adapter turns
its payload into an InboundMessage and the rest of the platform never knows which
channel a message came from (adapter pattern). Adding a channel = one new adapter.
"""

import base64
from dataclasses import dataclass, field
from typing import Literal

from app.llm.types import Attachment

Channel = Literal["webchat", "whatsapp", "email"]

CHANNEL_LABELS: dict[str, str] = {"webchat": "chat web", "whatsapp": "WhatsApp", "email": "email"}

# What the agents can read. Anything else is rejected at the edge.
ALLOWED_MIME_TYPES = {"image/jpeg", "image/png", "image/webp", "application/pdf"}


class AttachmentError(ValueError):
    """An attachment was rejected (type not allowed, too big, not valid base64)."""


@dataclass(frozen=True)
class InboundAttachment:
    filename: str
    mime_type: str
    data: bytes = field(repr=False)

    def metadata(self) -> dict[str, object]:
        return {"filename": self.filename, "mime_type": self.mime_type, "size": len(self.data)}

    @classmethod
    def from_base64(
        cls, filename: str, mime_type: str, data_base64: str, *, max_bytes: int
    ) -> "InboundAttachment":
        if mime_type not in ALLOWED_MIME_TYPES:
            raise AttachmentError(f"Tipo de archivo no admitido: {mime_type}")
        try:
            data = base64.b64decode(data_base64, validate=True)
        except ValueError as exc:
            raise AttachmentError("El adjunto no es base64 válido") from exc
        return cls.checked(filename, mime_type, data, max_bytes=max_bytes)

    @classmethod
    def checked(
        cls, filename: str, mime_type: str, data: bytes, *, max_bytes: int
    ) -> "InboundAttachment":
        if mime_type not in ALLOWED_MIME_TYPES:
            raise AttachmentError(f"Tipo de archivo no admitido: {mime_type}")
        if len(data) > max_bytes:
            raise AttachmentError(f"El adjunto supera {max_bytes // (1024 * 1024)} MB")
        if not data:
            raise AttachmentError("Adjunto vacío")
        return cls(filename=filename, mime_type=mime_type, data=data)


@dataclass(frozen=True)
class InboundMessage:
    channel: Channel
    contact: str  # phone in E.164 (+34...) or email
    text: str
    contact_name: str | None = None
    attachments: tuple[InboundAttachment, ...] = ()

    @property
    def channel_label(self) -> str:
        return CHANNEL_LABELS[self.channel]

    def attachment_parts(self) -> tuple[Attachment, ...]:
        return tuple(
            Attachment(
                mime_type=a.mime_type,
                data_base64=base64.b64encode(a.data).decode(),
                filename=a.filename,
            )
            for a in self.attachments
        )
