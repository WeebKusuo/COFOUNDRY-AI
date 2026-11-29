"""Adapter for OpenAI-compatible chat-completion APIs (port of adapters/openai-compatible.ts).

Used for Groq (https://api.groq.com/openai/v1) and for self-hosted servers that expose the same
API (e.g. vLLM or llama.cpp serving an open-weight model). JSON mode is requested where the
model supports it; the reply is parsed as JSON and strict schema validation happens in
invoke_capability.

The base URL and key come only from server configuration. Redirects are refused, responses
are size-capped, and nothing about the request or response body is logged. Calls made while
serving a request carry its ``X-Request-Id`` (``core.logs.outbound_headers``), so a provider-side
log line or a self-hosted model server's log can be matched to the API request.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Mapping
from email.utils import parsedate_to_datetime
from types import MappingProxyType
from typing import Any

import httpx

from ...core.logs import outbound_headers
from .._js import is_js_number, js_parse, js_stringify, js_trim
from ..abort import race
from ..errors import ProviderCallError
from ..prompts import PROMPT_VERSIONS, build_messages
from ..transport.http_json import http_client, is_redirect, parse_url, read_capped
from ..types import (
    AI_CAPABILITIES,
    INTERVIEWER_CAPABILITIES,
    AdapterOutput,
    AiCapability,
    CallContext,
    ProviderDescriptor,
    TokenUsage,
)

OPENAI_COMPATIBLE_ADAPTER_VERSION = "openai-compatible-v1"

MAX_COMPLETION_TOKENS: Mapping[AiCapability, int] = MappingProxyType(
    {
        # GPT-OSS uses part of the completion budget for reasoning tokens.
        "resume_context": 3_000,
        "question_plan": 6_000,
        "interview_turn": 700,
        "coding_task_selection": 200,
        "answer_evaluation": 1_600,
        "communication_evaluation": 1_300,
        "code_review": 1_300,
    }
)

#: Low temperature for evaluation (repeatability); a little variety for questions.
TEMPERATURE: Mapping[AiCapability, float | int] = MappingProxyType(
    {
        "resume_context": 0,
        "question_plan": 0.4,
        "interview_turn": 0.4,
        "coding_task_selection": 0,
        "answer_evaluation": 0,
        "communication_evaluation": 0,
        "code_review": 0,
    }
)

_GPT_OSS = re.compile(r"^openai/gpt-oss(?:-|\Z)", re.IGNORECASE)
_FENCED = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
_JS_DECIMAL = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def supports_json_mode(model: str) -> bool:
    # Groq's GPT-OSS endpoint rejects response_format=json_object with json_validate_failed.
    return not _GPT_OSS.search(model)


def parse_json_content(content: str) -> Any:
    try:
        return js_parse(content)
    except ValueError:
        pass
    m = _FENCED.search(content)
    fenced = m.group(1) if m else None
    if fenced:
        try:
            return js_parse(fenced)
        except ValueError:
            pass  # Try the bounded object extraction below.
    start = content.find("{")
    end = content.rfind("}")
    if start < 0 or end <= start:
        raise ProviderCallError("invalid_output", "Model reply was not valid JSON.")
    try:
        return js_parse(content[start : end + 1])
    except ValueError:
        raise ProviderCallError("invalid_output", "Model reply was not valid JSON.") from None


def parse_retry_after(headers: httpx.Headers) -> int | None:
    raw = headers.get("retry-after")
    if not raw:
        return None
    trimmed = js_trim(raw)
    if _JS_DECIMAL.fullmatch(trimmed) or trimmed == "":
        seconds = float(trimmed) if trimmed else 0.0
        if math.isfinite(seconds) and seconds >= 0:
            return math.ceil(seconds * 1000)
    try:
        date = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        return None
    if date is None:
        return None
    return max(0, round(date.timestamp() * 1000 - time.time() * 1000))


class _Unreachable(Exception):
    pass


class OpenAiCompatibleAdapter:
    def __init__(
        self,
        capability: AiCapability,
        *,
        provider_id: str,
        endpoint: str,
        api_key: str,
        model: str,
        max_bytes: int,
        transport: httpx.AsyncBaseTransport | None,
    ) -> None:
        self.descriptor = ProviderDescriptor(
            capability=capability,
            provider_id=provider_id,
            model=model,
            adapter_version=OPENAI_COMPATIBLE_ADAPTER_VERSION,
            prompt_version=PROMPT_VERSIONS[capability],
        )
        self._endpoint = endpoint
        self._api_key = api_key
        self._max_bytes = max_bytes
        self._transport = transport

    async def run(self, input: Mapping[str, Any], ctx: CallContext) -> AdapterOutput:  # noqa: A002
        capability = self.descriptor.capability
        model = self.descriptor.model or ""
        msgs = build_messages(capability, input)
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": msgs["system"]},
                {"role": "user", "content": msgs["user"]},
            ],
            "temperature": TEMPERATURE[capability],
            "max_completion_tokens": MAX_COMPLETION_TOKENS[capability],
        }
        if supports_json_mode(model):
            body["response_format"] = {"type": "json_object"}
        else:
            body["reasoning_effort"] = "low"
        body["stream"] = False
        headers = {
            "content-type": "application/json",
            "accept": "application/json",
            "authorization": f"Bearer {self._api_key}",
            **outbound_headers(),
        }
        content = js_stringify(body).encode("utf-8")

        async def do() -> tuple[int, httpx.Headers, str | None]:
            try:
                async with http_client(self._transport) as client:
                    async with client.stream(
                        "POST", self._endpoint, headers=headers, content=content
                    ) as res:
                        if is_redirect(res.status_code):
                            raise _Unreachable()
                        if not 200 <= res.status_code < 300:
                            return res.status_code, res.headers, None
                        return res.status_code, res.headers, await read_capped(res, self._max_bytes)
            except (httpx.HTTPError, OSError) as exc:
                raise _Unreachable() from exc

        try:
            status, res_headers, text = await race(do(), ctx.signal)
        except _Unreachable:
            raise ProviderCallError("upstream_failed", "Model provider unreachable.") from None
        except ProviderCallError:
            raise
        except Exception:
            if ctx.signal.aborted:
                raise ProviderCallError("cancelled", "Request cancelled.") from None
            raise

        if status == 429:
            retry_after_ms = parse_retry_after(res_headers)
            raise ProviderCallError(
                "rate_limited", "Model provider rate limit reached.", retry_after_ms=retry_after_ms
            )
        if text is None:
            raise ProviderCallError("upstream_failed", f"Model provider returned {status}.")

        try:
            payload = js_parse(text)
        except ValueError:
            raise ProviderCallError(
                "invalid_output", "Model provider returned non-JSON output."
            ) from None
        if payload is None:
            # JS: null.choices throws a TypeError, which invoke maps to upstream_failed.
            raise TypeError("Cannot read properties of null")
        choices = payload.get("choices") if isinstance(payload, dict) else None
        choice = choices[0] if isinstance(choices, list) and choices else None
        if isinstance(choice, dict) and choice.get("finish_reason") == "length":
            raise ProviderCallError("invalid_output", "Model output was truncated.")
        message = choice.get("message") if isinstance(choice, dict) else None
        reply = message.get("content") if isinstance(message, dict) else None
        if not isinstance(reply, str):
            raise ProviderCallError("invalid_output", "Model reply had no content.")
        output = parse_json_content(reply)
        usage = payload.get("usage") if isinstance(payload, dict) else None

        def num(key: str) -> Any:
            v = usage.get(key) if isinstance(usage, dict) else None
            return v if is_js_number(v) else None

        return AdapterOutput(
            output=output,
            usage=TokenUsage(input_tokens=num("prompt_tokens"), output_tokens=num("completion_tokens")),
        )


def create_openai_compatible_adapters(
    *,
    provider_id: str,
    base_url: str,
    api_key: str,
    interviewer_model: str,
    evaluator_model: str,
    allow_insecure_http: bool = False,
    max_response_bytes: int | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[AiCapability, OpenAiCompatibleAdapter]:
    """One adapter per capability. Raises ``ValueError`` for an unsafe base URL."""
    base = parse_url(base_url)
    loopback = base.hostname in ("localhost", "127.0.0.1", "[::1]")
    if base.protocol != "https:" and not (allow_insecure_http and loopback):
        raise ValueError("LLM_BASE_URL must use https (http is allowed only for localhost).")
    if base.username or base.password:
        raise ValueError("Put credentials in LLM_API_KEY, not the URL.")
    path = base.pathname if base.pathname.endswith("/") else f"{base.pathname}/"
    endpoint = f"{base.origin}{path}chat/completions"
    max_bytes = max_response_bytes or 512 * 1024
    return {
        c: OpenAiCompatibleAdapter(
            c,
            provider_id=provider_id,
            endpoint=endpoint,
            api_key=api_key,
            model=interviewer_model if c in INTERVIEWER_CAPABILITIES else evaluator_model,
            max_bytes=max_bytes,
            transport=transport,
        )
        for c in AI_CAPABILITIES
    }
