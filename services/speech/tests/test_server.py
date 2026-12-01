"""Speech service tests with stub engines (no models needed). Run: python -m unittest discover -s tests"""

import contextlib
import http.client
import io
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from cofoundry_speech.engines import AudioRejected, EngineUnavailable, PiperEngine, Segment, Transcript
from cofoundry_speech.server import JsonLog, SpeechApp, SpeechHTTPServer, make_handler

TOKEN = "t" * 40


class FakeStt:
    model_name = "fake-whisper"

    def __init__(self):
        self.calls = []
        self.fail = None

    def ready(self):
        return True

    def transcribe(self, audio, language, content_type):
        self.calls.append((len(audio), language, content_type))
        if self.fail:
            raise self.fail
        return Transcript("hello world", "en", 0.99, 1.5, [Segment(0.0, 1.5, " hello world", -0.2, 0.01, 1.1)], "fake-whisper")


class FakeTts:
    voice_name = "fake-voice"

    def ready(self):
        return True

    def synthesize(self, text):
        return b"RIFF" + text.encode()


class LogCapture(io.StringIO):
    """Thread-safe enough for JsonLog (it writes whole lines under its own lock)."""

    def records(self):
        return [json.loads(line) for line in self.getvalue().splitlines() if line.strip()]

    def wait_for(self, predicate, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            found = [r for r in self.records() if predicate(r)]
            if found:
                return found
            time.sleep(0.01)
        return []


def start_server(app, *, log=None, max_connections=16, socket_timeout=30.0, body_deadline=60.0):
    log = log or JsonLog(LogCapture())
    httpd = SpeechHTTPServer(
        ("127.0.0.1", 0),
        make_handler(app, log, socket_timeout=socket_timeout, body_deadline=body_deadline),
        max_connections=max_connections,
        log=log,
    )
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stt = FakeStt()
        cls.app = SpeechApp(TOKEN, cls.stt, FakeTts(), max_queue=2)
        cls.logs = LogCapture()
        cls.httpd = start_server(cls.app, log=JsonLog(cls.logs))
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def request(self, method, path, body=None, headers=None, token=TOKEN):
        req = urllib.request.Request(self.base + path, data=body, method=method)
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                return res.status, res.headers.get("Content-Type"), res.read()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.headers.get("Content-Type"), err.read()

    def test_requires_the_bearer_token(self):
        self.assertEqual(self.request("GET", "/healthz", token=None)[0], 401)
        self.assertEqual(self.request("GET", "/healthz", token="x" * 40)[0], 401)

    def test_health(self):
        status, _, body = self.request("GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["stt"], {"ready": True, "model": "fake-whisper"})

    def test_transcribe_returns_segments_with_confidence_fields(self):
        status, ctype, body = self.request("POST", "/v1/transcribe", b"\x1aE\xdf\xa3audio", {"Content-Type": "audio/webm;codecs=opus", "X-Language": "en"})
        self.assertEqual(status, 200)
        self.assertEqual(ctype, "application/json")
        data = json.loads(body)
        self.assertEqual(data["segments"][0], {"start": 0.0, "end": 1.5, "text": " hello world", "avgLogprob": -0.2, "noSpeechProb": 0.01, "compressionRatio": 1.1})
        self.assertEqual(set(data), {"text", "language", "languageProbability", "durationSec", "segments", "model"})

    def test_the_declared_container_reaches_the_engine_without_parameters(self):
        self.request("POST", "/v1/transcribe", b"OggS....", {"Content-Type": "Audio/Ogg; codecs=opus"})
        self.assertEqual(self.stt.calls[-1], (8, "en", "audio/ogg"))

    def test_rejects_bad_audio_requests(self):
        self.assertEqual(self.request("POST", "/v1/transcribe", b"x", {"Content-Type": "video/webm"})[0], 415)
        self.assertEqual(self.request("POST", "/v1/transcribe", b"x", {"Content-Type": "audio/flac"})[0], 415)
        self.assertEqual(self.request("POST", "/v1/transcribe", b"x", {"Content-Type": "audio/wav", "X-Language": "fr"})[0], 422)
        # Oversized bodies are refused from the Content-Length header, before any byte is read.
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1])
        conn.putrequest("POST", "/v1/transcribe")
        conn.putheader("Authorization", f"Bearer {TOKEN}")
        conn.putheader("Content-Type", "audio/wav")
        conn.putheader("Content-Length", str(4 * 1024 * 1024 + 1))
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 413)
        conn.close()

    def test_non_ascii_digits_in_content_length_are_refused(self):
        # Headers are decoded as Latin-1, so byte 0xB2 arrives as a superscript two: its
        # isdigit() is True but int() raises, which used to kill the handler thread silently.
        with socket.create_connection(self.httpd.server_address, timeout=5) as sock:
            sock.sendall(
                f"POST /v1/transcribe HTTP/1.0\r\nAuthorization: Bearer {TOKEN}\r\n"
                "Content-Type: audio/wav\r\nContent-Length: \u00b2\r\n\r\n".encode("latin-1")
            )
            self.assertTrue(sock.recv(4096).startswith(b"HTTP/1.0 413 "))

    def test_engine_errors_map_to_status_codes(self):
        self.stt.fail = AudioRejected("audio could not be decoded")
        self.assertEqual(self.request("POST", "/v1/transcribe", b"x", {"Content-Type": "audio/wav"})[0], 422)
        self.stt.fail = EngineUnavailable("no model")
        self.assertEqual(self.request("POST", "/v1/transcribe", b"x", {"Content-Type": "audio/wav"})[0], 503)
        # An unexpected engine error still gets an answer (and frees the slot), never a dropped
        # connection.
        self.stt.fail = RuntimeError("bug")
        for _ in range(3):  # more than max_queue=2: the slot is released every time
            status, _, body = self.request("POST", "/v1/transcribe", b"x", {"Content-Type": "audio/wav"})
            self.assertEqual((status, json.loads(body)), (500, {"error": "transcription failed"}))
        self.stt.fail = None

    def test_synthesize(self):
        status, ctype, body = self.request("POST", "/v1/synthesize", json.dumps({"text": "Hi there"}).encode(), {"Content-Type": "application/json"})
        self.assertEqual((status, ctype), (200, "audio/wav"))
        self.assertTrue(body.startswith(b"RIFF"))
        self.assertEqual(self.request("POST", "/v1/synthesize", json.dumps({"text": "x" * 1001}).encode(), {"Content-Type": "application/json"})[0], 422)
        self.assertEqual(self.request("POST", "/v1/synthesize", b"not json", {"Content-Type": "application/json"})[0], 422)

    def test_rejects_short_tokens_at_startup(self):
        with self.assertRaises(ValueError):
            SpeechApp("short", FakeStt(), FakeTts())

    def test_requests_are_logged_as_json_lines_with_the_api_request_id(self):
        rid = "6f1c2d9e-8a7b-4c3d-9e2f-0a1b2c3d4e5f"
        req = urllib.request.Request(self.base + "/v1/transcribe", data=b"audio-bytes", method="POST")
        req.add_header("Authorization", f"Bearer {TOKEN}")
        req.add_header("Content-Type", "audio/webm")
        req.add_header("X-Request-Id", rid)
        with urllib.request.urlopen(req, timeout=10) as res:
            self.assertEqual(res.headers.get("X-Request-Id"), rid)  # echoed for correlation
        (record,) = self.logs.wait_for(lambda r: r.get("requestId") == rid)
        self.assertEqual(record["service"], "cofoundry-speech")
        self.assertEqual(record["level"], "info")
        self.assertEqual(record["event"], "speech.request")
        self.assertEqual((record["method"], record["path"], record["status"]), ("POST", "/v1/transcribe", 200))
        self.assertIsInstance(record["ms"], int)
        self.assertEqual(record["bytes"], len(b"audio-bytes"))
        self.assertRegex(record["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
        # Metadata only: never audio, text or credentials.
        raw = self.logs.getvalue()
        self.assertNotIn("audio-bytes", raw)
        self.assertNotIn(TOKEN, raw)

    def test_rejections_are_logged_with_their_fixed_reason_and_level(self):
        rid = "reject-1"
        self.stt.fail = AudioRejected("audio too long")
        try:
            self.request("POST", "/v1/transcribe", b"x", {"Content-Type": "audio/wav", "X-Request-Id": rid})
        finally:
            self.stt.fail = None
        (record,) = self.logs.wait_for(lambda r: r.get("requestId") == rid)
        self.assertEqual((record["level"], record["status"], record["error"]), ("warning", 422, "audio too long"))

    def test_levels_use_the_api_level_names(self):
        # The API writes logging level names in lower case (warning, critical); a collector alert
        # on level="warning" must also see speech rejections and refused connections.
        out = io.StringIO()
        log = JsonLog(out)
        for level in ("debug", "info", "warning", "error", "critical"):
            log.write(level, "m")
        self.assertEqual([json.loads(line)["level"] for line in out.getvalue().splitlines()],
                         ["debug", "info", "warning", "error", "critical"])
        for level in ("warn", "fatal", "WARNING"):
            with self.assertRaises(ValueError):
                log.write(level, "m")

    def test_a_refused_start_is_logged_at_critical(self):
        from unittest import mock

        from cofoundry_speech import server

        out = io.StringIO()
        with mock.patch.dict("os.environ", {"SPEECH_SERVICE_TOKEN": "short"}),                 contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            server.main()
        (record,) = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual((record["level"], record["event"]), ("critical", "speech.start_failed"))

    def test_untrusted_request_ids_are_not_logged(self):
        marker = "evil id with spaces"
        self.request("GET", "/healthz", headers={"X-Request-Id": marker})
        self.request("GET", "/healthz", headers={"X-Request-Id": "a" * 129})
        time.sleep(0.05)
        self.assertNotIn(marker, self.logs.getvalue())
        self.assertNotIn("a" * 129, self.logs.getvalue())


class HardeningTest(unittest.TestCase):
    def test_connections_beyond_the_cap_get_503_without_a_thread(self):
        logs = LogCapture()
        httpd = start_server(SpeechApp(TOKEN, FakeStt(), FakeTts()), log=JsonLog(logs), max_connections=1)
        addr = httpd.server_address
        idle = socket.create_connection(addr, timeout=5)  # holds the only slot
        try:
            time.sleep(0.1)
            with socket.create_connection(addr, timeout=5) as second:
                # Answered on accept, before the request is read (sending first could race the
                # close and turn the 503 into a connection reset: a fast failure either way).
                head = second.recv(4096)
            self.assertTrue(head.startswith(b"HTTP/1.0 503"), head)
            (refused,) = logs.wait_for(lambda r: r.get("event") == "speech.connections_exhausted")
            self.assertEqual(refused["level"], "warning")
            idle.close()
            deadline = time.monotonic() + 5
            while True:  # the slot is released when the idle connection's thread ends
                conn = http.client.HTTPConnection(*addr, timeout=5)
                conn.request("GET", "/healthz", headers={"Authorization": f"Bearer {TOKEN}"})
                status = conn.getresponse().status
                conn.close()
                if status == 200 or time.monotonic() > deadline:
                    break
                time.sleep(0.05)
            self.assertEqual(status, 200)
        finally:
            idle.close()
            httpd.shutdown()
            httpd.server_close()

    def test_a_trickling_body_is_cut_off_by_the_body_deadline(self):
        # Each byte arrives well within the 2 s socket timeout, so only the total deadline
        # (0.3 s) can end this upload; before, one slow sender could hold a thread for hours.
        httpd = start_server(SpeechApp(TOKEN, FakeStt(), FakeTts()), socket_timeout=2.0, body_deadline=0.3)
        try:
            with socket.create_connection(httpd.server_address, timeout=5) as sock:
                sock.sendall(
                    f"POST /v1/transcribe HTTP/1.0\r\nAuthorization: Bearer {TOKEN}\r\n"
                    "Content-Type: audio/webm\r\nContent-Length: 1000\r\n\r\n".encode()
                )
                started = time.monotonic()
                for delay in (0.0, 0.1, 0.1, 0.2):  # the last byte lands after the deadline
                    time.sleep(delay)
                    sock.sendall(b"x")
                response = sock.recv(4096)  # nothing more is sent, so no reset races the reply
                self.assertTrue(response.startswith(b"HTTP/1.0 408"), response)
                self.assertLess(time.monotonic() - started, 1.5)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_a_stalled_connection_is_dropped_by_the_socket_timeout(self):
        httpd = start_server(SpeechApp(TOKEN, FakeStt(), FakeTts()), max_connections=1, socket_timeout=0.3)
        try:
            with socket.create_connection(httpd.server_address, timeout=5) as stalled:
                stalled.sendall(b"GET /healthz HTTP/1.0\r\n")  # never finishes its headers
                stalled.settimeout(3)
                self.assertEqual(stalled.recv(4096), b"")  # server closed it after the timeout
        finally:
            httpd.shutdown()
            httpd.server_close()


class PiperEngineTest(unittest.TestCase):
    def test_reports_missing_voice_as_unavailable(self):
        engine = PiperEngine("/nonexistent/voice.onnx")
        self.assertFalse(engine.ready())
        with self.assertRaises(EngineUnavailable):
            engine.synthesize("hello")

    def _engine_with_voice(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        voice = os.path.join(tmp.name, "voice.onnx")
        for path in (voice, voice + ".json"):
            with open(path, "wb"):
                pass
        return PiperEngine(voice)

    def test_reads_the_wav_from_a_file_path_and_removes_it(self):
        # Piper gets a real path, never "-f -" (which fails on Windows), and the file is removed.
        seen = {}

        def fake_run(cmd, **kwargs):
            out = cmd[cmd.index("-f") + 1]
            self.assertNotEqual(out, "-")
            seen["path"] = out
            seen["input"] = kwargs["input"]
            with open(out, "wb") as f:
                f.write(b"RIFF....WAVE")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        with mock.patch("cofoundry_speech.engines.subprocess.run", fake_run):
            wav = self._engine_with_voice().synthesize("Hello\n  there")
        self.assertEqual(wav, b"RIFF....WAVE")
        self.assertEqual(seen["input"], b"Hello there")
        self.assertFalse(os.path.exists(seen["path"]))

    def test_failed_synthesis_is_unavailable_and_removes_the_file(self):
        seen = {}

        def fake_run(cmd, **kwargs):
            seen["path"] = cmd[cmd.index("-f") + 1]
            return subprocess.CompletedProcess(cmd, 1, b"", b"boom")

        with mock.patch("cofoundry_speech.engines.subprocess.run", fake_run):
            with self.assertRaises(EngineUnavailable):
                self._engine_with_voice().synthesize("hello")
        self.assertFalse(os.path.exists(seen["path"]))


if __name__ == "__main__":
    unittest.main()
