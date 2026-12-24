"""Tracing of agent runs, backed by Langfuse when configured and a no-op otherwise.

The agents only see `Tracer.observe(...)`. That keeps Langfuse an implementation
detail: tests run without it, and swapping vendors touches this file only.
Personal data is masked before export (see app/security/pii.py).
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any, Literal, Protocol

from app.config import get_settings
from app.security.pii import mask_pii

log = logging.getLogger(__name__)

ObservationType = Literal["span", "agent", "tool", "generation", "guardrail", "chain"]


class Observation(Protocol):
    def update(self, **kwargs: Any) -> Any: ...


class _NullObservation:
    def update(self, **kwargs: Any) -> None:
        return None


class Tracer:
    def __init__(self, client: Any | None = None) -> None:
        self._client = client

    @property
    def enabled(self) -> bool:
        return self._client is not None

    @contextmanager
    def trace(
        self,
        name: str,
        *,
        session_id: str,
        user_id: str,
        tags: list[str],
        input: Any = None,
    ) -> Iterator[Observation]:
        """Root observation of one agent run. Groups runs per conversation (session)."""
        if self._client is None:
            yield _NullObservation()
            return
        from langfuse import propagate_attributes

        with (
            propagate_attributes(
                session_id=session_id, user_id=user_id, tags=tags, trace_name=name
            ),
            self._client.start_as_current_observation(
                name=name, as_type="agent", input=input
            ) as root,
        ):
            yield root

    @contextmanager
    def observe(
        self,
        name: str,
        *,
        as_type: ObservationType = "span",
        input: Any = None,
        metadata: Any = None,
        model: str | None = None,
    ) -> Iterator[Observation]:
        if self._client is None:
            yield _NullObservation()
            return
        kwargs: dict[str, Any] = {"name": name, "as_type": as_type, "input": input}
        if metadata is not None:
            kwargs["metadata"] = metadata
        if model is not None:
            kwargs["model"] = model
        with self._client.start_as_current_observation(**kwargs) as obs:
            yield obs

    def current_trace_id(self) -> str | None:
        if self._client is None:
            return None
        trace_id: str | None = self._client.get_current_trace_id()
        return trace_id

    def trace_url(self, trace_id: str) -> str | None:
        if self._client is None:
            return None
        url: str | None = self._client.get_trace_url(trace_id=trace_id)
        return url

    def flush(self) -> None:
        if self._client is not None:
            self._client.flush()


def _mask(*, data: Any, **_: Any) -> Any:
    return mask_pii(data)


@lru_cache
def get_tracer() -> Tracer:
    settings = get_settings()
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        log.info("Langfuse not configured: tracing disabled")
        return Tracer(None)
    from langfuse import Langfuse

    client = Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key.get_secret_value(),
        host=settings.langfuse_host,
        environment=settings.app_env,
        mask=_mask,
    )
    return Tracer(client)
