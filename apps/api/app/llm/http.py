"""HTTP helpers shared by the providers: one place to translate failures into ProviderError."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from app.llm.errors import ProviderError, RateLimitError


def to_provider_error(provider: str, response: httpx.Response) -> ProviderError:
    """Map an HTTP error to ProviderError: 429/5xx/408/409 are retryable, other 4xx are not."""
    status = response.status_code
    message = f"HTTP {status}: {response.text[:200]}"

    if status == 429:
        header = response.headers.get("retry-after")
        retry_after = float(header) if header else None
        return RateLimitError(provider, message, retry_after=retry_after)

    retryable = status >= 500 or status in {408, 409}
    return ProviderError(provider, message, status_code=status, retryable=retryable)


def post_json(
    provider: str,
    client: httpx.Client,
    url: str,
    *,
    json: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """POST JSON and return the JSON body; network failures become retryable errors."""
    try:
        response = client.post(url, json=json, headers=headers)
    except httpx.TransportError as exc:
        raise ProviderError(provider, f"Connection failed: {exc}", retryable=True) from exc

    if response.is_error:
        raise to_provider_error(provider, response)
    data: dict[str, Any] = response.json()
    return data


@contextmanager
def stream_post(
    provider: str,
    client: httpx.Client,
    url: str,
    *,
    json: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> Iterator[httpx.Response]:
    """Like post_json, but keeps the connection open to read the response line by line."""
    try:
        with client.stream("POST", url, json=json, headers=headers) as response:
            if response.is_error:
                response.read()
                raise to_provider_error(provider, response)
            yield response
    except httpx.TransportError as exc:
        raise ProviderError(provider, f"Connection failed: {exc}", retryable=True) from exc
