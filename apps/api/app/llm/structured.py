"""Structured outputs: get data you can trust (validated by Pydantic) instead of free text."""

import json
import re
from collections.abc import Sequence

from pydantic import BaseModel, ValidationError

from app.llm.base import LLMProvider
from app.llm.errors import StructuredOutputError
from app.llm.types import Message

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str) -> str:
    """Pull the JSON out of a model answer (plain, fenced in ```json, or surrounded by text)."""
    text = text.strip()

    match = _FENCE.search(text)
    if match:
        return match.group(1).strip()

    starts = [i for i in (text.find("{"), text.find("[")) if i != -1]
    end = max(text.rfind("}"), text.rfind("]"))
    if not starts or end == -1:
        raise ValueError("No JSON found in the model response")

    return text[min(starts) : end + 1]


def complete_structured[T: BaseModel](
    provider: LLMProvider,
    messages: Sequence[Message],
    schema: type[T],
    *,
    max_retries: int = 2,
    max_tokens: int = 1024,
) -> T:
    """Ask for JSON, validate it with Pydantic and, if invalid, show the model its error.

    The model gets up to `max_retries` chances to fix its answer (self-correction);
    after that, StructuredOutputError.
    """
    instructions = (
        "Respond ONLY with a JSON object that matches this JSON Schema, with no extra text:\n"
        + json.dumps(schema.model_json_schema())
    )
    conversation = [Message(role="system", content=instructions), *messages]
    last_error: Exception | None = None

    for _ in range(max_retries + 1):
        completion = provider.complete(conversation, max_tokens=max_tokens)
        try:
            return schema.model_validate_json(extract_json(completion.text))
        except (ValueError, ValidationError) as error:
            last_error = error
            conversation = [
                *conversation,
                Message(role="assistant", content=completion.text),
                Message(
                    role="user",
                    content=f"Your answer was not valid: {error}. Reply again with only the JSON.",
                ),
            ]

    raise StructuredOutputError(max_retries + 1, last_error)
