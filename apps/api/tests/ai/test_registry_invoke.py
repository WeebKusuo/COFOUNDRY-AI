"""Port of apps/server/test/ai/registry-invoke.test.ts."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import pytest

from cofoundry_api.ai import (
    AI_CAPABILITIES,
    AbortController,
    AdapterOutput,
    AiConfigError,
    AiProviderRegistry,
    AiProviderSettings,
    CallableAdapter,
    ProviderCallError,
    ProviderDescriptor,
    RetryPolicy,
    StrictModel,
    TokenUsage,
    backoff_delay,
    create_ai_registry,
    invoke_capability,
    worst_case_call_ms,
)
from cofoundry_api.ai.schema import js_int


class CaptureLogger:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    def info(self, msg: str, /, **fields: Any) -> None:
        self.entries.append({"level": "info", "msg": msg, "obj": fields})

    def warning(self, msg: str, /, **fields: Any) -> None:
        self.entries.append({"level": "warn", "msg": msg, "obj": fields})


SECRET_CODE = 'function secret() { return "4f9c-private"; }'
CONSENT = {"purpose": "assessment", "consentRecordId": "c1", "policyVersion": "interview-ai-v1"}
REVIEW_INPUT = {"code": SECRET_CODE}


class ScoreSchema(StrictModel):
    score: js_int(0, 4)


async def no_sleep(ms: float, signal: Any = None) -> None:
    return None


def fake_reviewer(run: Any) -> CallableAdapter:
    return CallableAdapter(
        ProviderDescriptor(
            capability="code_review",
            provider_id="test-double",
            model="test-model-1",
            adapter_version="1",
            prompt_version="code-review-v1",
        ),
        run,
    )


async def call(registry: AiProviderRegistry, **opts: Any):
    kwargs: dict[str, Any] = {
        "timeout_ms": 1000,
        "output_schema": ScoreSchema,
        "logger": CaptureLogger(),
        "consent": CONSENT,
        "sleep": no_sleep,
    }
    kwargs.update(opts)
    return await invoke_capability(registry, "code_review", REVIEW_INPUT, **kwargs)


SETTINGS = AiProviderSettings(provider="disabled")


class TestCreateAiRegistry:
    def test_defaults_every_capability_to_the_disabled_adapter(self):
        registry = create_ai_registry(SETTINGS)
        assert [d.capability for d in registry.describe()] == list(AI_CAPABILITIES)
        for c in AI_CAPABILITIES:
            assert registry.is_enabled(c) is False
        assert registry.all_enabled() is False
        assert registry.disclosed_providers() == []

    def test_has_no_video_emotion_or_audio_characteristics_capability(self):
        for c in AI_CAPABILITIES:
            assert not re.search(r"video|emotion|confiden|nervous|cheat|face|gaze", c)

    def test_fails_on_an_unknown_provider_label_naming_the_known_ones(self):
        with pytest.raises(AiConfigError, match="Known providers: disabled, groq, mock, openai-compatible"):
            create_ai_registry(AiProviderSettings(provider="gpt-magic"))

    def test_builds_groq_adapters_with_separately_configured_models(self):
        registry = create_ai_registry(
            AiProviderSettings(
                provider="groq",
                interviewer_model="llama-3.3-70b-versatile",
                evaluator_model="openai/gpt-oss-120b",
                api_key="gsk_secret",
            )
        )
        d = registry.get("interview_turn").descriptor
        assert (d.provider_id, d.model) == ("groq", "llama-3.3-70b-versatile")
        d = registry.get("answer_evaluation").descriptor
        assert (d.provider_id, d.model) == ("groq", "openai/gpt-oss-120b")
        assert registry.disclosed_providers() == [
            "groq:llama-3.3-70b-versatile",
            "groq:openai/gpt-oss-120b",
        ]
        assert registry.all_enabled() is True
        assert "gsk_secret" not in json.dumps([x.to_dict() for x in registry.describe()])

    def test_mock_provider_enables_everything(self):
        registry = create_ai_registry(AiProviderSettings(provider="mock"))
        assert registry.all_enabled() is True
        assert registry.disclosed_providers() == ["mock:mock-deterministic-v1"]

    def test_refuses_a_real_provider_without_key_or_models_and_plain_http_to_a_remote_host(self):
        with pytest.raises(AiConfigError):
            create_ai_registry(AiProviderSettings(provider="groq"))
        with pytest.raises(AiConfigError, match="LLM_BASE_URL is required"):
            create_ai_registry(
                AiProviderSettings(
                    provider="openai-compatible", api_key="k", interviewer_model="m",
                    evaluator_model="m",
                )
            )
        with pytest.raises(AiConfigError, match="https"):
            create_ai_registry(
                AiProviderSettings(
                    provider="openai-compatible",
                    base_url="http://10.0.0.5:8000/v1",
                    api_key="k",
                    interviewer_model="m",
                    evaluator_model="m",
                    allow_insecure_http=True,
                )
            )
        # Plain http is allowed for loopback only when explicitly enabled.
        create_ai_registry(
            AiProviderSettings(
                provider="openai-compatible", base_url="http://localhost:8000/v1", api_key="k",
                interviewer_model="m", evaluator_model="m", allow_insecure_http=True,
            )
        )
        with pytest.raises(AiConfigError, match="https"):
            create_ai_registry(
                AiProviderSettings(
                    provider="openai-compatible", base_url="http://localhost:8000/v1",
                    api_key="k", interviewer_model="m", evaluator_model="m",
                )
            )
        with pytest.raises(AiConfigError, match="credentials"):
            create_ai_registry(
                AiProviderSettings(
                    provider="groq", base_url="https://u:p@api.example.com/v1", api_key="k",
                    interviewer_model="m", evaluator_model="m",
                )
            )

    def test_rejects_an_adapter_registered_under_the_wrong_capability(self):
        async def run(_input, _ctx):
            return AdapterOutput(output={})

        with pytest.raises(AiConfigError):
            AiProviderRegistry({"answer_evaluation": fake_reviewer(run)})


class TestInvokeCapability:
    async def test_requires_interview_consent_and_never_calls_the_adapter_without_it(self):
        called = False

        async def run(_input, _ctx):
            nonlocal called
            called = True
            return AdapterOutput(output={"score": 1})

        registry = AiProviderRegistry({"code_review": fake_reviewer(run)})
        for consent in (None, {}, {"purpose": "marketing"}):
            result = await call(registry, consent=consent)
            assert result.ok is False
            assert result.error.code == "consent_missing"
        assert called is False

    async def test_reports_disabled_providers_as_a_typed_failure(self):
        result = await call(AiProviderRegistry())
        assert result.ok is False
        assert result.error.code == "disabled"
        assert result.value is None

    async def test_returns_validated_output_with_model_prompt_version_attempts_and_usage(self):
        async def run(_input, _ctx):
            return AdapterOutput(
                output={"score": 3}, usage=TokenUsage(input_tokens=120, output_tokens=30)
            )

        result = await call(AiProviderRegistry({"code_review": fake_reviewer(run)}))
        assert result.ok is True
        assert result.value == {"score": 3}
        m = result.meta
        assert (m.provider_id, m.model, m.prompt_version, m.attempts) == (
            "test-double", "test-model-1", "code-review-v1", 1,
        )
        assert (m.input_tokens, m.output_tokens) == (120, 30)

    @pytest.mark.parametrize(
        "output",
        [{"score": 5}, {"score": -1}, {"score": 2.5}, {"score": 3, "overallScore": 100}, "nope",
         {"score": True}, {"score": "3"}, {}],
    )
    async def test_rejects_invalid_output_without_clamping(self, output):
        async def run(_input, _ctx):
            return AdapterOutput(output=output)

        result = await call(AiProviderRegistry({"code_review": fake_reviewer(run)}))
        assert result.ok is False
        assert result.error.code == "invalid_output"

    async def test_retries_transient_failures_with_backoff_and_succeeds(self):
        n = 0
        delays: list[float] = []

        async def run(_input, _ctx):
            nonlocal n
            n += 1
            if n == 1:
                raise ProviderCallError("upstream_failed", "503")
            if n == 2:
                raise ProviderCallError("rate_limited", "429", retry_after_ms=1500)
            return AdapterOutput(output={"score": 2})

        async def sleep(ms, signal=None):
            delays.append(ms)

        result = await call(
            AiProviderRegistry({"code_review": fake_reviewer(run)}),
            retry=RetryPolicy(attempts=3, base_delay_ms=100, max_delay_ms=5000),
            sleep=sleep,
        )
        assert result.ok is True
        assert result.meta.attempts == 3
        # 100 ms backoff, then the provider's Retry-After (1.5 s) wins over 200 ms.
        assert delays == [100, 1500]

    async def test_stops_retrying_when_retry_after_exceeds_the_maximum_delay(self):
        async def run(_input, _ctx):
            raise ProviderCallError("rate_limited", "429", retry_after_ms=60_000)

        result = await call(
            AiProviderRegistry({"code_review": fake_reviewer(run)}),
            retry=RetryPolicy(attempts=3, base_delay_ms=100, max_delay_ms=5000),
        )
        assert result.ok is False
        assert result.error.code == "rate_limited"
        assert result.meta.attempts == 1

    async def test_does_not_retry_non_transient_failures(self):
        n = 0

        async def run(_input, _ctx):
            nonlocal n
            n += 1
            raise ProviderCallError("disabled", "off")

        await call(
            AiProviderRegistry({"code_review": fake_reviewer(run)}),
            retry=RetryPolicy(attempts=3, base_delay_ms=1, max_delay_ms=1),
        )
        assert n == 1

    async def test_treats_a_failed_semantic_validation_as_invalid_output_and_retries_it(self):
        n = 0

        async def run(_input, _ctx):
            nonlocal n
            n += 1
            return AdapterOutput(output={"score": n})

        result = await call(
            AiProviderRegistry({"code_review": fake_reviewer(run)}),
            validate=lambda v: "too_low" if v["score"] < 2 else None,
            retry=RetryPolicy(attempts=3, base_delay_ms=1, max_delay_ms=1),
        )
        assert result.ok is True
        assert result.value == {"score": 2}
        assert result.meta.attempts == 2

    async def test_semantic_rejection_after_last_attempt_carries_the_reason(self):
        async def run(_input, _ctx):
            return AdapterOutput(output={"score": 0})

        result = await call(
            AiProviderRegistry({"code_review": fake_reviewer(run)}),
            validate=lambda v: "too_low",
        )
        assert result.ok is False
        assert (result.error.code, result.error.message) == ("invalid_output", "too_low")

    def test_computes_exponential_backoff(self):
        p = RetryPolicy(attempts=5, base_delay_ms=100, max_delay_ms=1000)
        assert [backoff_delay(p, a) for a in [1, 2, 3, 4, 5]] == [100, 200, 400, 800, 1000]

    async def test_times_out_a_slow_provider_even_if_it_ignores_the_abort_signal(self):
        async def run(_input, _ctx):
            # shield: cancelling the caller does not stop the inner sleep (ignores the abort).
            await asyncio.shield(asyncio.sleep(0.5))
            return AdapterOutput(output={"score": 1})

        result = await call(AiProviderRegistry({"code_review": fake_reviewer(run)}), timeout_ms=50)
        assert result.ok is False
        assert result.error.code == "timeout"
        assert result.meta.latency_ms < 400

    async def test_cancels_when_the_outer_signal_aborts(self):
        async def run(_input, ctx):
            reason = await ctx.signal.wait()
            raise reason

        outer = AbortController()
        pending = asyncio.ensure_future(
            call(
                AiProviderRegistry({"code_review": fake_reviewer(run)}),
                timeout_ms=5000,
                signal=outer.signal,
            )
        )
        await asyncio.sleep(0.01)
        outer.abort()
        result = await pending
        assert result.ok is False
        assert result.error.code == "cancelled"

    async def test_already_aborted_signal_cancels_before_the_adapter_runs(self):
        called = False

        async def run(_input, _ctx):
            nonlocal called
            called = True
            return AdapterOutput(output={"score": 1})

        outer = AbortController()
        outer.abort()
        result = await call(
            AiProviderRegistry({"code_review": fake_reviewer(run)}), signal=outer.signal
        )
        assert result.error.code == "cancelled"
        assert called is False

    async def test_cancellation_during_backoff_sleep(self):
        outer = AbortController()

        async def run(_input, _ctx):
            outer.abort()
            raise ProviderCallError("upstream_failed", "503")

        result = await invoke_capability(
            AiProviderRegistry({"code_review": fake_reviewer(run)}),
            "code_review",
            REVIEW_INPUT,
            timeout_ms=1000,
            output_schema=ScoreSchema,
            logger=CaptureLogger(),
            consent=CONSENT,
            signal=outer.signal,
            retry=RetryPolicy(attempts=3, base_delay_ms=10_000, max_delay_ms=10_000),
        )
        assert result.error.code == "cancelled"
        assert result.meta.attempts == 1

    async def test_maps_unexpected_adapter_exceptions_to_upstream_failed_without_leaking(self):
        async def run(_input, _ctx):
            raise RuntimeError("401 invalid key sk-abc")

        logger = CaptureLogger()
        result = await call(AiProviderRegistry({"code_review": fake_reviewer(run)}), logger=logger)
        assert result.ok is False
        assert result.error.code == "upstream_failed"
        assert "sk-abc" not in result.error.message
        assert "sk-abc" not in json.dumps(logger.entries, default=str)

    async def test_logs_metadata_only(self):
        async def run(_input, _ctx):
            return AdapterOutput(output={"score": 2})

        logger = CaptureLogger()
        await call(AiProviderRegistry({"code_review": fake_reviewer(run)}), logger=logger)
        assert len(logger.entries) == 1
        assert "4f9c-private" not in json.dumps(logger.entries, default=str)
        assert logger.entries[0]["obj"]["capability"] == "code_review"
        assert logger.entries[0]["obj"]["providerId"] == "test-double"

    async def test_works_with_the_structured_logger(self):
        from cofoundry_api.core.logs import get_logger

        async def run(_input, _ctx):
            raise ProviderCallError("upstream_failed", "x")

        result = await call(
            AiProviderRegistry({"code_review": fake_reviewer(run)}), logger=get_logger("ai-test")
        )
        assert result.error.code == "upstream_failed"


class TestWorstCaseCallMs:
    def test_adds_every_attempt_timeout_and_every_capped_backoff(self):
        assert worst_case_call_ms(
            20_000, RetryPolicy(attempts=3, base_delay_ms=1_000, max_delay_ms=20_000)
        ) == 3 * 20_000 + 1_000 + 2_000
        assert worst_case_call_ms(
            10_000, RetryPolicy(attempts=4, base_delay_ms=5_000, max_delay_ms=8_000)
        ) == 4 * 10_000 + 5_000 + 8_000 + 8_000
        assert worst_case_call_ms(
            5_000, RetryPolicy(attempts=1, base_delay_ms=1_000, max_delay_ms=1_000)
        ) == 5_000
