"""Cost estimation per call.

Prices are USD per million tokens. They change often: check the official pricing
pages before trusting these numbers, and keep this table in one place.
"""

from dataclasses import dataclass

from app.llm.types import Usage


@dataclass(frozen=True)
class Price:
    input_per_mtok: float
    output_per_mtok: float


PRICES: dict[str, Price] = {
    # Anthropic. Source: https://platform.claude.com/docs/en/about-claude/pricing
    # Verified: 2026-12-17
    "claude-haiku-5-5": Price(input_per_mtok=0.10, output_per_mtok=0.50),
    "claude-sonnet-5-5": Price(input_per_mtok=2.00, output_per_mtok=10.00),
    "claude-opus-5-5": Price(input_per_mtok=4.00, output_per_mtok=20.00),
    # Google Gemini, standard paid tier (the free tier costs 0 but has rate limits).
    # Source: https://ai.google.dev/gemini-api/docs/pricing  Verified: 2026-12-23
    "gemini-3.5-flash-lite": Price(input_per_mtok=0.30, output_per_mtok=2.50),
}

# Local models cost nothing per token (you pay with your own hardware).
FREE_PROVIDERS = {"ollama", "fake"}


def estimate_cost(provider: str, model: str, usage: Usage) -> float:
    """USD = tokens * price per million / 1,000,000 (input + output). Unknown models -> 0."""
    if provider in FREE_PROVIDERS:
        return 0.0
    price = PRICES.get(model)
    if price is None:
        return 0.0
    return (
        usage.input_tokens * price.input_per_mtok + usage.output_tokens * price.output_per_mtok
    ) / 1_000_000
