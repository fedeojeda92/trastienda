"""Anthropic Claude via the Messages API, called with plain HTTP to understand what happens.

API docs: https://docs.claude.com/en/api/messages
"""

import json
from collections.abc import Iterator, Sequence
from typing import Any

import httpx

from app.llm.base import split_system
from app.llm.errors import ProviderError
from app.llm.http import post_json, stream_post
from app.llm.types import Completion, Message, Usage

API_VERSION = "2026-10-21"


def _content(message: Message) -> str | list[dict[str, Any]]:
    """Plain text, or content blocks when the message carries images or PDFs."""
    if not message.attachments:
        return message.content
    blocks: list[dict[str, Any]] = []
    for a in message.attachments:
        kind = "document" if a.mime_type == "application/pdf" else "image"
        source = {"type": "base64", "media_type": a.mime_type, "data": a.data_base64}
        blocks.append({"type": kind, "source": source})
    blocks.append({"type": "text", "text": message.content})
    return blocks


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self,
        api_key: str,
        model: str = "claude-haiku-5-5",
        base_url: str = "https://api.anthropic.com",
        client: httpx.Client | None = None,
        timeout: float = 120.0,
    ) -> None:
        if not api_key:
            raise ValueError("AnthropicProvider needs an API key (set ANTHROPIC_API_KEY).")
        self._headers = {
            "x-api-key": api_key,
            "anthropic-version": API_VERSION,
            "content-type": "application/json",
        }
        self.model = model
        self._client = client or httpx.Client(base_url=base_url, timeout=timeout)

    def complete(self, messages: Sequence[Message], max_tokens: int = 1024) -> Completion:
        system, rest = split_system(messages)
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [{"role": m.role, "content": _content(m)} for m in rest],
        }
        if system:
            body["system"] = system

        data = post_json(self.name, self._client, "/v1/messages", json=body, headers=self._headers)

        text = "".join(b["text"] for b in data["content"] if b["type"] == "text")
        usage = data.get("usage", {})
        return Completion(
            text=text,
            provider=self.name,
            model=self.model,
            usage=Usage(
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
            ),
            stop_reason=data.get("stop_reason"),
        )

    def stream(self, messages: Sequence[Message], max_tokens: int = 1024) -> Iterator[str]:
        system, rest = split_system(messages)
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [{"role": m.role, "content": _content(m)} for m in rest],
            "stream": True,
        }
        if system:
            body["system"] = system

        with stream_post(
            self.name, self._client, "/v1/messages", json=body, headers=self._headers
        ) as response:
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:].strip())
                kind = event.get("type")

                if kind == "content_block_delta" and event["delta"].get("type") == "text_delta":
                    yield event["delta"]["text"]
                elif kind == "error":
                    error = event.get("error", {})
                    raise ProviderError(
                        self.name,
                        error.get("message", "stream error"),
                        retryable=error.get("type") == "overloaded_error",
                    )
                elif kind == "message_stop":
                    return
