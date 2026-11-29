"""The single call path for every AI capability (port of apps/server/src/ai/invoke.ts)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from ._js import js_round
from .abort import AbortController, AbortSignal, race
from .errors import ProviderCallError
from .registry import AiProviderRegistry
from .schema import OutputSchema, validate_output
from .types import (
    AdapterOutput,
    AiCapability,
    AiLogger,
    CallContext,
    CallMeta,
    ConsentProof,
    ProviderError,
    ProviderErrorCode,
    ProviderResult,
)


@dataclass(frozen=True)
class RetryPolicy:
    #: Total attempts including the first (1 = no retry).
    attempts: int
    base_delay_ms: int | float
    max_delay_ms: int | float


NO_RETRY = RetryPolicy(attempts=1, base_delay_ms=0, max_delay_ms=0)

#: ``sleep(ms, signal)``: injected for tests; raising means "cancelled".
Sleep = Callable[[float, AbortSignal | None], Awaitable[None]]

RETRYABLE: frozenset[ProviderErrorCode] = frozenset(
    {"timeout", "upstream_failed", "rate_limited", "invalid_output"}
)


async def default_sleep(ms: float, signal: AbortSignal | None = None) -> None:
    if signal is not None and signal.aborted:
        raise ProviderCallError("cancelled", "cancelled")
    try:
        await race(asyncio.sleep(ms / 1000), signal)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - race() raises the abort reason, whatever its type
        # (KeyboardInterrupt/SystemExit are not abort reasons and now propagate)
        raise ProviderCallError("cancelled", "cancelled") from None


def backoff_delay(policy: RetryPolicy, attempt: int, retry_after_ms: float | None = None) -> float:
    """Exponential backoff; a provider Retry-After wins when it is longer."""
    exp = min(policy.max_delay_ms, policy.base_delay_ms * 2 ** (attempt - 1))
    return max(exp, retry_after_ms) if retry_after_ms is not None else exp


def worst_case_call_ms(timeout_ms: float, policy: RetryPolicy) -> float:
    """Longest time one invoke_capability call can take under ``policy``: every attempt timing
    out plus every backoff (Retry-After beyond max_delay_ms ends retrying, so delays are capped).
    Leases on work that makes AI calls are derived from this, so a slow-but-alive call is never
    mistaken for a crashed one."""
    attempts = max(1, policy.attempts)
    total = attempts * timeout_ms
    for a in range(1, attempts):
        total += backoff_delay(policy, a)
    return total


@dataclass
class _Failure:
    code: ProviderErrorCode
    message: str
    retry_after_ms: int | None = None


def _usage_of(raw: Any) -> tuple[Any, Any, Any]:
    """(output, input_tokens, output_tokens) of an AdapterOutput (or ``{output, usage}`` dict)."""
    if isinstance(raw, AdapterOutput):
        usage = raw.usage
        return raw.output, getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None)
    if isinstance(raw, Mapping) and "output" in raw:
        usage = raw.get("usage") or {}
        return raw["output"], usage.get("inputTokens"), usage.get("outputTokens")
    raise TypeError("adapter returned an invalid result")


def _issues(err: ValidationError) -> tuple[list[str], list[str]]:
    errors = err.errors(include_url=False, include_input=False, include_context=False)
    codes = [e["type"] for e in errors]
    paths = [".".join(str(p) for p in e["loc"]) for e in errors][:12]
    return codes, paths


async def _attempt(
    adapter: Any,
    input: Mapping[str, Any],  # noqa: A002
    *,
    timeout_ms: float,
    output_schema: OutputSchema,
    logger: AiLogger,
    consent: ConsentProof,
    signal: AbortSignal | None,
    validate: Callable[[Any], str | None] | None,
) -> tuple[bool, Any, _Failure | None]:
    d = adapter.descriptor
    controller = AbortController()
    loop = asyncio.get_running_loop()
    timer = loop.call_later(
        max(0.0, timeout_ms) / 1000,
        controller.abort,
        ProviderCallError("timeout", "The provider did not answer in time."),
    )

    def on_outer_abort(_reason: Any = None) -> None:
        controller.abort(ProviderCallError("cancelled", "Cancelled."))

    if signal is not None:
        if signal.aborted:
            on_outer_abort()
        else:
            signal.add_listener(on_outer_abort)
    try:
        raw = await race(
            adapter.run(input, CallContext(signal=controller.signal, consent=consent)),
            controller.signal,
        )
        output, in_tok, out_tok = _usage_of(raw)
        usage: dict[str, Any] = {}
        if in_tok is not None:
            usage["input_tokens"] = in_tok
        if out_tok is not None:
            usage["output_tokens"] = out_tok
        try:
            value = validate_output(output_schema, output)
        except ValidationError as err:
            codes, paths = _issues(err)
            logger.warning(
                "ai output rejected",
                capability=d.capability,
                providerId=d.provider_id,
                model=d.model,
                validation="schema",
                issueCodes=codes,
                issuePaths=paths,
            )
            return False, None, _Failure(
                "invalid_output", "The provider returned output that failed validation."
            )
        reason = validate(value) if validate is not None else None
        if reason:
            logger.warning(
                "ai output rejected",
                capability=d.capability,
                providerId=d.provider_id,
                model=d.model,
                validation="semantic",
                reason=reason,
            )
            return False, None, _Failure("invalid_output", reason)
        return True, (value, usage), None
    except ProviderCallError as err:
        return False, None, _Failure(err.code, err.message, err.retry_after_ms)
    except Exception:  # noqa: BLE001 - never leak provider messages
        return False, None, _Failure("upstream_failed", "The provider call failed.")
    finally:
        timer.cancel()
        if signal is not None:
            signal.remove_listener(on_outer_abort)


async def invoke_capability(
    registry: AiProviderRegistry,
    capability: AiCapability,
    input: Mapping[str, Any],  # noqa: A002
    *,
    timeout_ms: float,
    output_schema: OutputSchema,
    logger: AiLogger,
    consent: ConsentProof | Mapping[str, Any] | None,
    signal: AbortSignal | None = None,
    validate: Callable[[Any], str | None] | None = None,
    retry: RetryPolicy | None = None,
    sleep: Sleep | None = None,
) -> ProviderResult[Any]:
    """The single path through which business code calls any AI capability. It applies,
    uniformly: consent checks, per-attempt timeouts, cancellation, strict output validation,
    bounded retries with backoff (respecting rate-limit Retry-After) and metadata-only logging.

    * ``timeout_ms``: hard per-attempt timeout.
    * ``output_schema``: strict pydantic schema (``contracts.py``); never clamped or repaired.
      The result ``value`` is the validated output as a plain dict.
    * ``consent``: interview consent; checked before any adapter is called.
    * ``signal``: outer cancellation, e.g. consent withdrawn while a job runs.
    * ``validate(value)``: semantic checks after the schema; return a short reason to reject the
      output as invalid_output (retried like any invalid output), or None to accept.
    * ``sleep(ms, signal)``: injected for tests (it may also accept just ``ms``).
    """
    adapter = registry.get(capability)
    d = adapter.descriptor
    policy = retry or NO_RETRY
    started = time.perf_counter()
    attempts = 0

    def meta(input_tokens: Any = None, output_tokens: Any = None) -> CallMeta:
        return CallMeta(
            provider_id=d.provider_id,
            model=d.model,
            prompt_version=d.prompt_version,
            latency_ms=js_round((time.perf_counter() - started) * 1000),
            attempts=attempts,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    def fail(code: ProviderErrorCode, message: str, m: CallMeta) -> ProviderResult[Any]:
        logger.warning(
            "ai call failed",
            capability=capability,
            providerId=d.provider_id,
            model=d.model,
            latencyMs=m.latency_ms,
            attempts=m.attempts,
            errorCode=code,
        )
        return ProviderResult(ok=False, meta=m, error=ProviderError(code, message))

    if not consent or consent.get("purpose") != "assessment":
        return fail(
            "consent_missing", "Interview consent is required before AI processing.", meta()
        )

    last = _Failure("upstream_failed", "The provider call failed.")
    while attempts < max(1, policy.attempts):
        attempts += 1
        ok, payload, failure = await _attempt(
            adapter,
            input,
            timeout_ms=timeout_ms,
            output_schema=output_schema,
            logger=logger,
            consent=consent,  # type: ignore[arg-type]
            signal=signal,
            validate=validate,
        )
        if ok:
            value, usage = payload
            m = meta(usage.get("input_tokens"), usage.get("output_tokens"))
            logger.info(
                "ai call succeeded",
                capability=capability,
                providerId=d.provider_id,
                model=d.model,
                promptVersion=d.prompt_version,
                latencyMs=m.latency_ms,
                attempts=attempts,
                inputTokens=m.input_tokens,
                outputTokens=m.output_tokens,
            )
            return ProviderResult(ok=True, meta=m, value=value)
        assert failure is not None
        last = failure
        if last.code not in RETRYABLE or attempts >= policy.attempts:
            break
        delay = backoff_delay(policy, attempts, last.retry_after_ms)
        if last.retry_after_ms is not None and last.retry_after_ms > policy.max_delay_ms:
            break
        logger.warning(
            "ai call retrying",
            capability=capability,
            providerId=d.provider_id,
            model=d.model,
            attempts=attempts,
            errorCode=last.code,
            retryInMs=delay,
        )
        try:
            await _call_sleep(sleep, delay, signal)
        except asyncio.CancelledError:
            raise
        except BaseException:  # noqa: BLE001
            return fail("cancelled", "Cancelled.", meta())
    return fail(last.code, last.message, meta())


async def _call_sleep(sleep: Sleep | None, ms: float, signal: AbortSignal | None) -> None:
    if sleep is None:
        await default_sleep(ms, signal)
        return
    try:
        result = sleep(ms, signal)
    except TypeError:
        result = sleep(ms)  # type: ignore[call-arg]
    await result
