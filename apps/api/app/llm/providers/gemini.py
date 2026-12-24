"""Google Gemini via the generateContent REST API. Has a free tier, great for pilots.

Gemini reads images and PDFs natively (inline_data parts), which is what lets the
order agent understand a photo of a handwritten order or a quote request in PDF.
API docs: https://ai.google.dev/api/generate-content
"""

from collections.abc import Iterator, Sequence
from typing import Any

import httpx

from app.llm.base import split_system
from app.llm.http import post_json
from app.llm.types import Completion, Message, Usage


def _parts(message: Message) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = [{"text": message.content}]
    for a in message.attachments:
        parts.append({"inline_data": {"mime_type": a.mime_type, "data": a.data_base64}})
    return parts


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        base_url: str = "https://generativelanguage.googleapis.com",
        client: httpx.Client | None = None,
        timeout: float = 120.0,
        temperature: float = 0.2,
    ) -> None:
        if not api_key:
            raise ValueError("GeminiProvider needs an API key (set GEMINI_API_KEY).")
        self._headers = {"x-goog-api-key": api_key, "content-type": "application/json"}
        self.model = model
        self.temperature = temperature
        self._client = client or httpx.Client(base_url=base_url, timeout=timeout)

    def complete(self, messages: Sequence[Message], max_tokens: int = 1024) -> Completion:
        system, rest = split_system(messages)
        body: dict[str, Any] = {
            "contents": [
                {
                    "role": "model" if m.role == "assistant" else "user",
                    "parts": _parts(m),
                }
                for m in rest
            ],
            "generationConfig": {
                "maxOutputTokens": max_tokens,
                "temperature": self.temperature,
            },
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}

        url = f"/v1beta/models/{self.model}:generateContent"
        data = post_json(self.name, self._client, url, json=body, headers=self._headers)

        candidate = data["candidates"][0]
        text = "".join(p.get("text", "") for p in candidate.get("content", {}).get("parts", []))
        usage = data.get("usageMetadata", {})
        return Completion(
            text=text,
            provider=self.name,
            model=self.model,
            usage=Usage(
                input_tokens=usage.get("promptTokenCount", 0),
                # Thinking tokens are billed as output, so they count for cost.
                output_tokens=usage.get("candidatesTokenCount", 0)
                + usage.get("thoughtsTokenCount", 0),
            ),
            stop_reason=candidate.get("finishReason"),
        )

    def stream(self, messages: Sequence[Message], max_tokens: int = 1024) -> Iterator[str]:
        """Single-chunk stream: agents here need the whole answer before acting anyway."""
        yield self.complete(messages, max_tokens).text
