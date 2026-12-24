"""The LLM as seen by one agent run: traced, metered, and async-friendly.

Every call becomes a Langfuse `generation` (model, tokens, cost) nested under the
step that made it, and the run accumulates its total tokens and cost so we can
store them next to the business outcome (cost per order, per tenant...).
"""

import asyncio
from collections.abc import Iterator, Sequence

from pydantic import BaseModel

from app.llm.base import LLMProvider
from app.llm.structured import complete_structured
from app.llm.types import Completion, Message, Usage
from app.observability.tracing import Tracer


class MeteredLLM:
    name = "metered"

    def __init__(self, inner: LLMProvider, tracer: Tracer) -> None:
        self._inner = inner
        self._tracer = tracer
        self.usage = Usage()
        self.cost_usd = 0.0
        self.calls = 0

    @property
    def model(self) -> str:
        return self._inner.model

    def complete(self, messages: Sequence[Message], max_tokens: int = 1024) -> Completion:
        # Attachments are not sent to the tracer: only their names and types.
        traced_input = [
            {
                "role": m.role,
                "content": m.content,
                "attachments": [f"{a.filename or 'file'} ({a.mime_type})" for a in m.attachments],
            }
            for m in messages
        ]
        with self._tracer.observe(
            "llm", as_type="generation", input=traced_input, model=self._inner.model
        ) as generation:
            completion = self._inner.complete(messages, max_tokens=max_tokens)
            generation.update(
                output=completion.text,
                model=completion.model,
                usage_details={
                    "input": completion.usage.input_tokens,
                    "output": completion.usage.output_tokens,
                },
                cost_details={"total": completion.cost_usd},
                metadata={"provider": completion.provider},
            )
        self.usage = self.usage + completion.usage
        self.cost_usd += completion.cost_usd
        self.calls += 1
        return completion

    def stream(self, messages: Sequence[Message], max_tokens: int = 1024) -> Iterator[str]:
        yield self.complete(messages, max_tokens).text

    async def structured[T: BaseModel](
        self,
        step: str,
        messages: Sequence[Message],
        schema: type[T],
        max_tokens: int = 2048,
    ) -> T:
        """Validated structured output, run in a worker thread (the gateway is sync)."""
        with self._tracer.observe(step, as_type="chain") as obs:
            result = await asyncio.to_thread(
                lambda: complete_structured(self, messages, schema, max_tokens=max_tokens)
            )
            obs.update(output=result.model_dump(mode="json"))
        return result

    async def text(self, step: str, messages: Sequence[Message], max_tokens: int = 1024) -> str:
        with self._tracer.observe(step, as_type="chain"):
            completion = await asyncio.to_thread(self.complete, messages, max_tokens)
        return completion.text.strip()
