"""Correlation ids on calls to the model service, Judge0 and the speech service (audit L11)."""

from __future__ import annotations

import base64

import httpx

from cofoundry_api.ai.transport.http_json import HttpJsonTransport
from cofoundry_api.coding.judge import ExecutionRequest, Judge0Judge
from cofoundry_api.core.logs import request_id_var
from cofoundry_api.speech.services import HttpSpeechServices, silent_wav

RID = "0f8fad5b-d9cb-469f-a165-70867728950e"


class Recorder:
    def __init__(self, respond):
        self.seen: list[str | None] = []
        self._respond = respond

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request.headers.get("x-request-id"))
        return self._respond(request)


async def in_request(coro_fn, rid: str | None = RID):
    token = request_id_var.set(rid)
    try:
        return await coro_fn()
    finally:
        request_id_var.reset(token)


async def test_model_service_calls_carry_the_request_id():
    rec = Recorder(lambda r: httpx.Response(200, json={"ok": True}))
    t = HttpJsonTransport("https://llm.example.test/v1", "k", transport=httpx.MockTransport(rec))
    await in_request(lambda: t.post_json("chat/completions", {"a": 1}))
    await t.post_json("chat/completions", {"a": 1})  # background work: no request id
    assert rec.seen == [RID, None]


async def test_judge0_calls_carry_the_request_id():
    body = {"status": {"id": 3}, "stdout": base64.b64encode(b"ok").decode(), "stderr": None,
            "compile_output": None, "time": "0.01", "memory": 1000}
    rec = Recorder(lambda r: httpx.Response(200, json=body))
    judge = Judge0Judge("https://judge0.example.test", "t", {"python": 71}, 5_000,
                        transport=httpx.MockTransport(rec))
    req = ExecutionRequest(language="python", source="print('ok')", stdin="", cpu_seconds=1,
                           wall_seconds=2, memory_kb=65_536)
    result = await in_request(lambda: judge.execute(req))
    assert result.status == "accepted" and rec.seen == [RID]


async def test_speech_service_calls_carry_the_request_id():
    def respond(r: httpx.Request) -> httpx.Response:
        if r.url.path.endswith("/healthz"):
            return httpx.Response(200, json={"status": "ok", "stt": {"ready": True, "model": "m"},
                                             "tts": {"ready": True, "voice": "v"}})
        return httpx.Response(200, content=silent_wav(0.1), headers={"content-type": "audio/wav"})

    rec = Recorder(respond)
    speech = HttpSpeechServices("https://speech.example.test", "x" * 32, 5_000,
                                transport=httpx.MockTransport(rec))
    await in_request(lambda: speech.tts.synthesize("Hello"))
    await in_request(lambda: speech.health())
    assert rec.seen == [RID, RID]


async def test_a_malformed_request_id_is_never_forwarded():
    rec = Recorder(lambda r: httpx.Response(200, json={}))
    t = HttpJsonTransport("https://llm.example.test/v1", None, transport=httpx.MockTransport(rec))
    await in_request(lambda: t.post_json("x", {}), rid="bad\r\nX-Injected: 1")
    assert rec.seen == [None]


async def test_llm_calls_through_the_openai_compatible_adapter_carry_the_request_id():
    """The adapter production uses for LLM_PROVIDER=groq and openai-compatible (self-hosted
    vLLM, llama.cpp, Ollama) — not only the generic JSON transport."""
    import json

    from cofoundry_api.ai import create_openai_compatible_adapters
    from cofoundry_api.ai.abort import AbortController
    from cofoundry_api.ai.types import CallContext

    reply = {"choices": [{"message": {"content": json.dumps({"skills": []})},
                          "finish_reason": "stop"}]}
    rec = Recorder(lambda r: httpx.Response(200, json=reply))
    adapters = create_openai_compatible_adapters(
        provider_id="groq", base_url="https://llm.example.test/openai/v1", api_key="gsk_test",
        interviewer_model="llama-3.3-70b-versatile", evaluator_model="openai/gpt-oss-120b",
        transport=httpx.MockTransport(rec))
    adapter = adapters["resume_context"]
    payload = {"contractVersion": "ai-interview-contract-v2", "roleKey": "backend-node-v1",
               "language": "en", "resumeText": "Built a REST API.", "truncated": False}

    def ctx():
        return CallContext(signal=AbortController().signal,
                           consent={"purpose": "assessment", "consentRecordId": "c",
                                    "policyVersion": "interview-ai-v1"})

    await in_request(lambda: adapter.run(payload, ctx()))
    await adapter.run(payload, ctx())  # background evaluation: no request id
    await in_request(lambda: adapter.run(payload, ctx()), rid="bad\r\nX-Injected: 1")
    assert rec.seen == [RID, None, None]
