"""Build providers and the gateway from Settings: the only place that knows every provider."""

from app.config import Settings
from app.llm.base import LLMProvider
from app.llm.fake import FakeProvider
from app.llm.gateway import LLMGateway
from app.llm.providers.anthropic import AnthropicProvider
from app.llm.providers.gemini import GeminiProvider
from app.llm.providers.ollama import OllamaProvider


def build_provider(name: str, settings: Settings) -> LLMProvider:
    if name == "ollama":
        return OllamaProvider(model=settings.ollama_model, base_url=settings.ollama_base_url)

    if name == "anthropic":
        if settings.anthropic_api_key is None:
            raise ValueError("Missing ANTHROPIC_API_KEY to use the 'anthropic' provider.")
        return AnthropicProvider(
            api_key=settings.anthropic_api_key.get_secret_value(),
            model=settings.anthropic_model,
        )

    if name == "gemini":
        if settings.gemini_api_key is None:
            raise ValueError("Missing GEMINI_API_KEY to use the 'gemini' provider.")
        return GeminiProvider(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=settings.gemini_model,
        )

    if name == "fake":
        return FakeProvider(["This is a fake response."])

    raise ValueError(f"Unknown LLM provider: {name!r}")


def build_gateway(settings: Settings) -> LLMGateway:
    names = [n.strip() for n in settings.llm_providers.split(",") if n.strip()]
    providers = [build_provider(n, settings) for n in names]
    return LLMGateway(providers, max_retries=settings.llm_max_retries)
