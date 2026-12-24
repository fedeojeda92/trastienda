"""Mask personal data before it leaves our system for third parties (tracing, logs).

The LLM needs the real message to do its job, but an observability vendor does not
need customers' phones, emails or bank accounts (RGPD: data minimisation).
"""

import re
from typing import Any

_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<email>"),
    (re.compile(r"\b[A-Z]{2}\d{2}(?:\s?\d{4}){5}\b"), "<iban>"),
    (re.compile(r"(?:\+34\s?)?\b[6789]\d{2}\s?\d{3}\s?\d{3}\b"), "<phone>"),
    (re.compile(r"\b\d{8}[A-HJ-NP-TV-Z]\b"), "<dni>"),
]


def mask_text(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def mask_pii(data: Any) -> Any:
    """Recursively mask strings inside dicts/lists; leave other values as they are."""
    if isinstance(data, str):
        return mask_text(data)
    if isinstance(data, dict):
        return {k: mask_pii(v) for k, v in data.items()}
    if isinstance(data, list | tuple):
        return [mask_pii(v) for v in data]
    return data
