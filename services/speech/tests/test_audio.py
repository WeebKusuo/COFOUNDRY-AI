"""Bounded decoding (audio.py) and WhisperEngine with real media and a fake Whisper model.

Run: python -m unittest discover -s tests -t .   (skipped without PyAV/NumPy)
"""

from __future__ import annotations

import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest import mock

from cofoundry_speech import audio
from cofoundry_speech.audio import SAMPLE_RATE, decode_audio_capped
from cofoundry_speech.engines import AudioRejected, EngineUnavailable, WhisperEngine
from cofoundry_speech.server import JsonLog, SpeechApp, SpeechHTTPServer, make_handler

from .media import HAVE_AV, encode

TOKEN = "t" * 40


class FakeWhisperModel:
    """Stands in for faster_whisper.WhisperModel: records what it was asked to transcribe."""

    def __init__(self):
        self.calls = []

    def transcribe(self, samples, **options):
        self.calls.append((samples, options))
        segment = SimpleNamespace(start=0.0, end=1.0, text=" hello", avg_logprob=-0.1,
                                  no_speech_prob=0.01, compression_ratio=1.0)
        return iter([segment]), SimpleNamespace(language="en", language_probability=0.99)


def fake_engine(max_seconds=185.0, model=None):
    model = model or FakeWhisperModel()
    engine = WhisperEngine("fake-whisper", "cpu", "int8", None, max_seconds, loader=lambda *a, **k: model)
    return engine, model


def counting_decoder(pulled):
    """Wraps audio._decode_frames and records the seconds of audio each frame carried."""
    real = audio._decode_frames

    def wrapper(container, stream):
        for frame in real(container, stream):
            pulled.append(frame.samples / frame.sample_rate)
            yield frame

    return wrapper


@unittest.skipUnless(HAVE_AV, "PyAV and NumPy are not installed")
class BoundedDecodingTest(unittest.TestCase):
    def test_decodes_a_short_recording_to_16khz_mono_float32(self):
        samples = decode_audio_capped(encode(2, tone=True), "audio/webm", 185)
        self.assertEqual(str(samples.dtype), "float32")
        self.assertEqual(samples.ndim, 1)
        self.assertAlmostEqual(len(samples) / SAMPLE_RATE, 2.0, delta=0.1)
        self.assertGreater(float(abs(samples).max()), 0.1)  # the tone survived resampling

    def test_refuses_a_declared_duration_over_the_limit_before_decoding(self):
        data = encode(20)  # seekable output: the WebM header states 20 s
        with mock.patch.object(audio, "_decode_frames", side_effect=AssertionError("decoded")):
            with self.assertRaisesRegex(AudioRejected, "audio too long"):
                decode_audio_capped(data, "audio/webm", 5)

    def test_stops_decoding_at_the_cap_when_the_container_hides_its_duration(self):
        # MediaRecorder-style WebM: no duration in the header, so only the cap can stop it.
        data = encode(60, seekable=False)
        pulled = []
        with mock.patch.object(audio, "_decode_frames", counting_decoder(pulled)):
            with self.assertRaisesRegex(AudioRejected, "audio too long"):
                decode_audio_capped(data, "audio/webm", 5)
        self.assertLess(sum(pulled), 6.5)  # ~5 s of 60 decoded, not the whole file

    def test_a_lying_short_duration_does_not_lift_the_cap(self):
        data = encode(30, seekable=False)
        with mock.patch.object(audio, "_declared_seconds", return_value=1.0):
            with self.assertRaisesRegex(AudioRejected, "audio too long"):
                decode_audio_capped(data, "audio/webm", 5)

    def test_long_low_bitrate_upload_is_refused_quickly_with_bounded_work(self):
        # The decompression bomb: 5 minutes of Opus silence is ~100 KB (3 h would be ~3.7 MB,
        # still under the 4 MiB upload cap) and used to be decoded completely.
        data = encode(300, seekable=False)
        self.assertLess(len(data), 200_000)
        pulled = []
        started = time.monotonic()
        with mock.patch.object(audio, "_decode_frames", counting_decoder(pulled)):
            with self.assertRaisesRegex(AudioRejected, "audio too long"):
                decode_audio_capped(data, "audio/webm", 10)
        self.assertLess(sum(pulled), 11.5)
        self.assertLess(time.monotonic() - started, 5.0)

    def test_container_comes_from_the_declared_type_not_from_probing(self):
        wav = encode(1, fmt="wav", codec="pcm_s16le", rate=16000, tone=True)
        self.assertGreater(len(decode_audio_capped(wav, "audio/wav", 185)), 0)
        self.assertGreater(len(decode_audio_capped(wav, "audio/x-wav", 185)), 0)
        for declared in ("audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg"):
            with self.assertRaisesRegex(AudioRejected, "could not be decoded"):
                decode_audio_capped(wav, declared, 185)

    def test_only_browser_codecs_are_accepted_inside_a_container(self):
        # FLAC in Matroska parses as audio/webm (same demuxer) but is not a browser recording.
        flac = encode(1, fmt="matroska", codec="flac", rate=16000, tone=True)
        with self.assertRaisesRegex(AudioRejected, "unsupported audio codec"):
            decode_audio_capped(flac, "audio/webm", 185)

    def test_other_browser_formats_decode(self):
        cases = [
            ("audio/ogg", encode(1, fmt="ogg", tone=True)),
            ("audio/mp4", encode(1, fmt="mp4", codec="aac", rate=44100, tone=True, bitrate=32000)),
            ("audio/mpeg", encode(1, fmt="mp3", codec="libmp3lame", rate=44100, tone=True, bitrate=32000)),
        ]
        for content_type, data in cases:
            with self.subTest(content_type):
                samples = decode_audio_capped(data, content_type, 185)
                self.assertAlmostEqual(len(samples) / SAMPLE_RATE, 1.0, delta=0.15)

    def test_rejects_garbage_empty_and_unknown_types(self):
        with self.assertRaisesRegex(AudioRejected, "could not be decoded"):
            decode_audio_capped(b"\x1aE\xdf\xa3 not really webm", "audio/webm", 185)
        with self.assertRaisesRegex(AudioRejected, "could not be decoded"):
            decode_audio_capped(encode(0, fmt="wav", codec="pcm_s16le", rate=16000), "audio/wav", 185)
        with self.assertRaisesRegex(AudioRejected, "unsupported audio type"):
            decode_audio_capped(b"fLaC", "audio/flac", 185)

    def test_wall_clock_budget(self):
        ticks = iter(range(0, 10_000, 50))  # every clock() call advances 50 "seconds"
        with self.assertRaisesRegex(AudioRejected, "too long to decode"):
            decode_audio_capped(encode(2, tone=True), "audio/webm", 185, time_budget=60,
                                clock=lambda: float(next(ticks)))


@unittest.skipUnless(HAVE_AV, "PyAV and NumPy are not installed")
class WhisperEngineTest(unittest.TestCase):
    def test_long_audio_never_reaches_the_model(self):
        engine, model = fake_engine(max_seconds=5)
        with self.assertRaisesRegex(AudioRejected, "audio too long"):
            engine.transcribe(encode(30, seekable=False), "en", "audio/webm")
        self.assertEqual(model.calls, [])

    def test_bounded_samples_are_passed_to_the_model(self):
        engine, model = fake_engine()
        transcript = engine.transcribe(encode(2, tone=True), "en", "audio/webm")
        samples, options = model.calls[0]
        self.assertEqual(str(samples.dtype), "float32")
        self.assertTrue(options["vad_filter"])
        self.assertFalse(options["condition_on_previous_text"])
        self.assertAlmostEqual(transcript.duration_sec, 2.0, delta=0.1)
        self.assertEqual(transcript.text, "hello")

    def test_reports_a_model_that_failed_to_load(self):
        def broken(*_a, **_k):
            raise RuntimeError("no weights")

        engine = WhisperEngine("small.en", "cpu", "int8", None, 185, loader=broken)
        self.assertFalse(engine.ready())
        self.assertEqual(engine.error, "RuntimeError")
        with self.assertRaises(EngineUnavailable):
            engine.transcribe(b"x", "en", "audio/webm")


@unittest.skipUnless(HAVE_AV, "PyAV and NumPy are not installed")
class TranscribeEndpointBombTest(unittest.TestCase):
    """End to end through HTTP: a tiny, very long upload is refused with 422, quickly."""

    def test_long_low_bitrate_upload_gets_422_without_running_the_model(self):
        engine, model = fake_engine(max_seconds=10)
        log = JsonLog(stream=_Sink())
        app = SpeechApp(TOKEN, engine, SimpleNamespace(voice_name=None, ready=lambda: False))
        httpd = SpeechHTTPServer(("127.0.0.1", 0), make_handler(app, log), log=log)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            data = encode(120, seekable=False)
            req = urllib.request.Request(
                f"http://127.0.0.1:{httpd.server_address[1]}/v1/transcribe", data=data, method="POST",
                headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "audio/webm;codecs=opus"},
            )
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(req, timeout=10)
            with caught.exception as err:
                self.assertEqual(err.code, 422)
                self.assertEqual(json.loads(err.read()), {"error": "audio too long"})
            self.assertEqual(model.calls, [])
        finally:
            httpd.shutdown()
            httpd.server_close()


class _Sink:
    def write(self, _s):
        return 0

    def flush(self):
        return None


if __name__ == "__main__":
    unittest.main()
