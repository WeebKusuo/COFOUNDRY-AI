"""Plausibility check for answer recordings, BEFORE they are sent to the speech service (audit
gap M16: a few MB of very-low-bitrate audio can decode to hours of samples, so the speech
service would spend gigabytes of memory and a minute of CPU before answering "too long").

``probe_audio(data, content_type, max_seconds)`` never decodes audio. It walks the container
and computes an UPPER BOUND of the decoded length from what a decoder must output, which a
forged header or timestamp cannot shrink:

* ``audio/webm`` (Matroska/WebM, Opus): every (Simple)Block frame's Opus TOC byte gives the
  exact number of samples it decodes to (RFC 6716 section 3.1; at most 120 ms per packet).
  Unknown-size Segment/Cluster elements (written by browsers' MediaRecorder) are supported.
  Tracks with ``ContentEncodings`` (header stripping, compression, encryption) are refused: the
  stored frame bytes, TOC included, would not be the decoded ones.
* ``audio/ogg`` (Ogg, Opus): the same per-packet TOC rule over the reassembled packets.
* ``audio/mp4`` (ISO BMFF, AAC — Safari's MediaRecorder): sample counts from ``stsz``/``stz2``
  and fragment ``trun`` boxes (the only samples a demuxer reads) times 1024 core samples at the
  AudioSpecificConfig rate, multiplied by the number of non-empty edits; exactly one sample
  description (``stsd`` entry) is accepted.
* ``audio/mpeg`` (MP3/MP2/MP1): the frame chain's samples per frame and sample rate.
* ``audio/wav`` (PCM, float, A-law, mu-law): data bytes / (rate x channels x sample bytes).

Anything else — bytes that do not match the declared type, another codec, more than one
stream, malformed or truncated structure, or more than ``MAX_UNITS`` structural units — is
refused; legitimate browser recordings never look like that. Parsing stops as soon as the bound
passes ``max_seconds``, so the work per upload is bounded (a few thousand units for a
3-minute answer) whatever the file claims. Nothing is logged or stored here.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..shared import base_content_type

#: Structural units (elements, pages, packets, boxes, frames) visited at most per upload. A
#: 3-minute browser recording needs well under 20,000.
MAX_UNITS = 200_000

#: Opus decodes at 48 kHz; a packet is at most 120 ms.
_OPUS_RATE = 48_000
_OPUS_MAX_PACKET = 5_760
_SILK = (480, 960, 1920, 2880)
_HYBRID = (480, 960)
_CELT = (120, 240, 480, 960)


@dataclass(frozen=True)
class AudioProbe:
    ok: bool
    #: Why the upload was refused: ``format_mismatch`` | ``unsupported_codec`` | ``malformed`` |
    #: ``too_long`` | ``too_complex`` (None when ok).
    reason: str | None
    #: Upper bound of the decoded length in seconds (when computed).
    duration_bound: float | None
    container: str | None


class _Refused(Exception):
    def __init__(self, reason: str, bound: float | None = None):
        super().__init__(reason)
        self.reason = reason
        self.bound = bound


class _Budget:
    def __init__(self, max_seconds: float):
        self.units = 0
        self.max_seconds = max_seconds

    def tick(self, n: int = 1) -> None:
        self.units += n
        if self.units > MAX_UNITS:
            raise _Refused("too_complex")

    def check(self, seconds: float) -> None:
        if seconds > self.max_seconds:
            raise _Refused("too_long", seconds)


def opus_packet_samples(packet: bytes | bytearray) -> int:
    """48 kHz samples an Opus packet decodes to; an empty or invalid packet counts as the
    120 ms maximum (conservative: never under-estimates)."""
    if not packet:
        return _OPUS_MAX_PACKET
    toc = packet[0]
    config = toc >> 3
    if config < 12:
        frame = _SILK[config % 4]
    elif config < 16:
        frame = _HYBRID[config % 2]
    else:
        frame = _CELT[config % 4]
    code = toc & 3
    if code == 0:
        count = 1
    elif code in (1, 2):
        count = 2
    else:
        if len(packet) < 2 or packet[1] & 0x3F == 0:
            return _OPUS_MAX_PACKET
        count = packet[1] & 0x3F
    return min(frame * count, _OPUS_MAX_PACKET)


# ------------------------------------------------------------------------------- WebM / Matroska
_EBML = 0x1A45DFA3
_DOCTYPE = 0x4282
_SEGMENT = 0x18538067
_CLUSTER = 0x1F43B675
_TRACKS = 0x1654AE6B
_TRACK_ENTRY = 0xAE
_TRACK_NUMBER = 0xD7
_TRACK_TYPE = 0x83
_CODEC_ID = 0x86
_SIMPLE_BLOCK = 0xA3
_BLOCK_GROUP = 0xA0
_BLOCK = 0xA1
#: TrackEntry > ContentEncodings: header stripping or zlib/bzlib/lzo compression (or
#: encryption) of every frame. A demuxer restores or inflates the frames before decoding, so the
#: stored bytes (and their Opus TOC) would not be what is decoded; MediaRecorder never writes it.
_CONTENT_ENCODINGS = 0x6D80
#: Masters whose children are walked (all others are skipped by size).
_DESCEND = frozenset({_SEGMENT, _CLUSTER, _TRACKS, _TRACK_ENTRY, _BLOCK_GROUP})


def _vint(data: bytes, pos: int, *, marker: bool) -> tuple[int, int, bool]:
    """(value, length, unknown-size) of the EBML variable-length integer at ``pos``."""
    if pos >= len(data) or data[pos] == 0:
        raise _Refused("malformed")
    length = 9 - data[pos].bit_length()
    if pos + length > len(data):
        raise _Refused("malformed")
    raw = int.from_bytes(data[pos:pos + length], "big")
    if marker:
        return raw, length, False
    mask = (1 << (7 * length)) - 1
    value = raw & mask
    return value, length, value == mask


def _block_samples(payload: bytes, budget: _Budget) -> int:
    _, n, _ = _vint(payload, 0, marker=False)  # track number
    p = n + 2  # 16-bit relative timecode
    if p >= len(payload):
        raise _Refused("malformed")
    lacing = (payload[p] >> 1) & 3
    p += 1
    if lacing == 0:
        return opus_packet_samples(payload[p:])
    if p >= len(payload):
        raise _Refused("malformed")
    frames = payload[p] + 1
    p += 1
    budget.tick(frames)
    sizes: list[int] = []
    if lacing == 1:  # Xiph
        for _ in range(frames - 1):
            size = 0
            while True:
                if p >= len(payload):
                    raise _Refused("malformed")
                b = payload[p]
                p += 1
                size += b
                if b != 255:
                    break
            sizes.append(size)
    elif lacing == 3:  # EBML
        first, n, _ = _vint(payload, p, marker=False)
        p += n
        sizes.append(first)
        for _ in range(frames - 2):
            raw, n, _ = _vint(payload, p, marker=False)
            p += n
            sizes.append(sizes[-1] + raw - ((1 << (7 * n - 1)) - 1))
    else:  # fixed size
        each = (len(payload) - p) // frames
        sizes = [each] * (frames - 1)
    last = len(payload) - p - sum(sizes)
    if last < 0 or any(s < 0 for s in sizes):
        raise _Refused("malformed")
    total = 0
    for size in [*sizes, last]:
        total += opus_packet_samples(payload[p:p + size])
        p += size
    return total


def _probe_webm(data: bytes, budget: _Budget) -> float:
    eid, n, _ = _vint(data, 0, marker=True)
    if eid != _EBML:
        raise _Refused("format_mismatch")
    size, m, unknown = _vint(data, n, marker=False)
    head_end = n + m + size
    if unknown or head_end > len(data):
        raise _Refused("malformed")
    doctype = None
    p = n + m
    while p < head_end:
        budget.tick()
        cid, a, _ = _vint(data, p, marker=True)
        csize, b, cunknown = _vint(data, p + a, marker=False)
        if cunknown or p + a + b + csize > head_end:
            raise _Refused("malformed")
        if cid == _DOCTYPE:
            doctype = data[p + a + b:p + a + b + csize].rstrip(b"\x00")
        p += a + b + csize
    if doctype not in (b"webm", b"matroska"):
        raise _Refused("format_mismatch")
    tracks: list[dict[str, object]] = []
    samples = 0
    p = head_end
    while p < len(data):
        budget.tick()
        eid, a, _ = _vint(data, p, marker=True)
        size, b, unknown = _vint(data, p + a, marker=False)
        p += a + b
        if eid == _CONTENT_ENCODINGS:
            raise _Refused("unsupported_codec")
        if eid in _DESCEND:
            if eid == _TRACK_ENTRY:
                tracks.append({})
            continue  # its children follow (known or unknown size)
        if unknown:
            raise _Refused("malformed")
        end = p + size
        if end > len(data):
            if eid not in (_SIMPLE_BLOCK, _BLOCK):
                raise _Refused("malformed")
            end = len(data)  # a recording cut off inside its last block
        payload = data[p:end]
        if eid in (_SIMPLE_BLOCK, _BLOCK):
            samples += _block_samples(payload, budget)
            budget.check(samples / _OPUS_RATE)
        elif tracks and eid == _CODEC_ID:
            tracks[-1]["codec"] = payload.rstrip(b"\x00")
        elif tracks and eid == _TRACK_TYPE:
            tracks[-1]["type"] = int.from_bytes(payload, "big")
        elif tracks and eid == _TRACK_NUMBER:
            tracks[-1]["number"] = int.from_bytes(payload, "big")
        p = end
    if len(tracks) != 1:
        raise _Refused("unsupported_codec" if tracks else "malformed")
    if tracks[0].get("codec") != b"A_OPUS" or tracks[0].get("type", 2) != 2:
        raise _Refused("unsupported_codec")
    return samples / _OPUS_RATE


# ------------------------------------------------------------------------------------- Ogg
def _probe_ogg(data: bytes, budget: _Budget) -> float:
    if data[:4] != b"OggS":
        raise _Refused("format_mismatch")
    serial: bytes | None = None
    packet_index = 0
    head = bytearray()
    length = 0
    samples = 0

    def finish() -> None:
        nonlocal packet_index, samples
        budget.tick()
        if packet_index == 0:
            if bytes(head[:8]) != b"OpusHead":
                raise _Refused("unsupported_codec")
        elif packet_index == 1:
            if bytes(head[:8]) != b"OpusTags":
                raise _Refused("malformed")
        else:
            samples += opus_packet_samples(head if length else b"")
            budget.check(samples / _OPUS_RATE)
        packet_index += 1

    p = 0
    first = True
    while p < len(data):
        budget.tick()
        if data[p:p + 4] != b"OggS" or p + 27 > len(data) or data[p + 4] != 0:
            raise _Refused("malformed")
        flags = data[p + 5]
        page_serial = data[p + 14:p + 18]
        if serial is None:
            serial = page_serial
        elif page_serial != serial:
            raise _Refused("unsupported_codec")  # several logical streams
        if first and flags & 0x01:
            raise _Refused("malformed")  # starts inside a packet
        first = False
        segments = data[p + 26]
        table = data[p + 27:p + 27 + segments]
        if len(table) != segments:
            raise _Refused("malformed")
        body = p + 27 + segments
        for lace in table:
            if body + lace > len(data):
                raise _Refused("malformed")
            if len(head) < 8:
                head += data[body:body + min(lace, 8 - len(head))]
            length += lace
            body += lace
            if lace < 255:
                finish()
                head = bytearray()
                length = 0
        p = body
    if length:
        finish()  # an unterminated last packet still decodes
    if packet_index < 2:
        raise _Refused("malformed")
    return samples / _OPUS_RATE


# ------------------------------------------------------------------------------------- WAV
_PCM_GUID_TAIL = bytes.fromhex("000000001000800000aa00389b71")


def _probe_wav(data: bytes, budget: _Budget) -> float:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise _Refused("format_mismatch")
    fmt: bytes | None = None
    data_bytes: int | None = None
    p = 12
    while p + 8 <= len(data):
        budget.tick()
        cid = data[p:p + 4]
        size = int.from_bytes(data[p + 4:p + 8], "little")
        p += 8
        if cid == b"fmt ":
            fmt = data[p:p + size]
        elif cid == b"data":
            remaining = len(data) - p
            # 0 / 0xFFFFFFFF (streaming writers) or a lying size: what is actually there.
            data_bytes = remaining if size == 0 or size > remaining else size
            break
        p += size + (size & 1)
    if fmt is None or len(fmt) < 16 or data_bytes is None:
        raise _Refused("malformed")
    tag = int.from_bytes(fmt[0:2], "little")
    channels = int.from_bytes(fmt[2:4], "little")
    rate = int.from_bytes(fmt[4:8], "little")
    bits = int.from_bytes(fmt[14:16], "little")
    if tag == 0xFFFE:  # WAVE_FORMAT_EXTENSIBLE: the sub-format decides
        if len(fmt) < 40 or fmt[26:40] != _PCM_GUID_TAIL:
            raise _Refused("unsupported_codec")
        tag = int.from_bytes(fmt[24:26], "little")
    if tag not in (1, 3, 6, 7):  # PCM, IEEE float, A-law, mu-law
        raise _Refused("unsupported_codec")
    sample_bytes = 1 if tag in (6, 7) else (bits + 7) // 8
    if not (1 <= channels <= 8 and 1_000 <= rate <= 384_000 and 1 <= sample_bytes <= 8):
        raise _Refused("malformed")
    return data_bytes / (rate * channels * sample_bytes)


# ------------------------------------------------------------------------------------- MPEG audio
_MPEG_RATES = {3: (44_100, 48_000, 32_000), 2: (22_050, 24_000, 16_000), 0: (11_025, 12_000, 8_000)}
_KBPS = {
    (3, 3): (0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    (3, 2): (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    (3, 1): (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    (2, 3): (0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    (2, 2): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}


def _probe_mpeg(data: bytes, budget: _Budget) -> float:
    p = 0
    if data[:3] == b"ID3":
        if len(data) < 10:
            raise _Refused("malformed")
        size = 0
        for b in data[6:10]:
            size = (size << 7) | (b & 0x7F)
        p = 10 + size + (10 if data[5] & 0x10 else 0)
    elif not (len(data) >= 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        raise _Refused("format_mismatch")
    seconds = 0.0
    frames = 0
    while p + 4 <= len(data):
        budget.tick()
        if data[p:p + 3] == b"TAG" and len(data) - p == 128:
            break  # ID3v1 trailer
        if data[p:p + 8] == b"APETAGEX":
            break
        h = int.from_bytes(data[p:p + 4], "big")
        version = (h >> 19) & 3
        layer = (h >> 17) & 3
        bitrate_index = (h >> 12) & 0xF
        rate_index = (h >> 10) & 3
        if (h >> 21) & 0x7FF != 0x7FF or version == 1 or layer == 0 or bitrate_index in (0, 15) \
                or rate_index == 3:
            raise _Refused("malformed")  # also refuses free-format streams
        rate = _MPEG_RATES[version][rate_index]
        kbps = _KBPS[(3 if version == 3 else 2, layer if version == 3 or layer == 3 else 2)][bitrate_index]
        padding = (h >> 9) & 1
        if layer == 3:  # Layer I
            per_frame = 384
            length = (12 * kbps * 1000 // rate + padding) * 4
        else:
            per_frame = 1152 if (layer == 2 or version == 3) else 576
            length = per_frame // 8 * kbps * 1000 // rate + padding
        if length < 4:
            raise _Refused("malformed")
        frames += 1
        seconds += per_frame / rate
        budget.check(seconds)
        p += length
    if frames == 0:
        raise _Refused("malformed")
    return seconds


# ------------------------------------------------------------------------------------- MP4 / AAC
_AAC_RATES = (96_000, 88_200, 64_000, 48_000, 44_100, 32_000, 24_000, 22_050, 16_000, 12_000,
              11_025, 8_000, 7_350)
_MP4_DESCEND = frozenset({b"moov", b"trak", b"mdia", b"minf", b"stbl", b"moof", b"traf", b"edts"})
#: AAC object types with frames of (at most) 1024 core samples: Main, LC, SSR, LTP, SBR, PS.
_AAC_OBJECTS = frozenset({1, 2, 3, 4, 5, 29})


class _Bits:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def read(self, n: int) -> int:
        v = 0
        for _ in range(n):
            byte = self.pos >> 3
            if byte >= len(self.data):
                raise _Refused("malformed")
            v = (v << 1) | ((self.data[byte] >> (7 - (self.pos & 7))) & 1)
            self.pos += 1
        return v


def _aac_core_rate(asc: bytes) -> int:
    bits = _Bits(asc)
    aot = bits.read(5)
    if aot == 31:
        aot = 32 + bits.read(6)
    index = bits.read(4)
    rate = bits.read(24) if index == 15 else (_AAC_RATES[index] if index < len(_AAC_RATES) else 0)
    if aot not in _AAC_OBJECTS or not 7_000 <= rate <= 96_000:
        raise _Refused("unsupported_codec")
    return rate


def _descriptor(data: bytes, p: int) -> tuple[int, int, int]:
    """(tag, payload start, payload length) of the MPEG-4 descriptor at ``p``."""
    if p >= len(data):
        raise _Refused("malformed")
    tag = data[p]
    p += 1
    length = 0
    for _ in range(4):
        if p >= len(data):
            raise _Refused("malformed")
        b = data[p]
        p += 1
        length = (length << 7) | (b & 0x7F)
        if not b & 0x80:
            break
    return tag, p, length


def _esds_rate(esds: bytes) -> int:
    tag, p, _ = _descriptor(esds, 4)  # after version/flags
    if tag != 0x03:
        raise _Refused("malformed")
    flags = esds[p + 2] if p + 2 < len(esds) else 0
    p += 3
    if flags & 0x80:
        p += 2
    if flags & 0x40:
        p += 1 + (esds[p] if p < len(esds) else 0)
    if flags & 0x20:
        p += 2
    tag, p, _ = _descriptor(esds, p)
    if tag != 0x04 or p >= len(esds):
        raise _Refused("malformed")
    if esds[p] not in (0x40, 0x66, 0x67, 0x68):  # MPEG-4 / MPEG-2 AAC
        raise _Refused("unsupported_codec")
    tag, p, length = _descriptor(esds, p + 13)
    if tag != 0x05:
        raise _Refused("malformed")
    return _aac_core_rate(esds[p:p + length])


def _probe_mp4(data: bytes, budget: _Budget) -> float:
    if data[4:8] != b"ftyp":
        raise _Refused("format_mismatch")
    state = {"traks": 0, "handler": None, "codec": None, "rate": None, "samples": 0, "edits": 0}

    def walk(start: int, end: int, depth: int = 0) -> None:
        if depth > 8:
            raise _Refused("malformed")  # real files nest at most 6 levels
        p = start
        while p + 8 <= end:
            budget.tick()
            size = int.from_bytes(data[p:p + 4], "big")
            kind = data[p + 4:p + 8]
            header = 8
            if size == 1:
                if p + 16 > end:
                    raise _Refused("malformed")
                size = int.from_bytes(data[p + 8:p + 16], "big")
                header = 16
            elif size == 0:
                size = end - p
            box_end = p + size
            if size < header or box_end > end:
                if kind != b"mdat":
                    raise _Refused("malformed")
                box_end = end  # a recording cut off inside its media data
            body = data[p + header:box_end]
            if kind in _MP4_DESCEND:
                if kind == b"trak":
                    state["traks"] += 1
                walk(p + header, box_end, depth + 1)
            elif kind == b"hdlr" and len(body) >= 12:
                state["handler"] = body[8:12]
            elif kind == b"stsd":
                # Exactly one sample entry: a demuxer may switch to a later entry (another
                # codec or AudioSpecificConfig rate) the bound would not describe.
                if (len(body) < 16 or state["codec"] is not None
                        or int.from_bytes(body[4:8], "big") != 1):
                    raise _Refused("unsupported_codec")
                state["codec"] = body[12:16]
                if body[12:16] == b"mp4a":
                    at = body.find(b"esds", 16)
                    if at < 4:
                        raise _Refused("unsupported_codec")
                    esize = int.from_bytes(body[at - 4:at], "big")
                    state["rate"] = _esds_rate(body[at + 4:at - 4 + esize])
            elif kind == b"stsz" and len(body) >= 12:
                state["samples"] += int.from_bytes(body[8:12], "big")
            elif kind == b"stz2" and len(body) >= 12:
                state["samples"] += int.from_bytes(body[8:12], "big")
            elif kind == b"trun" and len(body) >= 8:
                state["samples"] += int.from_bytes(body[4:8], "big")
            elif kind == b"elst" and len(body) >= 8:
                version = body[0]
                count = int.from_bytes(body[4:8], "big")
                width = 20 if version == 1 else 12
                budget.tick(count)
                for i in range(count):
                    entry = body[8 + i * width:8 + (i + 1) * width]
                    if len(entry) != width:
                        raise _Refused("malformed")
                    media = entry[8:16] if version == 1 else entry[4:8]
                    if media != b"\xff" * len(media):  # -1: an empty edit
                        state["edits"] += 1
            p = box_end
            if state["rate"]:
                budget.check(state["samples"] * 1024 / state["rate"] * max(1, state["edits"]))

    walk(0, len(data))
    if state["traks"] != 1:
        raise _Refused("unsupported_codec" if state["traks"] else "malformed")
    if state["handler"] != b"soun" or state["codec"] != b"mp4a" or not state["rate"]:
        raise _Refused("unsupported_codec")
    seconds = state["samples"] * 1024 / state["rate"] * max(1, state["edits"])
    budget.check(seconds)
    return seconds


_PROBES = {
    "audio/webm": ("webm", _probe_webm),
    "audio/ogg": ("ogg", _probe_ogg),
    "audio/wav": ("wav", _probe_wav),
    "audio/mpeg": ("mpeg", _probe_mpeg),
    "audio/mp4": ("mp4", _probe_mp4),
}


def probe_audio(data: bytes, content_type: str, max_seconds: float) -> AudioProbe:
    """Upper bound of the decoded length of ``data`` (declared as ``content_type``); refuses
    the upload when it would decode to more than ``max_seconds`` or cannot be bounded."""
    entry = _PROBES.get(base_content_type(content_type))
    if entry is None:
        return AudioProbe(False, "format_mismatch", None, None)
    container, probe = entry
    budget = _Budget(max_seconds)
    try:
        seconds = probe(bytes(data), budget)
    except _Refused as refused:
        return AudioProbe(False, refused.reason, refused.bound, container)
    except (IndexError, ValueError, KeyError, OverflowError, RecursionError):
        return AudioProbe(False, "malformed", None, container)
    if seconds > max_seconds:
        return AudioProbe(False, "too_long", seconds, container)
    return AudioProbe(True, None, seconds, container)


__all__ = ["MAX_UNITS", "AudioProbe", "opus_packet_samples", "probe_audio"]
