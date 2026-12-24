"""Errors raised by the LLM layer.

The key idea: every error says whether it is worth retrying. A 429 or a 503
usually goes away if you wait; a 400 or a 401 never will.
"""


class LLMError(Exception):
    """Base class for every error in the LLM layer."""


class ProviderError(LLMError):
    def __init__(
        self,
        provider: str,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(f"[{provider}] {message}")
        self.provider = provider
        self.status_code = status_code
        self.retryable = retryable


class RateLimitError(ProviderError):
    """HTTP 429: the provider asks us to slow down."""

    def __init__(self, provider: str, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(provider, message, status_code=429, retryable=True)
        self.retry_after = retry_after


class StructuredOutputError(LLMError):
    """The model never returned JSON that matched the expected schema."""

    def __init__(self, attempts: int, last_error: Exception | None) -> None:
        super().__init__(f"No valid structured output after {attempts} attempts: {last_error}")
        self.attempts = attempts
        self.last_error = last_error


class AllProvidersFailedError(LLMError):
    """Every configured provider failed (after retries)."""

    def __init__(self, errors: list[ProviderError]) -> None:
        detail = "; ".join(str(e) for e in errors) or "no providers configured"
        super().__init__(f"All LLM providers failed: {detail}")
        self.errors = errors
