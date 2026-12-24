"""The contract every LLM provider must follow."""

from collections.abc import Iterator, Sequence
from typing import Protocol

from app.llm.types import Completion, Message


class LLMProvider(Protocol):
    """Anything with these attributes and methods is a provider (duck typing, checked by mypy)."""

    @property
    def name(self) -> str: ...

    @property
    def model(self) -> str: ...

    def complete(self, messages: Sequence[Message], max_tokens: int = 1024) -> Completion:
        """Send the conversation and wait for the full answer."""
        ...

    def stream(self, messages: Sequence[Message], max_tokens: int = 1024) -> Iterator[str]:
        """Send the conversation and yield the answer in text chunks as they arrive."""
        ...


def split_system(messages: Sequence[Message]) -> tuple[str | None, list[Message]]:
    """Separate system messages from the conversation.

    Some APIs (Anthropic, Gemini) take the system prompt as a separate field
    instead of a message with role "system".
    """
    system_parts = [m.content for m in messages if m.role == "system"]
    rest = [m for m in messages if m.role != "system"]
    return ("\n\n".join(system_parts) if system_parts else None), rest
