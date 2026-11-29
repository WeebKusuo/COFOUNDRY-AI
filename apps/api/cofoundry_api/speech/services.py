"""Clients for the self-hosted Python speech service (port of apps/server/src/speech/services.ts).

services/speech runs faster-whisper for speech-to-text and Piper for text-to-speech.
Authenticated with a shared bearer token over https or loopback http; the URL comes from
configuration only. Audio and text are never logged or stored here.
"""

from __future__ import annotations

import struct
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from pydantic import ValidationError

from ..ai._js import js_parse, js_round, js_stringify
from ..ai.abort import AbortSignal, race
from ..ai.schema import validate_output
from ..ai.transport.http_json import (
    http_client,
    is_redirect,
    parse_url,
    read_capped,
    read_capped_bytes,
)
from ..config import SpeechConfig
from ..core.logs import outbound_headers
from .types import (
    RawTranscription,
    SpeechError,
    SpeechHealth,
    SpeechHealthSchema,
    TranscriptionResponseSchema,
)

MAX_WAV_BYTES = 8 * 1024 * 1024


class _FetchFailed(Exception):
    pass


class _HttpStt:
    provider_id = "faster-whisper"
    configured = True

    def __init__(self, owner: HttpSpeechServices) -> None:
        self._owner = owner

    async def transcribe(
        self, audio: bytes, content_type: str, signal: AbortSignal | None = None
    ) -> RawTranscription:
        async def read(res: httpx.Response) -> RawTranscription:
            try:
                data = js_parse(await read_capped(res, 1024 * 1024))
            except Exception:  # noqa: BLE001
                raise SpeechError(
                    "invalid_output", "The speech service returned invalid output."
                ) from None
            try:
                return validate_output(TranscriptionResponseSchema, data)
            except ValidationError:
                raise SpeechError(
                    "invalid_output", "The speech service returned invalid output."
                ) from None

        return await self._owner._call(
            "v1/transcribe",
            "POST",
            {**self._owner._auth, "content-type": content_type, "x-language": "en"},
            bytes(audio),
            read,
            signal,
        )


class _HttpTts:
    provider_id = "piper"
    configured = True

    def __init__(self, owner: HttpSpeechServices) -> None:
        self._owner = owner

    async def synthesize(self, text: str, signal: AbortSignal | None = None) -> bytes:
        async def read(res: httpx.Response) -> bytes:
            if not (res.headers.get("content-type") or "").startswith("audio/wav"):
                raise SpeechError(
                    "invalid_output", "The speech service returned non-audio output."
                )
            try:
                return await read_capped_bytes(res, MAX_WAV_BYTES)
            except Exception:  # noqa: BLE001
                raise SpeechError("invalid_output", "Synthesised audio was too large.") from None

        return await self._owner._call(
            "v1/synthesize",
            "POST",
            {**self._owner._auth, "content-type": "application/json", "accept": "audio/wav"},
            js_stringify({"text": text}).encode("utf-8"),
            read,
            signal,
        )


class HttpSpeechServices:
    def __init__(
        self,
        url: str,
        token: str,
        timeout_ms: int,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        base = parse_url(url)
        path = base.pathname[:-1] if base.pathname.endswith("/") else base.pathname
        self._prefix = f"{base.origin}{path}/"
        self._auth = {"authorization": f"Bearer {token}"}
        self._timeout_ms = timeout_ms
        self._transport = transport
        self.stt = _HttpStt(self)
        self.tts = _HttpTts(self)

    def _endpoint(self, p: str) -> str:
        return self._prefix + p

    async def _call(
        self,
        path: str,
        method: str,
        headers: dict[str, str],
        content: bytes,
        read: Callable[[httpx.Response], Awaitable[Any]],
        signal: AbortSignal | None,
    ) -> Any:
        timeout = AbortSignal.timeout(self._timeout_ms)
        combined = AbortSignal.any([signal, timeout])
        # X-Request-Id correlates the speech service's logs with the API request.
        headers = {**headers, **outbound_headers()}

        async def do() -> Any:
            try:
                async with http_client(self._transport) as client:
                    async with client.stream(
                        method, self._endpoint(path), headers=headers, content=content
                    ) as res:
                        if is_redirect(res.status_code):
                            raise _FetchFailed()
                        if res.status_code in (413, 415, 422):
                            raise SpeechError(
                                "rejected", "The speech service could not process this audio."
                            )
                        if not 200 <= res.status_code < 300:
                            raise SpeechError(
                                "unavailable",
                                f"The speech service returned {res.status_code}.",
                            )
                        return await read(res)
            except (httpx.HTTPError, OSError) as exc:
                raise _FetchFailed() from exc

        try:
            return await race(do(), combined)
        except SpeechError:
            raise
        except Exception:  # noqa: BLE001 - fetch failure or abort
            if timeout.aborted:
                raise SpeechError(
                    "timeout", "The speech service did not answer in time."
                ) from None
            raise SpeechError("unavailable", "The speech service is unreachable.") from None

    async def health(self, signal: AbortSignal | None = None) -> SpeechHealth | None:
        combined = AbortSignal.any([signal, AbortSignal.timeout(3_000)])

        async def do() -> SpeechHealth | None:
            async with http_client(self._transport) as client:
                res = await client.get(self._endpoint("healthz"),
                                       headers={**self._auth, **outbound_headers()})
                if not 200 <= res.status_code < 300:
                    return None
                try:
                    return validate_output(SpeechHealthSchema, js_parse(res.text))
                except ValidationError:
                    return None

        try:
            return await race(do(), combined)
        except Exception:  # noqa: BLE001
            return None


def create_http_speech_services(
    url: str,
    token: str,
    timeout_ms: int,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> HttpSpeechServices:
    return HttpSpeechServices(url, token, timeout_ms, transport=transport)


class _DisabledStt:
    provider_id = "disabled"
    configured = False

    async def transcribe(
        self, audio: bytes, content_type: str, signal: AbortSignal | None = None  # noqa: ARG002
    ) -> RawTranscription:
        raise SpeechError("disabled", "Speech services are not configured.")


class _DisabledTts:
    provider_id = "disabled"
    configured = False

    async def synthesize(self, text: str, signal: AbortSignal | None = None) -> bytes:  # noqa: ARG002
        raise SpeechError("disabled", "Speech services are not configured.")


class DisabledSpeechServices:
    def __init__(self) -> None:
        self.stt = _DisabledStt()
        self.tts = _DisabledTts()

    async def health(self, signal: AbortSignal | None = None) -> SpeechHealth | None:  # noqa: ARG002
        return None


def create_disabled_speech_services() -> DisabledSpeechServices:
    return DisabledSpeechServices()


def silent_wav(seconds: float) -> bytes:
    """A tiny valid silent WAV (mono, 16 kHz, 16-bit) of the given length."""
    rate = 16_000
    samples = max(1, js_round(rate * seconds))
    data = samples * 2
    header = (
        b"RIFF"
        + struct.pack("<I", 36 + data)
        + b"WAVE"
        + b"fmt "
        + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
        + b"data"
        + struct.pack("<I", data)
    )
    return header + bytes(data)


MOCK_TRANSCRIPT_TEXT = (
    "I built a REST API in Node.js because the team needed reliable payment exports, "
    "and I added retries and tests."
)


class _MockStt:
    provider_id = "mock"
    configured = True

    def __init__(self, owner: MockSpeechServices) -> None:
        self._owner = owner

    async def transcribe(
        self, audio: bytes, content_type: str = "", signal: AbortSignal | None = None  # noqa: ARG002
    ) -> RawTranscription:
        script = self._owner.script
        nxt = script.pop(0) if script else None
        if isinstance(nxt, BaseException):
            raise nxt
        if nxt:
            return nxt
        duration_sec = min(180, max(1, len(audio) / 4000))
        return {
            "text": MOCK_TRANSCRIPT_TEXT,
            "language": "en",
            "languageProbability": 0.99,
            "durationSec": duration_sec,
            "segments": [
                {
                    "start": 0,
                    "end": duration_sec,
                    "text": MOCK_TRANSCRIPT_TEXT,
                    "avgLogprob": -0.2,
                    "noSpeechProb": 0.01,
                    "compressionRatio": 1.3,
                }
            ],
            "model": "mock-stt",
        }


class _MockTts:
    provider_id = "mock"
    configured = True

    def __init__(self, owner: MockSpeechServices) -> None:
        self._owner = owner

    async def synthesize(self, text: str, signal: AbortSignal | None = None) -> bytes:  # noqa: ARG002
        self._owner.synthesized.append(text)
        return silent_wav(0.5)


class MockSpeechServices:
    """Deterministic test double — FOR AUTOMATED TESTS AND LOCAL E2E ONLY (refused in
    production). It does not recognise speech: it returns the scripted transcript for the next
    call (or a fixed sentence) and silent audio for synthesis.

    ``script``: queue of RawTranscription dicts or exceptions (consumed in order);
    ``synthesized``: every text passed to ``tts.synthesize``."""

    def __init__(self, script: list[RawTranscription | BaseException] | None = None) -> None:
        self.script: list[RawTranscription | BaseException] = script if script is not None else []
        self.synthesized: list[str] = []
        self.stt = _MockStt(self)
        self.tts = _MockTts(self)

    async def health(self, signal: AbortSignal | None = None) -> SpeechHealth:  # noqa: ARG002
        return {
            "status": "ok",
            "stt": {"ready": True, "model": "mock-stt"},
            "tts": {"ready": True, "voice": "mock-voice"},
        }


def create_mock_speech_services(
    script: list[RawTranscription | BaseException] | None = None,
) -> MockSpeechServices:
    return MockSpeechServices(script)


def create_speech_services(config: SpeechConfig) -> Any:
    if config.provider == "http":
        return create_http_speech_services(
            config.url or "", config.token or "", config.timeout_ms
        )
    if config.provider == "mock":
        return create_mock_speech_services()
    return create_disabled_speech_services()
