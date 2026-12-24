"""Common types shared by every LLM provider.

Each provider speaks its own HTTP dialect, but the rest of the platform only
ever sees these types. That is what makes switching providers a config change.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["system", "user", "assistant"]


class Attachment(BaseModel):
    """A file sent along with a message: a photo of a handwritten order, a PDF plan..."""

    model_config = ConfigDict(frozen=True)

    mime_type: str
    data_base64: str = Field(repr=False)
    filename: str | None = None


class Message(BaseModel):
    model_config = ConfigDict(frozen=True)

    role: Role
    content: str
    attachments: tuple[Attachment, ...] = ()


class Usage(BaseModel):
    model_config = ConfigDict(frozen=True)

    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
        )


class Completion(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str
    provider: str
    model: str
    usage: Usage = Usage()
    stop_reason: str | None = None
    cost_usd: float = 0.0
