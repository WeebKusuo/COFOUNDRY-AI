"""Speech interfaces (Phase 8), separate from the LLM capability registry. Port of
apps/server/src/speech/types.ts.

 - SpeechToText: Whisper (faster-whisper) in the self-hosted Python speech service.
 - TextToSpeech: Piper in the same service.
Raw audio is passed through in memory and never stored by the backend.

Validated transcripts/health are plain dicts with the service's camelCase keys.
"""

# NOTE: no ``from __future__ import annotations`` (pydantic resolves the aliases below).

import math
from collections.abc import Mapping
from typing import Any, Literal, Protocol, TypedDict

from ..ai._js import JS_WS_RUN, js_trim
from ..ai.abort import AbortSignal
from ..ai.schema import StrictBool, StrictModel, js_list, js_literal, js_num, js_str

SpeechErrorCode = Literal["disabled", "timeout", "unavailable", "rejected", "invalid_output"]


class SpeechError(Exception):
    def __init__(self, code: SpeechErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: SpeechErrorCode = code
        self.message = message


class RawSegmentSchema(StrictModel):
    start: js_num(0)
    end: js_num(0)
    text: js_str(None, 5_000)
    avgLogprob: js_num()
    noSpeechProb: js_num(0, 1)
    compressionRatio: js_num(0)


class TranscriptionResponseSchema(StrictModel):
    text: js_str(None, 20_000)
    language: js_str(None, 16)
    languageProbability: js_num(0, 1)
    durationSec: js_num(0)
    segments: js_list(RawSegmentSchema, max_len=500)
    model: js_str(None, 100)


class _SttHealth(StrictModel):
    ready: StrictBool
    model: js_str(None, 100) | None


class _TtsHealth(StrictModel):
    ready: StrictBool
    voice: js_str(None, 100) | None


class SpeechHealthSchema(StrictModel):
    status: js_literal("ok")
    stt: _SttHealth
    tts: _TtsHealth


raw_segment_schema = RawSegmentSchema
transcription_response_schema = TranscriptionResponseSchema
speech_health_schema = SpeechHealthSchema


class RawSegment(TypedDict):
    start: float
    end: float
    text: str
    avgLogprob: float
    noSpeechProb: float
    compressionRatio: float


class RawTranscription(TypedDict):
    text: str
    language: str
    languageProbability: float
    durationSec: float
    segments: list[RawSegment]
    model: str


class SpeechHealth(TypedDict):
    status: Literal["ok"]
    stt: dict[str, Any]  # {ready, model}
    tts: dict[str, Any]  # {ready, voice}


class TranscriptSegmentView(TypedDict):
    text: str
    startSec: float
    endSec: float
    uncertain: bool
    dropped: bool


class SpeechToText(Protocol):
    provider_id: str
    configured: bool

    async def transcribe(
        self, audio: bytes, content_type: str, signal: AbortSignal | None = None
    ) -> RawTranscription: ...


class TextToSpeech(Protocol):
    provider_id: str
    configured: bool

    async def synthesize(self, text: str, signal: AbortSignal | None = None) -> bytes:
        """WAV bytes."""
        ...


class SpeechServices(Protocol):
    stt: SpeechToText
    tts: TextToSpeech

    async def health(self, signal: AbortSignal | None = None) -> SpeechHealth | None:
        """Live readiness of the speech service (cached briefly by callers)."""
        ...


# --- Deterministic transcript analysis ------------------------------------------------------

#: Thresholds follow Whisper's own conventions: a segment with high no-speech probability and
#: low average log-probability is silence/noise, and a very high compression ratio indicates the
#: repetitive output Whisper produces when it "hallucinates". Such segments are DROPPED and
#: shown as "[unclear audio]" — the text is never kept or guessed. Low log-probability marks the
#: words as uncertain so the candidate can correct them and the evaluator knows recognition may
#: be wrong.
TRANSCRIPT_THRESHOLDS: Mapping[str, float] = {
    "noSpeechProb": 0.6,
    "silenceLogprob": -1.0,
    "maxCompressionRatio": 2.4,
    "uncertainLogprob": -0.7,
    "highConfidenceMeanLogprob": -0.5,
    "lowConfidenceBadShare": 0.3,
}

UNCLEAR_MARKER = "[unclear audio]"


class AnalysedTranscript(TypedDict):
    text: str
    segments: list[TranscriptSegmentView]
    confidence: Literal["high", "medium", "low"]
    noSpeech: bool
    durationSec: float
    uncertainSegments: int


def analyse_transcript(raw: Mapping[str, Any]) -> AnalysedTranscript:
    t = TRANSCRIPT_THRESHOLDS
    segments: list[TranscriptSegmentView] = []
    kept_duration = 0.0
    bad_duration = 0.0
    logprob_weighted = 0.0
    for s in raw["segments"]:
        duration = max(0, s["end"] - s["start"])
        text = js_trim(JS_WS_RUN.sub(" ", s["text"]))
        silent = s["noSpeechProb"] > t["noSpeechProb"] and s["avgLogprob"] < t["silenceLogprob"]
        hallucinated = s["compressionRatio"] > t["maxCompressionRatio"]
        if text == "" and not silent:
            continue
        if silent or hallucinated:
            # Pure silence is dropped quietly; unclear speech is marked so nothing is invented.
            if not silent or text != "":
                segments.append(
                    {
                        "text": UNCLEAR_MARKER,
                        "startSec": s["start"],
                        "endSec": s["end"],
                        "uncertain": True,
                        "dropped": True,
                    }
                )
                bad_duration += duration
            continue
        uncertain = s["avgLogprob"] < t["uncertainLogprob"]
        if uncertain:
            bad_duration += duration
        kept_duration += duration
        logprob_weighted += s["avgLogprob"] * duration
        segments.append(
            {
                "text": text,
                "startSec": s["start"],
                "endSec": s["end"],
                "uncertain": uncertain,
                "dropped": False,
            }
        )
    # Collapse consecutive unclear markers.
    collapsed: list[TranscriptSegmentView] = []
    for seg in segments:
        prev = collapsed[-1] if collapsed else None
        if prev is not None and prev["dropped"] and seg["dropped"]:
            prev["endSec"] = seg["endSec"]
            continue
        collapsed.append(dict(seg))  # type: ignore[arg-type]
    kept = [s for s in collapsed if not s["dropped"]]
    no_speech = len(kept) == 0
    total = kept_duration + bad_duration
    bad_share = 1 if total == 0 else bad_duration / total
    mean_logprob = -math.inf if kept_duration == 0 else logprob_weighted / kept_duration
    if no_speech:
        confidence = "low"
    elif bad_share == 0 and mean_logprob > t["highConfidenceMeanLogprob"]:
        confidence = "high"
    elif bad_share > t["lowConfidenceBadShare"]:
        confidence = "low"
    else:
        confidence = "medium"
    return {
        "text": "" if no_speech else js_trim(" ".join(s["text"] for s in collapsed)),
        "segments": collapsed,
        "confidence": confidence,  # type: ignore[typeddict-item]
        "noSpeech": no_speech,
        "durationSec": raw["durationSec"],
        "uncertainSegments": sum(1 for s in collapsed if s["uncertain"]),
    }


_WS_SPLIT = JS_WS_RUN


def edit_ratio(original: str, edited: str) -> float:
    """Share of words changed between the speech-to-text output and the submitted text, 0-1."""
    a = [w for w in _WS_SPLIT.split(original.lower()) if w]
    b = [w for w in _WS_SPLIT.split(edited.lower()) if w]
    if not a and not b:
        return 0
    # Word-level Levenshtein distance, bounded by the 4,000-character answer limit.
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if a[i - 1] == b[j - 1] else 1))
        prev = cur
    return min(1, prev[len(b)] / max(len(a), len(b)))


__all__ = [
    "SpeechErrorCode",
    "SpeechError",
    "RawSegmentSchema",
    "TranscriptionResponseSchema",
    "SpeechHealthSchema",
    "raw_segment_schema",
    "transcription_response_schema",
    "speech_health_schema",
    "RawSegment",
    "RawTranscription",
    "SpeechHealth",
    "TranscriptSegmentView",
    "SpeechToText",
    "TextToSpeech",
    "SpeechServices",
    "TRANSCRIPT_THRESHOLDS",
    "UNCLEAR_MARKER",
    "AnalysedTranscript",
    "analyse_transcript",
    "edit_ratio",
]

