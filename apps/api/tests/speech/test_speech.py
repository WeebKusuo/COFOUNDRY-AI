"""Port of apps/server/test/speech.test.ts, plus the deterministic transcript analysis.

The backend's client for the Python speech service (services/speech), against a local stub with
the same HTTP contract (httpx.MockTransport). The real service's own tests live in
services/speech/tests.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from cofoundry_api.ai import AbortController, AbortSignal
from cofoundry_api.config import SpeechConfig
from cofoundry_api.speech import (
    UNCLEAR_MARKER,
    DisabledSpeechServices,
    HttpSpeechServices,
    MockSpeechServices,
    SpeechError,
    analyse_transcript,
    create_http_speech_services,
    create_mock_speech_services,
    create_speech_services,
    edit_ratio,
    silent_wav,
)

TOKEN = "t" * 40
URL = "http://127.0.0.1:8125/speech"
state: dict[str, Any] = {"mode": "ok"}
seen: list[dict[str, Any]] = []

TRANSCRIPT = {
    "text": "hello",
    "language": "en",
    "languageProbability": 0.99,
    "durationSec": 1.2,
    "segments": [
        {"start": 0, "end": 1.2, "text": "hello", "avgLogprob": -0.2, "noSpeechProb": 0.01,
         "compressionRatio": 1.1}
    ],
    "model": "small.en",
}


async def handler(request: httpx.Request) -> httpx.Response:
    body = await request.aread()
    seen.append(
        {
            "path": request.url.raw_path.decode(),
            "auth": request.headers.get("authorization"),
            "type": request.headers.get("content-type"),
            "lang": request.headers.get("x-language"),
            "bytes": len(body),
        }
    )
    if request.headers.get("authorization") != f"Bearer {TOKEN}":
        return httpx.Response(401, text="{}")
    path = request.url.path
    if path == "/speech/healthz":
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "stt": {"ready": True, "model": "small.en"},
                "tts": {"ready": True, "voice": "en_US-ljspeech-medium"},
            },
        )
    if path == "/speech/v1/transcribe":
        mode = state["mode"]
        if mode == "reject":
            return httpx.Response(415, text="{}")
        if mode == "bad":
            return httpx.Response(200, json={"text": "hi", "extra": True})
        if mode == "slow":
            await asyncio.sleep(2)
        return httpx.Response(200, json=TRANSCRIPT)
    if path == "/speech/v1/synthesize":
        if state["mode"] == "text":
            return httpx.Response(200, headers={"content-type": "text/plain"}, text="nope")
        return httpx.Response(200, headers={"content-type": "audio/wav"}, content=silent_wav(0.2))
    return httpx.Response(404)


def services(token: str = TOKEN, timeout_ms: int = 5000) -> HttpSpeechServices:
    return create_http_speech_services(
        URL, token, timeout_ms, transport=httpx.MockTransport(handler)
    )


class TestSpeechServiceClient:
    async def test_sends_raw_audio_with_the_bearer_token_and_validates_the_transcript(self):
        state["mode"] = "ok"
        result = await services().stt.transcribe(
            b"\x01" * 1234, "audio/webm", AbortSignal.timeout(5000)
        )
        assert result["segments"][0]["text"] == "hello"
        assert result["segments"][0]["avgLogprob"] == -0.2
        assert seen[-1] == {
            "path": "/speech/v1/transcribe",
            "auth": f"Bearer {TOKEN}",
            "type": "audio/webm",
            "lang": "en",
            "bytes": 1234,
        }

    async def test_returns_synthesized_wav_bytes_unchanged(self):
        state["mode"] = "ok"
        wav = await services().tts.synthesize("Hello", AbortSignal.timeout(5000))
        assert wav[:4] == b"RIFF"
        assert len(wav) == len(silent_wav(0.2))

    async def test_rejects_malformed_transcripts_and_reports_refusals_and_auth_failures(self):
        state["mode"] = "bad"
        with pytest.raises(SpeechError) as info:
            await services().stt.transcribe(b"\x00" * 10, "audio/webm")
        assert info.value.code == "invalid_output"
        state["mode"] = "reject"
        with pytest.raises(SpeechError) as info:
            await services().stt.transcribe(b"\x00" * 10, "audio/webm")
        assert info.value.code == "rejected"
        with pytest.raises(SpeechError) as info:
            await services("wrong" * 10).tts.synthesize("x")
        assert info.value.code == "unavailable"
        state["mode"] = "text"
        with pytest.raises(SpeechError) as info:
            await services().tts.synthesize("x")
        assert info.value.code == "invalid_output"

    async def test_reports_health_or_none_when_unreachable(self):
        health = await services().health(AbortSignal.timeout(5000))
        assert health is not None
        assert health["stt"]["ready"] is True
        assert health["tts"]["voice"] == "en_US-ljspeech-medium"

        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        down = create_http_speech_services(
            "http://127.0.0.1:9/x", TOKEN, 500, transport=httpx.MockTransport(refuse)
        )
        assert await down.health(AbortSignal.timeout(2000)) is None
        with pytest.raises(SpeechError) as info:
            await down.stt.transcribe(b"\x00", "audio/wav", AbortSignal.timeout(2000))
        assert info.value.code == "unavailable"
        assert await services("wrong" * 10).health() is None

    async def test_times_out(self):
        state["mode"] = "slow"
        with pytest.raises(SpeechError) as info:
            await services(timeout_ms=50).stt.transcribe(b"\x00", "audio/wav")
        assert info.value.code == "timeout"
        state["mode"] = "slow"
        controller = AbortController()
        pending = asyncio.ensure_future(services().stt.transcribe(b"\x00", "audio/wav", controller.signal))
        asyncio.get_running_loop().call_later(0.05, controller.abort)
        with pytest.raises(SpeechError) as info:
            await pending
        assert info.value.code == "unavailable"
        state["mode"] = "ok"


class TestDoublesAndFactory:
    async def test_disabled_services_refuse(self):
        d = DisabledSpeechServices()
        assert (d.stt.configured, d.tts.configured) == (False, False)
        assert d.stt.provider_id == "disabled"
        with pytest.raises(SpeechError) as info:
            await d.stt.transcribe(b"", "audio/wav")
        assert info.value.code == "disabled"
        with pytest.raises(SpeechError):
            await d.tts.synthesize("x")
        assert await d.health() is None

    async def test_mock_services_follow_the_script(self):
        scripted = {**TRANSCRIPT, "text": "scripted"}
        m = create_mock_speech_services([scripted, SpeechError("timeout", "t")])
        assert (await m.stt.transcribe(b"x", "audio/wav"))["text"] == "scripted"
        with pytest.raises(SpeechError):
            await m.stt.transcribe(b"x", "audio/wav")
        default = await m.stt.transcribe(b"\x00" * 8000, "audio/wav")
        assert default["durationSec"] == 2
        assert default["model"] == "mock-stt"
        wav = await m.tts.synthesize("Hi there")
        assert m.synthesized == ["Hi there"]
        assert wav == silent_wav(0.5)
        assert (await m.health())["status"] == "ok"

    def test_factory(self):
        assert isinstance(create_speech_services(SpeechConfig("disabled", None, None, 1000)), DisabledSpeechServices)
        assert isinstance(create_speech_services(SpeechConfig("mock", None, None, 1000)), MockSpeechServices)
        http = create_speech_services(SpeechConfig("http", "https://speech.example/x/", TOKEN, 1000))
        assert isinstance(http, HttpSpeechServices)
        assert http._endpoint("healthz") == "https://speech.example/x/healthz"

    def test_silent_wav_header(self):
        wav = silent_wav(0.5)
        assert len(wav) == 44 + 16_000
        assert wav[:4] == b"RIFF" and wav[8:16] == b"WAVEfmt "
        assert int.from_bytes(wav[4:8], "little") == 36 + 16_000
        assert int.from_bytes(wav[24:28], "little") == 16_000
        assert len(silent_wav(0)) == 46


def seg(start, end, text, logprob=-0.2, no_speech=0.01, ratio=1.2):
    return {"start": start, "end": end, "text": text, "avgLogprob": logprob,
            "noSpeechProb": no_speech, "compressionRatio": ratio}


def raw(*segments, duration=10.0):
    return {"text": "", "language": "en", "languageProbability": 0.9, "durationSec": duration,
            "segments": list(segments), "model": "m"}


class TestTranscriptAnalysis:
    def test_clear_speech_is_high_confidence(self):
        a = analyse_transcript(raw(seg(0, 2, " Hello   there "), seg(2, 4, "world")))
        assert a["text"] == "Hello there world"
        assert a["confidence"] == "high"
        assert a["noSpeech"] is False
        assert a["uncertainSegments"] == 0

    def test_hallucinated_and_unclear_segments_are_dropped_and_marked(self):
        a = analyse_transcript(
            raw(seg(0, 2, "fine words"), seg(2, 3, "la la la", ratio=3.0), seg(3, 4, "again", ratio=2.5),
                seg(4, 5, "", no_speech=0.9, logprob=-2), seg(5, 6, "end", logprob=-0.8))
        )
        assert [s["text"] for s in a["segments"]] == ["fine words", UNCLEAR_MARKER, "end"]
        assert a["segments"][1]["endSec"] == 4
        assert a["text"] == f"fine words {UNCLEAR_MARKER} end"
        assert a["uncertainSegments"] == 2
        # bad = 2 s dropped + 1 s uncertain of 6 s in total: share 0.5 > 0.3
        assert a["confidence"] == "low"

    def test_medium_confidence_and_no_speech(self):
        a = analyse_transcript(raw(seg(0, 9, "mostly fine"), seg(9, 10, "unsure", logprob=-0.9)))
        assert a["confidence"] == "medium"
        silent = analyse_transcript(raw(seg(0, 5, "", no_speech=0.95, logprob=-1.5)))
        assert silent == {"text": "", "segments": [], "confidence": "low", "noSpeech": True,
                          "durationSec": 10.0, "uncertainSegments": 0}

    def test_edit_ratio(self):
        assert edit_ratio("", "") == 0
        assert edit_ratio("a b c d", "a b c d") == 0
        assert edit_ratio("a b c d", "a x c d") == 0.25
        assert edit_ratio("A b", "a B") == 0
        assert edit_ratio("a", "") == 1
        assert edit_ratio("one two", "one two three four") == 0.5
