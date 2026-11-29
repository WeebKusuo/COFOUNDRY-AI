"""Test recordings generated with PyAV (the same FFmpeg the service decodes with).

``HAVE_AV`` is False when PyAV or NumPy is not installed; tests that need real media skip then
(``npm run test:speech`` without services/speech/.venv). CI installs requirements.txt and sets
SPEECH_REQUIRE_MEDIA_TESTS=1, which turns a missing PyAV into an error instead of a skip.
"""

from __future__ import annotations

import io
import os

try:
    import av  # type: ignore
    import numpy as np  # type: ignore

    HAVE_AV = True
except ImportError:  # pragma: no cover - depends on the environment
    if os.environ.get("SPEECH_REQUIRE_MEDIA_TESTS") == "1":
        raise
    av = None
    np = None
    HAVE_AV = False


class _NoSeek:
    """A write-only file: the muxer cannot go back to write a duration (like MediaRecorder)."""

    def __init__(self, buf: io.BytesIO):
        self._buf = buf

    def write(self, data: bytes) -> int:
        return self._buf.write(data)


def encode(seconds: float, *, fmt: str = "webm", codec: str = "libopus", rate: int = 48000,
           tone: bool = False, bitrate: int = 6000, seekable: bool = True) -> bytes:
    """``seconds`` of silence (or a 440 Hz tone) as ``fmt``/``codec``. Opus uses 60 ms frames
    at the lowest bitrate, i.e. the densest "long but tiny" file a client could upload."""
    buf = io.BytesIO()
    target = buf if seekable else _NoSeek(buf)
    opus = codec == "libopus"
    options = {"frame_duration": "60"} if opus else {}
    frame_size = 2880 if opus else 1024
    with av.open(target, mode="w", format=fmt) as out:
        stream = out.add_stream(codec, rate=rate, layout="mono", options=options)
        if codec in ("libopus", "aac", "libmp3lame", "libvorbis"):
            stream.bit_rate = bitrate
        total = int(seconds * rate)
        done = 0
        while done < total:
            n = min(frame_size, total - done)
            if tone:
                t = np.arange(done, done + n) / rate
                samples = (0.3 * np.sin(2 * np.pi * 440 * t) * 32767).astype(np.int16)
            else:
                samples = np.zeros(n, dtype=np.int16)
            frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="s16", layout="mono")
            frame.sample_rate = rate
            frame.pts = done
            for packet in stream.encode(frame):
                out.mux(packet)
            done += n
        for packet in stream.encode(None):
            out.mux(packet)
    return buf.getvalue()
