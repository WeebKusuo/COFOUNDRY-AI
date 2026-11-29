"""Answer-audio abuse (audit gap M16, API side): implausible uploads are refused before they
reach the speech service, and every attempt — refused ones included — counts toward the
per-question recording limit, reserved up front so parallel uploads cannot exceed it."""

from __future__ import annotations

import asyncio

from cofoundry_api.shared import INTERVIEW_LIMITS
from cofoundry_api.speech import SpeechError

from .audio_files import TOC_2_5MS, mp3_frames, webm_opus
from .test_conversation import AUDIO, STRONG, setup, upload

MAX = INTERVIEW_LIMITS["maxRecordingsPerTurn"]


def count_calls(cv) -> list[int]:
    """Counts transcription calls that reach the (mock) speech service."""
    calls: list[int] = []
    stt = cv.f.speech.stt
    real = stt.transcribe

    async def counted(audio, content_type="", signal=None):
        calls.append(len(audio))
        return await real(audio, content_type, signal)

    stt.transcribe = counted
    return calls


async def turn1(cv) -> dict:
    return (await cv.get())["turns"][1]


async def test_a_decompression_bomb_never_reaches_the_speech_service_and_counts(build_iv):
    cv = await setup(build_iv)
    await cv.start()
    calls = count_calls(cv)
    bomb = webm_opus(1_400, toc=TOC_2_5MS, packet_ms=2.5, payload=b"")  # < 4 MiB, ~23 minutes
    r = await upload(cv, 1, "audio/webm;codecs=opus", bomb)
    assert r.status_code == 422, r.text
    assert "at most 3 minutes" in r.json()["error"]["message"]
    assert calls == []
    assert (await turn1(cv))["recordingsUsed"] == 1
    # Bytes that are not what the content type says: refused, counted, never forwarded.
    wrong = await upload(cv, 1, "audio/webm", mp3_frames(2))
    assert wrong.status_code == 422
    assert "could not be processed" in wrong.json()["error"]["message"]
    garbage = await upload(cv, 1, "audio/ogg", b"\x01" * 8000)
    assert garbage.status_code == 422
    assert calls == []
    # The limit is used up by refused attempts: a fourth upload is refused before any work.
    limit = await upload(cv, 1)
    assert limit.status_code == 409
    assert f"at most {MAX} times" in limit.json()["error"]["message"]
    assert calls == []
    t = await turn1(cv)
    assert t["recordingsUsed"] == MAX and t["draft"] is None
    # The candidate can still type the answer.
    assert (await cv.answer(1, STRONG))["turns"][1]["answer"]["inputMode"] == "typed"


async def test_speech_service_rejections_and_too_long_results_count(build_iv):
    cv = await setup(build_iv)
    await cv.start()
    cv.f.speech.script.append(SpeechError("rejected", "422 from the service"))
    rejected = await upload(cv, 1)
    assert rejected.status_code == 422
    cv.f.speech.script.append({
        "text": "x", "language": "en", "languageProbability": 1, "durationSec": 900,
        "segments": [], "model": "small.en",
    })
    too_long = await upload(cv, 1)
    assert too_long.status_code == 422 and "at most 3 minutes" in too_long.json()["error"]["message"]
    ok = await upload(cv, 1)
    assert ok.status_code == 200, ok.text
    t = ok.json()["data"]["turns"][1]
    assert t["draft"]["recordingsUsed"] == 3 and t["recordingsUsed"] == 3
    assert (await upload(cv, 1)).status_code == 409


async def test_an_unavailable_speech_service_gives_the_attempt_back_once_per_question(build_iv):
    cv = await setup(build_iv)
    await cv.start()
    cv.f.speech.script.append(SpeechError("unavailable", "busy"))
    down = await upload(cv, 1)
    assert down.status_code == 503
    assert (await turn1(cv))["recordingsUsed"] == 0  # a transient outage costs nothing
    ok = await upload(cv, 1)
    assert ok.status_code == 200 and ok.json()["data"]["turns"][1]["draft"]["recordingsUsed"] == 1


async def test_a_recording_that_keeps_crashing_the_speech_service_is_counted(build_iv):
    # Reviewer finding (M16): a crash or connection reset while decoding an upload looks like
    # "unavailable". Giving every such attempt back would let one recording be retried without
    # limit; only the first is given back, the rest count toward the per-question limit.
    cv = await setup(build_iv)
    await cv.start()
    calls = count_calls(cv)
    for _ in range(MAX + 1):
        cv.f.speech.script.append(SpeechError("unavailable", "connection reset"))
        assert (await upload(cv, 1)).status_code == 503
    assert len(calls) == MAX + 1
    assert (await turn1(cv))["recordingsUsed"] == MAX
    limit = await upload(cv, 1)
    assert limit.status_code == 409 and len(calls) == MAX + 1
    rec = await cv.f.record(cv.iid)
    assert rec["turns"][1]["recordingReleases"] == 1
    # The internal counter is never part of a view.
    assert "recordingReleases" not in (await turn1(cv))
    # Not-configured speech services still always give the attempt back (on the next question).
    assert (await cv.answer(1, STRONG))["turns"][2]["recordingsUsed"] == 0
    for _ in range(MAX + 1):
        cv.f.speech.script.append(SpeechError("disabled", "off"))
        assert (await upload(cv, 2)).status_code == 503
    assert (await (cv.get()))["turns"][2]["recordingsUsed"] == 0


async def test_parallel_uploads_cannot_exceed_the_limit(build_iv):
    cv = await setup(build_iv)
    await cv.start()
    gate = asyncio.Event()
    started: list[int] = []
    stt = cv.f.speech.stt
    real = stt.transcribe

    async def slow(audio, content_type="", signal=None):
        started.append(1)
        await gate.wait()
        return await real(audio, content_type, signal)

    stt.transcribe = slow
    tasks = [asyncio.create_task(upload(cv, 1)) for _ in range(6)]

    async def settled() -> None:
        # MAX uploads wait inside the speech service; the others were refused up front.
        while not (len(started) >= MAX and sum(t.done() for t in tasks) >= 6 - MAX):
            await asyncio.sleep(0.01)

    await asyncio.wait_for(settled(), timeout=20)
    gate.set()
    results = await asyncio.gather(*tasks)
    codes = sorted(r.status_code for r in results)
    assert codes == [200] * MAX + [409] * (6 - MAX)
    assert len(started) == MAX  # only the reserved attempts reached the speech service
    assert (await turn1(cv))["recordingsUsed"] == MAX


async def test_the_founder_never_sees_recording_attempts(build_iv):
    cv = await setup(build_iv)
    await cv.start()
    assert (await upload(cv, 1, body=AUDIO)).status_code == 200
    founder_view = await cv.f.get(await cv.f.as_("founder"), cv.iid)
    assert founder_view["turns"] == []  # before submission the founder sees progress only
    mine = await cv.get()
    assert mine["turns"][0]["recordingsUsed"] is None  # the intro is not a question
    assert mine["turns"][1]["recordingsUsed"] == 1
