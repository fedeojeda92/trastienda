"""The LLM gateway: one entry point for the whole platform.

Responsibilities:
- try providers in order (fallback) when one fails,
- retry transient errors with exponential backoff (respecting Retry-After),
- record every call (provider, tokens, cost, latency) for observability.

The gateway itself follows the LLMProvider protocol, so anything that accepts a
provider (structured outputs, agents) accepts the gateway too.
"""

import time
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field

from app.llm.base import LLMProvider
from app.llm.errors import AllProvidersFailedError, ProviderError, RateLimitError
from app.llm.pricing import estimate_cost
from app.llm.types import Completion, Message, Usage


@dataclass(frozen=True)
class CallRecord:
    provider: str
    model: str
    ok: bool
    latency_ms: float
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    error: str | None = None


class LLMGateway:
    name = "gateway"

    def __init__(
        self,
        providers: Sequence[LLMProvider],
        *,
        max_retries: int = 2,
        backoff_base: float = 0.5,
        max_backoff: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.perf_counter,
        max_records: int = 1000,
    ) -> None:
        # `sleep` and `clock` are injected so tests never wait for real.
        if not providers:
            raise ValueError("LLMGateway needs at least one provider")
        self.providers = list(providers)
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.max_backoff = max_backoff
        self._sleep = sleep
        self._clock = clock
        self.records: deque[CallRecord] = deque(maxlen=max_records)
        self._total_cost = 0.0

    @property
    def model(self) -> str:
        """The preferred model (the first provider's)."""
        return self.providers[0].model

    @property
    def total_cost(self) -> float:
        return self._total_cost

    def _wait(self, error: ProviderError, attempt: int) -> float:
        if isinstance(error, RateLimitError) and error.retry_after is not None:
            wait = error.retry_after
        else:
            wait = self.backoff_base * 2**attempt
        return min(wait, self.max_backoff)

    def complete(self, messages: Sequence[Message], max_tokens: int = 1024) -> Completion:
        """Try each provider in order, retrying transient errors; return the first success."""
        errors: list[ProviderError] = []
        for provider in self.providers:
            for attempt in range(self.max_retries + 1):
                start = self._clock()
                try:
                    completion = provider.complete(messages, max_tokens=max_tokens)
                except ProviderError as error:
                    errors.append(error)
                    self.records.append(
                        CallRecord(
                            provider=provider.name,
                            model=provider.model,
                            ok=False,
                            latency_ms=(self._clock() - start) * 1000,
                            error=str(error),
                        )
                    )
                    last_attempt = attempt == self.max_retries
                    if not error.retryable or last_attempt:
                        break
                    self._sleep(self._wait(error, attempt))
                    continue

                cost = estimate_cost(provider.name, completion.model, completion.usage)
                self._total_cost += cost
                self.records.append(
                    CallRecord(
                        provider=provider.name,
                        model=completion.model,
                        ok=True,
                        latency_ms=(self._clock() - start) * 1000,
                        usage=completion.usage,
                        cost_usd=cost,
                    )
                )
                return completion.model_copy(update={"cost_usd": cost})

        raise AllProvidersFailedError(errors)

    def stream(self, messages: Sequence[Message], max_tokens: int = 1024) -> Iterator[str]:
        """Stream from the first provider that starts answering.

        Fallback only applies before the first chunk: once text reached the user,
        switching provider mid-answer would produce a confusing mix.
        """
        errors: list[ProviderError] = []
        for provider in self.providers:
            chunks = provider.stream(messages, max_tokens=max_tokens)
            try:
                first = next(chunks)
            except StopIteration:
                return
            except ProviderError as error:
                errors.append(error)
                continue
            yield first
            yield from chunks
            return
        raise AllProvidersFailedError(errors)
