"""AI provider registry, speech services and code judge (infrastructure only, no routes).

``setup(container)`` resolves everything up front exactly like apps/server/src/index.ts, so an
unknown ``LLM_PROVIDER`` label (or an unsafe/incomplete provider configuration) fails STARTUP
with ``AiConfigError``, not a later request. It attaches:

* ``container.ai``      — ``AiProviderRegistry`` (``cofoundry_api.ai``)
* ``container.ai_call`` — ``AiCallSettings(timeout_ms, max_attempts)`` from LLM_TIMEOUT_MS /
  LLM_MAX_ATTEMPTS (TS ``aiCall = {timeoutMs, maxAttempts}``)
* ``container.speech``  — speech services (``cofoundry_api.speech``: ``.stt``, ``.tts``, ``.health``)
* ``container.judge``   — code judge (``cofoundry_api.coding``: ``.available``, ``.execute``...)

Test overrides (``Container(..., overrides={...})`` / ``make_app(overrides={...})``); each key
replaces the configured object as-is:

* ``"ai"``      — an ``AiProviderRegistry`` (e.g. ``AiProviderRegistry(create_mock_adapters())``
  or one with custom ``CallableAdapter`` doubles)
* ``"ai_call"`` — an ``AiCallSettings``
* ``"speech"``  — speech services (e.g. ``create_mock_speech_services(script)``)
* ``"judge"``   — a ``CodeJudge`` (e.g. ``create_mock_judge(...)``, ``create_reference_mock_judge()``)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..coding import create_code_judge
from ..core.logs import get_logger
from ..speech import create_speech_services
from .registry import create_ai_registry
from .types import AiProviderSettings

log = get_logger("ai")

router = None


@dataclass(frozen=True)
class AiCallSettings:
    """Per-call settings for invoke_capability (TS ``aiCall``)."""

    timeout_ms: int
    max_attempts: int


def setup(container: Any) -> None:
    settings = container.settings
    overrides = getattr(container, "overrides", None) or {}

    ai = overrides.get("ai")
    if ai is None:
        llm = settings.llm
        ai = create_ai_registry(
            AiProviderSettings(
                provider=llm.provider,
                interviewer_model=llm.interviewer_model,
                evaluator_model=llm.evaluator_model,
                api_key=llm.api_key,
                base_url=llm.base_url,
                allow_insecure_http=not settings.is_production,
            )
        )
    speech = overrides.get("speech")
    if speech is None:
        speech = create_speech_services(settings.speech)
    judge = overrides.get("judge")
    if judge is None:
        judge = create_code_judge(settings.code_execution)
    if not judge.available:
        log.warning("code execution is DISABLED: no secure sandbox (Judge0) configured")
    log.info(
        "ai providers resolved",
        providers=[f"{d.capability}={d.provider_id}" for d in ai.describe()],
    )
    ai_call = overrides.get("ai_call") or AiCallSettings(
        timeout_ms=settings.llm.timeout_ms, max_attempts=settings.llm.max_attempts
    )

    container.ai = ai
    container.ai_call = ai_call
    container.speech = speech
    container.judge = judge
