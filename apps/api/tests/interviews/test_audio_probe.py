"""Upload probe (audit gap M16): an upper bound of the decoded length computed from container
framing, so decompression bombs never reach the speech service."""

from __future__ import annotations

import shutil
import subprocess
import time

import pytest

from cofoundry_api.interviews.audio_probe import MAX_UNITS, opus_packet_samples, probe_audio

from .audio_files import (
    TOC_2_5MS,
    TOC_60MS,
    element,
    header_stripping,
    mp3_frames,
    mp4_aac,
    ogg_opus,
    opus_head,
    wav_pcm,
    wav_with,
    webm_opus,
    zlib_encoding,
)

CAP = 185  # audioMaxSeconds + 5


def bound(data: bytes, ctype: str):
    return probe_audio(data, ctype, CAP)


def test_opus_toc_gives_the_decoded_length():
    assert opus_packet_samples(bytes([0xF8])) == 960            # CELT 20 ms, one frame
    assert opus_packet_samples(bytes([TOC_2_5MS])) == 120       # CELT 2.5 ms
    assert opus_packet_samples(bytes([TOC_60MS])) == 2880       # SILK 60 ms
    assert opus_packet_samples(bytes([0xF8 | 1])) == 1920       # two equal frames
    assert opus_packet_samples(bytes([0xF8 | 3, 0x03])) == 2880  # code 3: three frames
    assert opus_packet_samples(bytes([0xF8 | 3, 0x30])) == 5760  # 48 x 20 ms is capped at 120 ms
    assert opus_packet_samples(b"") == 5760                     # empty: counted as the maximum


@pytest.mark.parametrize(("data", "ctype", "seconds"), [
    (webm_opus(10), "audio/webm;codecs=opus", 10),
    (webm_opus(30, toc=TOC_60MS, packet_ms=60), "audio/webm", 30),
    (ogg_opus(12), "audio/ogg", 12),
    (wav_pcm(3), "audio/wav", 3),
    (mp3_frames(5), "audio/mpeg", 5),
    (mp4_aac(8), "audio/mp4", 8),
    (mp4_aac(8, fragmented=True), "audio/mp4", 8),
    (webm_opus(180), "audio/webm", 180),
])
def test_accepts_plausible_recordings_and_bounds_their_length(data, ctype, seconds):
    r = bound(data, ctype)
    assert r.ok, r
    assert seconds - 0.1 <= r.duration_bound <= seconds + 0.1


def test_a_long_low_bitrate_file_is_refused_quickly():
    # The audit's probe: a long near-silent Opus file within the 4 MiB upload limit. 2.5 ms
    # packets are the worst case for the parser (most packets per second); it stops at the cap.
    bomb = webm_opus(1_400, toc=TOC_2_5MS, packet_ms=2.5, payload=b"")
    assert len(bomb) <= 4 * 1024 * 1024
    started = time.perf_counter()
    r = bound(bomb, "audio/webm")
    assert (r.ok, r.reason) == (False, "too_long")
    assert r.duration_bound is not None and CAP < r.duration_bound < CAP + 1
    assert time.perf_counter() - started < 2
    assert bound(ogg_opus(600), "audio/ogg").reason == "too_long"
    assert bound(mp3_frames(400), "audio/mpeg").reason == "too_long"
    assert bound(mp4_aac(400), "audio/mp4").reason == "too_long"
    assert bound(mp4_aac(400, fragmented=True), "audio/mp4").reason == "too_long"
    assert bound(wav_pcm(200, rate=8_000), "audio/wav").reason == "too_long"


def test_forged_headers_cannot_shrink_the_bound():
    # A WAV claiming a tiny sample rate decodes that many seconds.
    assert bound(wav_with(1, 1_000, 400_000), "audio/wav").reason == "too_long"
    # Compressed WAV codecs (e.g. GSM 6.10, tag 49) could expand far more: refused.
    assert bound(wav_with(49, 8_000, 1_000), "audio/wav").reason == "unsupported_codec"
    # Edit lists may repeat the media: the bound counts every non-empty edit.
    assert bound(mp4_aac(60, edits=4), "audio/mp4").reason == "too_long"
    assert bound(mp4_aac(60, edits=1), "audio/mp4").ok


def test_content_encoded_webm_tracks_are_refused():
    # Reviewer finding (M16): with header stripping the demuxer puts the stripped TOC byte back
    # in front of every frame, so the stored "2.5 ms" first bytes are not what is decoded. Here
    # every frame really decodes to 120 ms (TOC 0x1A): 60,000 frames, two hours of audio, that
    # the stored bytes alone bound at 150 s.
    plain = webm_opus(150, toc=TOC_2_5MS, packet_ms=2.5)
    assert bound(plain, "audio/webm").ok  # what the probe would see without the element
    stripped = webm_opus(150, toc=TOC_2_5MS, packet_ms=2.5, track_extra=header_stripping(b"\x1a"))
    r = bound(stripped, "audio/webm")
    assert (r.ok, r.reason) == (False, "unsupported_codec")
    # zlib-compressed frames: the stored bytes are not Opus packets at all.
    zipped = webm_opus(10, track_extra=zlib_encoding())
    assert bound(zipped, "audio/webm").reason == "unsupported_codec"


def test_mp4_with_more_than_one_sample_description_is_refused():
    # A demuxer may switch to a later sample entry (another codec or rate) the bound ignores.
    assert bound(mp4_aac(4), "audio/mp4").ok
    assert bound(mp4_aac(4, stsd_entries=2), "audio/mp4").reason == "unsupported_codec"
    assert bound(mp4_aac(4, stsd_count=2), "audio/mp4").reason == "unsupported_codec"
    assert bound(mp4_aac(4, stsd_count=0), "audio/mp4").reason == "unsupported_codec"
    assert bound(mp4_aac(4, stsd_boxes=2), "audio/mp4").reason == "unsupported_codec"


def test_refuses_mismatched_unsupported_or_malformed_uploads():
    assert bound(mp3_frames(2), "audio/webm").reason == "format_mismatch"
    assert bound(webm_opus(2), "audio/wav").reason == "format_mismatch"
    assert bound(b"\x01" * 8000, "audio/webm;codecs=opus").reason == "format_mismatch"
    assert bound(webm_opus(2), "video/webm").reason == "format_mismatch"
    assert bound(webm_opus(2, codec=b"A_VORBIS"), "audio/webm").reason == "unsupported_codec"
    assert bound(webm_opus(2, tracks=2), "audio/webm").reason == "unsupported_codec"
    assert bound(ogg_opus(2, head=b"\x01vorbis" + b"\x00" * 22), "audio/ogg").reason == "unsupported_codec"
    assert bound(ogg_opus(4, second_serial=True), "audio/ogg").reason == "unsupported_codec"
    assert bound(mp4_aac(2, handler=b"vide"), "audio/mp4").reason == "unsupported_codec"
    assert bound(mp4_aac(2, rate_index=13), "audio/mp4").reason == "unsupported_codec"
    # Truncated or corrupt structure.
    good = webm_opus(2)
    assert bound(good[:30], "audio/webm").ok is False
    assert bound(ogg_opus(2)[:40], "audio/ogg").reason == "malformed"
    assert bound(b"RIFF\x00\x00\x00\x00WAVE", "audio/wav").reason == "malformed"
    assert bound(mp3_frames(1) + b"\x00" * 50, "audio/mpeg").reason == "malformed"
    # Nested boxes deeper than any real file.
    nested = b"ftyp"
    for _ in range(20):
        nested = (8 + len(nested)).to_bytes(4, "big") + b"moov" + nested
    assert bound((16).to_bytes(4, "big") + b"ftypM4A \x00\x00\x02\x00" + nested, "audio/mp4").ok is False


def test_structure_work_is_bounded():
    # Millions of tiny Void elements: refused after MAX_UNITS, not parsed to the end.
    voids = element(0xEC, b"") * (MAX_UNITS + 10)
    data = webm_opus(1)
    started = time.perf_counter()
    r = bound(data + voids, "audio/webm")
    assert (r.ok, r.reason) == (False, "too_complex")
    assert time.perf_counter() - started < 3
    assert opus_head()[:8] == b"OpusHead"


FFMPEG = shutil.which("ffmpeg")


@pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")
@pytest.mark.parametrize(("ext", "ctype", "args"), [
    ("webm", "audio/webm", ["-c:a", "libopus", "-b:a", "32k"]),
    ("webm", "audio/webm", ["-c:a", "libopus", "-b:a", "48k", "-frame_duration", "60", "-live", "1"]),
    ("ogg", "audio/ogg", ["-c:a", "libopus", "-b:a", "32k"]),
    ("mp4", "audio/mp4", ["-ar", "48000", "-c:a", "aac"]),
    ("mp4", "audio/mp4", ["-ar", "48000", "-c:a", "aac", "-movflags",
                          "+frag_keyframe+empty_moov+default_base_moof", "-frag_duration", "1000000"]),
    ("mp3", "audio/mpeg", ["-c:a", "libmp3lame", "-b:a", "64k"]),
    ("wav", "audio/wav", ["-ar", "16000", "-c:a", "pcm_s16le"]),
])
def test_real_encoder_output(tmp_path, ext, ctype, args):
    """Files written by real muxers/encoders (ffmpeg) are accepted with an accurate bound."""
    out = tmp_path / f"a.{ext}"
    done = subprocess.run(
        [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=7", "-ac", "1", *args, str(out)],
        capture_output=True, timeout=60, check=False,
    )
    if done.returncode != 0:
        pytest.skip(f"this ffmpeg build cannot encode {args}")
    r = bound(out.read_bytes(), ctype)
    assert r.ok, r
    assert 6.9 <= r.duration_bound <= 7.2
