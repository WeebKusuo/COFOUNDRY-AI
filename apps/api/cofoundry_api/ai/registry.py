"""Provider registry and factories (port of apps/server/src/ai/registry.ts).

A factory builds adapters for a provider label from server-side configuration. Each provider
lives in ``ai/adapters/`` with tests and documented licence/hosting terms
(docs/architecture/AI_PROVIDER_ARCHITECTURE.md).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType

from .adapters.disabled import create_disabled_adapter
from .adapters.mock import create_mock_adapters
from .adapters.openai_compatible import create_openai_compatible_adapters
from .errors import AiConfigError
from .types import (
    AI_CAPABILITIES,
    AiCapability,
    AiProviderSettings,
    CapabilityAdapter,
    ProviderDescriptor,
)

ProviderFactory = Callable[[AiProviderSettings], Mapping[AiCapability, CapabilityAdapter]]

GROQ_BASE_URL = "https://api.groq.com/openai/v1"


def _openai_compatible(provider_id: str, default_base_url: str | None) -> ProviderFactory:
    def factory(settings: AiProviderSettings) -> Mapping[AiCapability, CapabilityAdapter]:
        base_url = settings.base_url if settings.base_url is not None else default_base_url
        if not base_url:
            raise AiConfigError(f"LLM_BASE_URL is required for LLM_PROVIDER={provider_id}.")
        if not settings.api_key or not settings.interviewer_model or not settings.evaluator_model:
            raise AiConfigError(
                "LLM_API_KEY, LLM_INTERVIEWER_MODEL and LLM_EVALUATOR_MODEL are required for "
                f"{provider_id}."
            )
        try:
            return create_openai_compatible_adapters(
                provider_id=provider_id,
                base_url=base_url,
                api_key=settings.api_key,
                interviewer_model=settings.interviewer_model,
                evaluator_model=settings.evaluator_model,
                allow_insecure_http=settings.allow_insecure_http,
            )
        except Exception as exc:  # noqa: BLE001
            raise AiConfigError(str(exc)) from exc

    return factory


PROVIDER_FACTORIES: Mapping[str, ProviderFactory] = MappingProxyType(
    {
        "disabled": lambda settings: {},
        # Groq's hosted OpenAI-compatible API serving open-weight models (free tier available).
        "groq": _openai_compatible("groq", GROQ_BASE_URL),
        # Any self-hosted OpenAI-compatible server (vLLM, llama.cpp server, Ollama /v1).
        "openai-compatible": _openai_compatible("openai-compatible", None),
        # Deterministic test double; refused in production by config.py.
        "mock": lambda settings: create_mock_adapters(),
    }
)


class AiProviderRegistry:
    def __init__(self, initial: Mapping[AiCapability, CapabilityAdapter] | None = None) -> None:
        initial = initial or {}
        self._adapters: dict[AiCapability, CapabilityAdapter] = {}
        for capability in AI_CAPABILITIES:
            adapter = initial.get(capability) or create_disabled_adapter(capability)
            if adapter.descriptor.capability != capability:
                raise AiConfigError(
                    f"Adapter {adapter.descriptor.provider_id} declares "
                    f"{adapter.descriptor.capability} but was registered for {capability}."
                )
            self._adapters[capability] = adapter

    def get(self, capability: AiCapability) -> CapabilityAdapter:
        return self._adapters[capability]

    def is_enabled(self, capability: AiCapability) -> bool:
        return self.get(capability).descriptor.provider_id != "disabled"

    def all_enabled(self) -> bool:
        """True when every capability has a provider (the interview needs all of them)."""
        return all(self.is_enabled(c) for c in AI_CAPABILITIES)

    def disclosed_providers(self) -> list[str]:
        """Provider labels disclosed to candidates at consent, e.g.
        "groq:llama-3.3-70b-versatile"."""
        labels: set[str] = set()
        for c in AI_CAPABILITIES:
            d = self.get(c).descriptor
            if d.provider_id != "disabled":
                labels.add(f"{d.provider_id}:{d.model if d.model is not None else 'unknown'}")
        return sorted(labels, key=lambda s: s.encode("utf-16-be"))

    def describe(self) -> list[ProviderDescriptor]:
        """Safe summary for logs and release notes; contains no credentials."""
        return [self.get(c).descriptor for c in AI_CAPABILITIES]


def create_ai_registry(
    config: AiProviderSettings,
    factories: Mapping[str, ProviderFactory] = PROVIDER_FACTORIES,
) -> AiProviderRegistry:
    factory = factories.get(config.provider)
    if factory is None:
        known = ", ".join(sorted(factories, key=lambda s: s.encode("utf-16-be")))
        raise AiConfigError(f'Unknown LLM_PROVIDER "{config.provider}". Known providers: {known}.')
    return AiProviderRegistry(factory(config))
