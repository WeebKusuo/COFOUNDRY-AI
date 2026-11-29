"""Tiny but structurally valid recordings for tests (no encoder needed): the speech service is
mocked, so only the container framing matters — exactly what the upload probe reads.

* ``webm_opus`` mirrors browser MediaRecorder output: unknown-size Segment and Cluster, one
  Opus track, one SimpleBlock per packet.
* ``ogg_opus`` / ``wav_pcm`` / ``mp3_frames`` / ``mp4_aac`` cover the other accepted types.
"""

from __future__ import annotations

import io
import math
import wave

#: Opus TOC bytes: CELT fullband 20 ms (config 31) and 2.5 ms (config 28), SILK 60 ms (config 3).
TOC_20MS = 0xF8
TOC_2_5MS = 0xE0
TOC_60MS = 0x18


def _ebml_id(value: int) -> bytes:
    return value.to_bytes((value.bit_length() + 7) // 8, "big")


def _ebml_size(n: int) -> bytes:
    for length in range(1, 9):
        if n < (1 << (7 * length)) - 1:
            return (n | (1 << (7 * length))).to_bytes(length, "big")
    raise ValueError(n)


UNKNOWN_SIZE = b"\x01\xff\xff\xff\xff\xff\xff\xff"


def element(eid: int, payload: bytes) -> bytes:
    return _ebml_id(eid) + _ebml_size(len(payload)) + payload


def opus_head(channels: int = 1) -> bytes:
    return (b"OpusHead" + bytes([1, channels]) + (312).to_bytes(2, "little")
            + (48_000).to_bytes(4, "little") + b"\x00\x00" + b"\x00")


def webm_opus(seconds: float = 2.0, *, toc: int = TOC_20MS, packet_ms: float = 20,
              codec: bytes = b"A_OPUS", tracks: int = 1, payload: bytes = b"\xff\xfe",
              track_extra: bytes = b"") -> bytes:
    header = element(0x1A45DFA3, element(0x4286, b"\x01") + element(0x4282, b"webm")
                     + element(0x4287, b"\x04"))
    entries = b"".join(
        element(0xAE, element(0xD7, bytes([n + 1])) + element(0x83, b"\x02")
                + element(0x86, codec) + element(0x63A2, opus_head()) + track_extra)
        for n in range(tracks)
    )
    info = element(0x1549A966, element(0x2AD7B1, (1_000_000).to_bytes(3, "big")))
    packets = int(round(seconds * 1000 / packet_ms))
    blocks = b"".join(
        element(0xA3, b"\x81" + ((i * int(packet_ms)) % 30000).to_bytes(2, "big") + b"\x80"
                + bytes([toc]) + payload)
        for i in range(packets)
    )
    cluster = _ebml_id(0x1F43B675) + UNKNOWN_SIZE + element(0xE7, b"\x00") + blocks
    return header + _ebml_id(0x18538067) + UNKNOWN_SIZE + info + element(0x1654AE6B, entries) + cluster


def header_stripping(stripped: bytes) -> bytes:
    """TrackEntry > ContentEncodings with header stripping (ContentCompAlgo 3): a demuxer puts
    ``stripped`` back in front of every stored frame before decoding."""
    compression = element(0x5034, element(0x4254, b"\x03") + element(0x4255, stripped))
    return element(0x6D80, element(0x6240, element(0x5031, b"\x00") + element(0x5032, b"\x01")
                                   + compression))


def zlib_encoding() -> bytes:
    """TrackEntry > ContentEncodings with zlib compression (ContentCompAlgo 0)."""
    return element(0x6D80, element(0x6240, element(0x5034, element(0x4254, b"\x00"))))


def _ogg_page(flags: int, granule: int, seq: int, packets: list[bytes], serial: int = 7) -> bytes:
    lacing = bytearray()
    for p in packets:
        lacing += b"\xff" * (len(p) // 255) + bytes([len(p) % 255])
    return (b"OggS" + bytes([0, flags]) + granule.to_bytes(8, "little") + serial.to_bytes(4, "little")
            + seq.to_bytes(4, "little") + b"\x00\x00\x00\x00" + bytes([len(lacing)]) + bytes(lacing)
            + b"".join(packets))


def ogg_opus(seconds: float = 2.0, *, toc: int = TOC_20MS, packet_ms: float = 20,
             head: bytes | None = None, second_serial: bool = False) -> bytes:
    tags = b"OpusTags" + (4).to_bytes(4, "little") + b"test" + (0).to_bytes(4, "little")
    out = _ogg_page(0x02, 0, 0, [head or opus_head()]) + _ogg_page(0, 0, 1, [tags])
    packets = [bytes([toc, 0xAA, 0xBB]) for _ in range(int(round(seconds * 1000 / packet_ms)))]
    seq = 2
    for i in range(0, len(packets), 50):
        out += _ogg_page(0, (i + 50) * 960, seq, packets[i:i + 50], serial=9 if second_serial and seq == 3 else 7)
        seq += 1
    return out


def wav_pcm(seconds: float = 2.0, rate: int = 16_000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return buf.getvalue()


def wav_with(fmt_tag: int, rate: int, data_bytes: int, bits: int = 16) -> bytes:
    fmt = (fmt_tag.to_bytes(2, "little") + (1).to_bytes(2, "little") + rate.to_bytes(4, "little")
           + (rate * 2).to_bytes(4, "little") + (2).to_bytes(2, "little") + bits.to_bytes(2, "little"))
    body = b"WAVE" + b"fmt " + len(fmt).to_bytes(4, "little") + fmt + b"data" \
        + data_bytes.to_bytes(4, "little") + b"\x00" * data_bytes
    return b"RIFF" + len(body).to_bytes(4, "little") + body


def mp3_frames(seconds: float = 2.0, *, header: int = 0xFFFB9064) -> bytes:
    """MPEG-1 Layer III, 128 kbps, 44.1 kHz frames (1152 samples, 417 bytes) by default."""
    frames = math.ceil(seconds * 44_100 / 1152)
    return b"ID3" + b"\x04\x00\x00" + b"\x00\x00\x00\x00" + (header.to_bytes(4, "big") + b"\x00" * 413) * frames


def _box(kind: bytes, payload: bytes) -> bytes:
    return (8 + len(payload)).to_bytes(4, "big") + kind + payload


def _descriptor(tag: int, payload: bytes) -> bytes:
    n = len(payload)
    return bytes([tag, 0x80 | (n >> 21) & 0x7F, 0x80 | (n >> 14) & 0x7F, 0x80 | (n >> 7) & 0x7F, n & 0x7F]) + payload


def mp4_aac(seconds: float = 2.0, *, rate_index: int = 3, rate: int = 48_000, edits: int = 0,
            fragmented: bool = False, handler: bytes = b"soun", stsd_entries: int = 1,
            stsd_count: int | None = None, stsd_boxes: int = 1) -> bytes:
    asc = ((2 << 11) | (rate_index << 7) | (1 << 3)).to_bytes(2, "big")  # AAC-LC, mono
    esds = _box(b"esds", b"\x00\x00\x00\x00" + _descriptor(0x03, b"\x00\x01\x00" + _descriptor(
        0x04, bytes([0x40, 0x15]) + b"\x00\x00\x00" + b"\x00" * 8 + _descriptor(0x05, asc))))
    mp4a = _box(b"mp4a", b"\x00" * 6 + b"\x00\x01" + b"\x00" * 8 + (1).to_bytes(2, "big")
                + (16).to_bytes(2, "big") + b"\x00\x00\x00\x00" + (rate << 16).to_bytes(4, "big") + esds)
    count = stsd_entries if stsd_count is None else stsd_count
    stsd = _box(b"stsd", b"\x00\x00\x00\x00" + count.to_bytes(4, "big") + mp4a * stsd_entries) * stsd_boxes
    frames = math.ceil(seconds * rate / 1024)
    stsz = _box(b"stsz", b"\x00\x00\x00\x00" + (6).to_bytes(4, "big")
                + (0 if fragmented else frames).to_bytes(4, "big"))
    hdlr = _box(b"hdlr", b"\x00" * 8 + handler + b"\x00" * 13)
    edts = b""
    if edits:
        entries = b"".join((1000).to_bytes(4, "big") + (0).to_bytes(4, "big") + b"\x00\x01\x00\x00"
                           for _ in range(edits))
        edts = _box(b"edts", _box(b"elst", b"\x00\x00\x00\x00" + edits.to_bytes(4, "big") + entries))
    trak = _box(b"trak", edts + _box(b"mdia", hdlr + _box(b"minf", _box(b"stbl", stsd + stsz))))
    out = _box(b"ftyp", b"M4A \x00\x00\x02\x00isomM4A ") + _box(b"moov", trak)
    if fragmented:
        for i in range(0, frames, 47):
            n = min(47, frames - i)
            out += _box(b"moof", _box(b"traf", _box(b"trun", b"\x00\x00\x00\x00" + n.to_bytes(4, "big"))))
            out += _box(b"mdat", b"\x00" * 6 * n)
    else:
        out += _box(b"mdat", b"\x00" * 6 * frames)
    return out
