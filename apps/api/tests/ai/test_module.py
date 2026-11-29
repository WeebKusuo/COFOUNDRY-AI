"""Wiring of the AI/speech/judge infrastructure (apps/server/src/index.ts semantics)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cofoundry_api.ai import AiConfigError, AiProviderRegistry, create_mock_adapters
from cofoundry_api.ai.module import AiCallSettings, setup
from cofoundry_api.coding import DisabledJudge, MockJudge, create_mock_judge
from cofoundry_api.speech import DisabledSpeechServices, MockSpeechServices, create_mock_speech_services


def container(settings, **overrides):
    return SimpleNamespace(settings=settings, overrides=overrides)


def test_defaults_are_disabled(settings_factory):
    c = container(settings_factory())
    setup(c)
    assert isinstance(c.ai, AiProviderRegistry)
    assert c.ai.all_enabled() is False
    assert isinstance(c.speech, DisabledSpeechServices)
    assert isinstance(c.judge, DisabledJudge)
    assert c.ai_call == AiCallSettings(
        timeout_ms=c.settings.llm.timeout_ms, max_attempts=c.settings.llm.max_attempts
    )


def test_mock_providers_from_configuration(settings_factory):
    c = container(
        settings_factory(
            LLM_PROVIDER="mock", SPEECH_PROVIDER="mock", CODE_EXECUTION_PROVIDER="mock",
            LLM_TIMEOUT_MS="1234", LLM_MAX_ATTEMPTS="2",
        )
    )
    setup(c)
    assert c.ai.all_enabled() is True
    assert c.ai.disclosed_providers() == ["mock:mock-deterministic-v1"]
    assert isinstance(c.speech, MockSpeechServices)
    assert isinstance(c.judge, MockJudge)
    assert c.ai_call == AiCallSettings(timeout_ms=1234, max_attempts=2)


def test_unknown_provider_label_is_a_startup_error(settings_factory):
    s = settings_factory(
        LLM_PROVIDER="gpt-magic", LLM_INTERVIEWER_MODEL="m", LLM_EVALUATOR_MODEL="m",
        LLM_API_KEY="k",
    )
    with pytest.raises(AiConfigError, match="Unknown LLM_PROVIDER"):
        setup(container(s))


def test_groq_over_plain_http_is_allowed_only_outside_production_on_loopback(settings_factory):
    s = settings_factory(
        LLM_PROVIDER="openai-compatible", LLM_INTERVIEWER_MODEL="m", LLM_EVALUATOR_MODEL="e",
        LLM_API_KEY="k", LLM_BASE_URL="http://localhost:8000/v1",
    )
    c = container(s)
    setup(c)
    assert c.ai.get("code_review").descriptor.model == "e"


def test_overrides_replace_the_configured_objects(settings_factory):
    ai = AiProviderRegistry(create_mock_adapters())
    speech = create_mock_speech_services()
    judge = create_mock_judge()
    call = AiCallSettings(timeout_ms=10, max_attempts=1)
    c = container(settings_factory(), ai=ai, speech=speech, judge=judge, ai_call=call)
    setup(c)
    assert c.ai is ai and c.speech is speech and c.judge is judge and c.ai_call is call


def test_module_has_no_router():
    from cofoundry_api.ai import module

    assert module.router is None
