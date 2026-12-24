"""Ollama: open-source models running locally. Free and unlimited, perfect for development.

API docs: https://github.com/ollama/ollama/blob/main/docs/api.md
"""

import json
from collections.abc import Iterator, Sequence

import httpx

from app.llm.http import post_json, stream_post
from app.llm.types import Completion, Message, Usage


def _message(m: Message) -> dict[str, object]:
    """Ollama takes images (not PDFs) as a base64 list next to the text."""
    out: dict[str, object] = {"role": m.role, "content": m.content}
    images = [a.data_base64 for a in m.attachments if a.mime_type.startswith("image/")]
    if images:
        out["images"] = images
    return out


class OllamaProvider:
    name = "ollama"

    def __init__(
        self,
        model: str = "llama3.2",
        base_url: str = "http://localhost:11434",
        client: httpx.Client | None = None,
        timeout: float = 120.0,
    ) -> None:
        self.model = model
        # Injecting the client lets tests use a fake transport (httpx.MockTransport).
        self._client = client or httpx.Client(base_url=base_url, timeout=timeout)

    def complete(self, messages: Sequence[Message], max_tokens: int = 1024) -> Completion:
        body = {
            "model": self.model,
            "messages": [_message(m) for m in messages],
            "stream": False,
            "options": {"num_predict": max_tokens},
        }
        data = post_json(self.name, self._client, "/api/chat", json=body)
        return Completion(
            text=data["message"]["content"],
            provider=self.name,
            model=self.model,
            usage=Usage(
                input_tokens=data.get("prompt_eval_count", 0),
                output_tokens=data.get("eval_count", 0),
            ),
            stop_reason=data.get("done_reason"),
        )

    def stream(self, messages: Sequence[Message], max_tokens: int = 1024) -> Iterator[str]:
        body = {
            "model": self.model,
            "messages": [_message(m) for m in messages],
            "stream": True,
            "options": {"num_predict": max_tokens},
        }
        with stream_post(self.name, self._client, "/api/chat", json=body) as response:
            for line in response.iter_lines():
                if not line:
                    continue
                data = json.loads(line)
                chunk = data.get("message", {}).get("content", "")
                if chunk:
                    yield chunk
