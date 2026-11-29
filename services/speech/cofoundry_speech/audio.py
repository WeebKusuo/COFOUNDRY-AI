"""Bounded audio decoding for speech-to-text (safe against decompression bombs).

An upload is at most 4 MiB, but a compressed format can describe hours of audio in that space:
three hours of Opus silence fit in about 3 MB and decode to 345 MB of 16 kHz samples (and
faster-whisper's own ``decode_audio`` buffers all of it, then makes float32 copies, before the
duration is even known). This module therefore:

* opens the container named by the declared Content-Type and never lets FFmpeg auto-probe a
  different format (a FLAC or MP3 file sent as ``audio/webm`` is refused);
* accepts only the codecs browsers record into that container;
* refuses a declared duration above the limit before a single frame is decoded; and
* decodes incrementally with a running sample count, stopping as soon as the decoded audio
  exceeds the limit. That cap holds even when the container hides its duration (MediaRecorder
  WebM files have none) or lies about it, so memory and CPU stay bounded by ``max_seconds``.
  A wall-clock budget bounds pathological inputs that decode slowly.

PyAV (bundled FFmpeg) and NumPy are imported lazily so the HTTP layer and its tests run without
them. Audio is processed in memory only and nothing about it is logged.
"""

from __future__ import annotations

import io
import time
from dataclasses import dataclass
from typing import Any, Callable, FrozenSet, Iterator, Optional

from .errors import AudioRejected

#: Whisper input: 16 kHz mono.
SAMPLE_RATE = 16_000
#: Highest source sample rate and channel count accepted (browsers record 48 kHz mono/stereo).
MAX_SOURCE_RATE = 192_000
MAX_CHANNELS = 8
#: Packets that fail to decode are skipped (as faster-whisper does), but only this many.
MAX_BAD_PACKETS = 64

_PCM = frozenset(
    {"pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_f64le", "pcm_u8", "pcm_mulaw", "pcm_alaw"}
)


@dataclass(frozen=True)
class ContainerRule:
    """FFmpeg demuxer for a declared Content-Type and the codecs allowed inside it."""

    format: str
    codecs: FrozenSet[str]


#: Declared Content-Type (without parameters) -> container and allowed codecs.
CONTAINERS = {
    "audio/webm": ContainerRule("webm", frozenset({"opus", "vorbis"})),
    "audio/ogg": ContainerRule("ogg", frozenset({"opus", "vorbis"})),
    "audio/wav": ContainerRule("wav", _PCM),
    "audio/x-wav": ContainerRule("wav", _PCM),
    "audio/mp4": ContainerRule("mp4", frozenset({"aac", "opus"})),
    "audio/mpeg": ContainerRule("mp3", frozenset({"mp3"})),
}


def decode_audio_capped(
    audio: bytes,
    content_type: str,
    max_seconds: float,
    *,
    time_budget: float = 30.0,
    clock: Callable[[], float] = time.monotonic,
) -> Any:
    """Decodes ``audio`` to a float32 NumPy array of 16 kHz mono samples.

    Raises ``AudioRejected`` ("audio too long", "audio could not be decoded", ...) for anything
    that is not a well-formed recording of at most ``max_seconds``.
    """
    rule = CONTAINERS.get(content_type)
    if rule is None:
        raise AudioRejected("unsupported audio type")
    import av  # imported lazily: optional for the HTTP layer and its tests
    import numpy as np

    max_samples = int(max_seconds * SAMPLE_RATE)
    deadline = clock() + time_budget
    try:
        container = _open(av, audio, rule.format)
    except Exception as exc:  # noqa: BLE001 - any demuxer failure means "not this format"
        raise AudioRejected("audio could not be decoded") from exc

    chunks = []
    total = 0

    def keep(frames: Any) -> None:
        nonlocal total
        for out in frames:
            arr = out.to_ndarray().reshape(-1)
            total += int(arr.shape[0])
            if total > max_samples:
                raise AudioRejected("audio too long")
            chunks.append(arr)

    with container:
        source_seconds = 0.0
        try:
            stream = _audio_stream(container, rule)
            declared = _declared_seconds(container, stream)
            if declared is not None and declared > max_seconds:
                raise AudioRejected("audio too long")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            for frame in _decode_frames(container, stream):
                rate = frame.sample_rate
                if not 0 < rate <= MAX_SOURCE_RATE:
                    raise AudioRejected("unsupported audio format")
                # Input-side count: stops the decoder itself, not only the resampled output.
                source_seconds += frame.samples / rate
                if source_seconds > max_seconds + 1.0:
                    raise AudioRejected("audio too long")
                if clock() > deadline:
                    raise AudioRejected("audio took too long to decode")
                frame.pts = None  # the resampler must not enforce timestamp continuity
                keep(resampler.resample(frame))
            keep(resampler.resample(None))  # flush
        except AudioRejected:
            raise
        except Exception as exc:  # noqa: BLE001 - FFmpeg/PyAV errors on damaged input
            raise AudioRejected("audio could not be decoded") from exc

    if total == 0:
        raise AudioRejected("audio could not be decoded")
    return np.concatenate(chunks).astype(np.float32) / 32768.0


def _open(av: Any, audio: bytes, fmt: str) -> Any:
    try:
        return av.open(io.BytesIO(audio), mode="r", format=fmt, metadata_errors="ignore")
    except TypeError:  # PyAV 16+ removed metadata_errors
        return av.open(io.BytesIO(audio), mode="r", format=fmt)


def _codec_name(codec_context: Any) -> str:
    codec = codec_context.codec
    # canonical_name is the codec id's name ("mp3"), name the decoder's ("mp3float").
    return getattr(codec, "canonical_name", None) or codec.name


def _audio_stream(container: Any, rule: ContainerRule) -> Any:
    streams = container.streams.audio
    if not streams:
        raise AudioRejected("no audio stream")
    stream = streams[0]
    cc = stream.codec_context
    if _codec_name(cc) not in rule.codecs:
        raise AudioRejected("unsupported audio codec")
    channels = getattr(cc, "channels", None) or len(cc.layout.channels)
    if cc.sample_rate > MAX_SOURCE_RATE or channels > MAX_CHANNELS:
        raise AudioRejected("unsupported audio format")
    return stream


def _declared_seconds(container: Any, stream: Any) -> Optional[float]:
    """Duration stated by the container or stream header (None when absent, e.g. WebM from
    MediaRecorder). Only used to refuse early: the decoding cap does not trust it."""
    values = []
    if container.duration is not None and container.duration > 0:
        values.append(container.duration / 1_000_000)  # AV_TIME_BASE units
    if stream.duration is not None and stream.duration > 0 and stream.time_base is not None:
        values.append(float(stream.duration * stream.time_base))
    return max(values) if values else None


def _decode_frames(container: Any, stream: Any) -> Iterator[Any]:
    """Decoded frames of ``stream``, packet by packet. A damaged packet is skipped (up to
    MAX_BAD_PACKETS); a damaged container ends the stream with what was decoded so far."""
    import av

    bad = 0
    packets = container.demux(stream)
    while True:
        try:
            packet = next(packets)
        except StopIteration:
            return
        except av.error.InvalidDataError:
            return
        try:
            frames = packet.decode()
        except av.error.InvalidDataError:
            bad += 1
            if bad > MAX_BAD_PACKETS:
                raise AudioRejected("audio could not be decoded") from None
            continue
        for frame in frames:
            yield frame
