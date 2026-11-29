"""User-supplied URL validation (Section 23).

Port of ``packages/shared/src/url.ts``.

The TS code relies on the WHATWG URL parser (``new URL(raw)``), whose behaviour differs a lot
from ``urllib.parse`` (it canonicalises ``0x7f.1`` / ``2130706433`` to ``127.0.0.1``, applies
IDNA, percent-encodes paths, resolves dot segments, treats ``\\`` as ``/`` in special URLs, strips
tabs and newlines, etc.). This module therefore contains a private implementation of the parts of
the WHATWG URL Standard (https://url.spec.whatwg.org/) that the check depends on: scheme,
authority/userinfo, host (domain-to-ASCII, IPv4 and IPv6 parsing), port, path and query
serialisation. Fragments are always rejected by the check, so they are only located, not
serialised. Parsing is done without a base URL, exactly like ``new URL(raw)``.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Final, Literal, TypedDict

from ._jscompat import utf16_len
from .constants import LIMITS

__all__ = [
    "HttpsUrlRejection",
    "HttpsUrlOk",
    "HttpsUrlRejected",
    "HttpsUrlCheck",
    "check_https_url",
]

HttpsUrlRejection = Literal[
    "too_long",
    "invalid",
    "not_https",
    "credentials",
    "fragment",
    "port",
    "local_host",
    "ip_literal",
]


class HttpsUrlOk(TypedDict):
    ok: Literal[True]
    url: str


class HttpsUrlRejected(TypedDict):
    ok: Literal[False]
    reason: HttpsUrlRejection


HttpsUrlCheck = HttpsUrlOk | HttpsUrlRejected

_IPV4: Final = re.compile(r"\d{1,3}(\.\d{1,3}){3}", re.ASCII)


def check_https_url(raw: str) -> HttpsUrlCheck:
    """Section 23: accept user-supplied URLs only with https scheme, no credentials, no
    localhost, no .local host, no IP literal, no fragment and no nonstandard port.

    Parsed with the WHATWG URL parser, never substring checks. Syntax validity never means the
    link was fetched or verified.
    """
    # String.length counts UTF-16 code units.
    if utf16_len(raw) > LIMITS["urlMaxChars"]:
        return {"ok": False, "reason": "too_long"}
    url = _parse_url(raw)
    if url is None:
        return {"ok": False, "reason": "invalid"}
    if url.scheme != "https":
        return {"ok": False, "reason": "not_https"}
    if url.username != "" or url.password != "":
        return {"ok": False, "reason": "credentials"}
    if url.fragment or "#" in raw:
        return {"ok": False, "reason": "fragment"}
    if url.port is not None:
        return {"ok": False, "reason": "port"}
    host = (url.host or "").lower()
    if host.endswith("."):
        host = host[:-1]
    # IP literals first: the WHATWG parser canonicalises 0x7f.1, 2130706433 etc. to dotted IPv4.
    if host.startswith("[") or _IPV4.fullmatch(host):
        return {"ok": False, "reason": "ip_literal"}
    if host == "" or "." not in host:
        return {"ok": False, "reason": "local_host"}
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return {"ok": False, "reason": "local_host"}
    return {"ok": True, "url": url.href()}


# =============================================================================================
# WHATWG URL parsing (private)
# =============================================================================================

_SPECIAL_PORTS: Final = {"ftp": 21, "file": None, "http": 80, "https": 443, "ws": 80, "wss": 443}
_SCHEME: Final = re.compile(r"[A-Za-z][A-Za-z0-9+\-.]*:")
_C0_OR_SPACE: Final = "".join(chr(c) for c in range(0x21))
_ASCII_DIGITS: Final = frozenset("0123456789")
_ASCII_HEX: Final = frozenset("0123456789abcdefABCDEF")
_ASCII_ALPHA: Final = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")

_FORBIDDEN_HOST: Final = frozenset("\x00\t\n\r #/:<>?@[\\]^|")
_FORBIDDEN_DOMAIN: Final = _FORBIDDEN_HOST | frozenset(chr(c) for c in range(0x20)) | {"%", "\x7f"}

# Percent-encode sets (code points other than C0 controls / > U+007E that are encoded).
_QUERY_SET: Final = frozenset(' "#<>')
_SPECIAL_QUERY_SET: Final = _QUERY_SET | {"'"}
_PATH_SET: Final = _QUERY_SET | frozenset("?^`{}")


@dataclass
class _Url:
    scheme: str
    username: str = ""
    password: str = ""
    host: str | None = None
    port: int | None = None
    path: list[str] | str | None = None  # list for hierarchical paths, str for opaque paths
    query: str | None = None
    fragment: str | None = None

    def href(self) -> str:
        out = self.scheme + ":"
        if self.host is not None:
            out += "//"
            if self.username or self.password:
                out += self.username
                if self.password:
                    out += ":" + self.password
                out += "@"
            out += self.host
            if self.port is not None:
                out += f":{self.port}"
        if isinstance(self.path, str):
            out += self.path
        else:
            segments = self.path or []
            if self.host is None and len(segments) > 1 and segments[0] == "":
                out += "/."
            out += "".join("/" + s for s in segments)
        if self.query is not None:
            out += "?" + self.query
        if self.fragment is not None:
            out += "#" + self.fragment
        return out


def _percent_encode(text: str, encode_set: frozenset[str]) -> str:
    out = []
    for ch in text:
        cp = ord(ch)
        if cp < 0x20 or cp > 0x7E or ch in encode_set:
            out.extend(f"%{b:02X}" for b in ch.encode("utf-8"))
        else:
            out.append(ch)
    return "".join(out)


def _percent_decode(text: str) -> bytes:
    data = text.encode("utf-8")
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        if b == 0x25 and i + 2 < n and {chr(data[i + 1]), chr(data[i + 2])} <= _ASCII_HEX:
            out.append(int(data[i + 1 : i + 3], 16))
            i += 3
        else:
            out.append(b)
            i += 1
    return bytes(out)


def _to_scalar_values(text: str) -> str:
    """JS converts a string argument of ``new URL`` to scalar values (lone surrogates -> U+FFFD)."""
    return re.sub("[\ud800-\udfff]", "\ufffd", text)


def _parse_url(raw: str) -> _Url | None:
    text = _to_scalar_values(raw).strip(_C0_OR_SPACE)
    text = text.replace("\t", "").replace("\n", "").replace("\r", "")
    m = _SCHEME.match(text)
    if m is None:
        return None  # "no scheme state" without a base URL: failure
    scheme = m.group()[:-1].lower()
    rest = text[m.end() :]
    if scheme == "file":
        return _parse_file(rest)
    if scheme in _SPECIAL_PORTS:
        # Special authority (ignore) slashes: any run of "/" and "\" is skipped.
        rest = rest.lstrip("/\\")
        return _parse_authority_and_path(scheme, rest, special=True)
    if rest.startswith("//"):
        return _parse_authority_and_path(scheme, rest[2:], special=False)
    url = _Url(scheme)
    if rest.startswith("/"):
        _parse_path_query_fragment(url, rest, special=False)
    else:
        # Opaque path: only C0 controls are encoded; query and fragment as usual.
        body, query, fragment = _split_query_fragment(rest)
        url.path = _percent_encode(body, frozenset())
        url.query = None if query is None else _percent_encode(query, _QUERY_SET)
        url.fragment = fragment
    return url


def _split_query_fragment(text: str) -> tuple[str, str | None, str | None]:
    fragment = None
    hash_at = text.find("#")
    if hash_at >= 0:
        text, fragment = text[:hash_at], text[hash_at + 1 :]
    query = None
    q_at = text.find("?")
    if q_at >= 0:
        text, query = text[:q_at], text[q_at + 1 :]
    return text, query, fragment


def _parse_authority_and_path(scheme: str, rest: str, *, special: bool) -> _Url | None:
    url = _Url(scheme)
    ends = "/\\?#" if special else "/?#"
    end = len(rest)
    for idx, ch in enumerate(rest):
        if ch in ends:
            end = idx
            break
    authority, remainder = rest[:end], rest[end:]

    at = authority.rfind("@")
    if at >= 0:
        userinfo, hostport = authority[:at], authority[at + 1 :]
        if hostport == "":
            return None  # host-missing
        user, sep, password = userinfo.partition(":")
        user_set = _PATH_SET | frozenset("/:;=@[\\]|")
        url.username = _percent_encode(user, user_set)
        url.password = _percent_encode(password, user_set) if sep else ""
    else:
        hostport = authority

    # Host state: a ":" outside brackets starts the port.
    host_text, port_text = hostport, None
    in_brackets = False
    for idx, ch in enumerate(hostport):
        if ch == "[":
            in_brackets = True
        elif ch == "]":
            in_brackets = False
        elif ch == ":" and not in_brackets:
            host_text, port_text = hostport[:idx], hostport[idx + 1 :]
            break
    if port_text is not None and host_text == "":
        return None  # host-missing
    if special and host_text == "":
        return None
    host = _parse_host(host_text, opaque=not special)
    if host is None:
        return None
    url.host = host
    if port_text:
        if any(c not in _ASCII_DIGITS for c in port_text):
            return None
        port = int(port_text)
        if port > 65535:
            return None
        url.port = None if _SPECIAL_PORTS.get(scheme, -1) == port else port

    _parse_path_query_fragment(url, remainder, special=special)
    return url


def _parse_file(rest: str) -> _Url | None:
    url = _Url("file", host="")
    if len(rest) >= 2 and rest[0] in "/\\" and rest[1] in "/\\":
        after = rest[2:]
        end = len(after)
        for idx, ch in enumerate(after):
            if ch in "/\\?#":
                end = idx
                break
        buffer = after[:end]
        if len(buffer) == 2 and buffer[0] in _ASCII_ALPHA and buffer[1] in ":|":
            remainder = after  # Windows drive letter quirk: it is part of the path
        else:
            if buffer != "":
                host = _parse_host(buffer, opaque=False)
                if host is None:
                    return None
                url.host = "" if host == "localhost" else host
            remainder = after[end:]
    else:
        remainder = rest
    _parse_path_query_fragment(url, remainder, special=True)
    return url


def _is_single_dot(segment: str) -> bool:
    return segment == "." or segment.lower() == "%2e"


def _is_double_dot(segment: str) -> bool:
    return segment.lower() in ("..", ".%2e", "%2e.", "%2e%2e")


def _parse_path_query_fragment(url: _Url, text: str, *, special: bool) -> None:
    body, query, fragment = _split_query_fragment(text)
    url.fragment = fragment
    if query is not None:
        url.query = _percent_encode(query, _SPECIAL_QUERY_SET if special else _QUERY_SET)
    separators = "/\\" if special else "/"
    path: list[str] = []
    if body and body[0] in separators:
        body = body[1:]
    elif body == "" and not special:
        url.path = path
        return
    # Split into segments; each separator ends a segment.
    segments = re.split("[/\\\\]" if special else "/", body)
    for idx, raw_segment in enumerate(segments):
        last = idx == len(segments) - 1
        segment = _percent_encode(raw_segment, _PATH_SET)
        if _is_double_dot(segment):
            if path:
                path.pop()
            if last:
                path.append("")
        elif _is_single_dot(segment):
            if last:
                path.append("")
        else:
            path.append(segment)
    url.path = path


# --- Host parsing ---------------------------------------------------------------------------


def _parse_host(text: str, *, opaque: bool) -> str | None:
    if text.startswith("["):
        if not text.endswith("]"):
            return None
        address = _parse_ipv6(text[1:-1])
        return None if address is None else f"[{_serialize_ipv6(address)}]"
    if opaque:
        if any(c in _FORBIDDEN_HOST for c in text):
            return None
        return _percent_encode(text, frozenset())
    domain = _percent_decode(text).decode("utf-8", errors="replace")
    ascii_domain = _domain_to_ascii(domain)
    if ascii_domain is None or ascii_domain == "":
        return None
    if any(c in _FORBIDDEN_DOMAIN for c in ascii_domain):
        return None
    if _ends_in_number(ascii_domain):
        address = _parse_ipv4(ascii_domain)
        if address is None:
            return None
        return ".".join(str((address >> shift) & 0xFF) for shift in (24, 16, 8, 0))
    return ascii_domain


def _domain_to_ascii(domain: str) -> str | None:
    """UTS #46 ToASCII as Node's URL parser (ada) applies it: CheckHyphens=false,
    CheckJoiners=true, UseSTD3ASCIIRules=false, Transitional_Processing=false,
    VerifyDnsLength=false. The Bidi rule is NOT enforced, matching Node (e.g. "https://1a.\u05d0/"
    and "https://\u0661.com/" are accepted there even though the URL Standard sets
    CheckBidi=true). ASCII input without "xn--" labels only needs lowercasing."""
    if domain.isascii() and not any(label[:4].lower() == "xn--" for label in domain.split(".")):
        return domain.lower()
    try:
        import idna  # dependency of httpx/anyio; only needed for internationalised hosts
    except ImportError:  # pragma: no cover - environment without idna
        try:
            return domain.encode("idna").decode("ascii").lower()
        except UnicodeError:
            return None
    try:
        mapped = idna.uts46_remap(domain, std3_rules=False, transitional=False)
    except (idna.IDNAError, ValueError):
        return None
    labels = mapped.split(".")
    decoded_labels: list[str] = []
    for label in labels:
        if label.startswith("xn--"):
            try:
                decoded = label[4:].encode("ascii").decode("punycode")
            except (UnicodeError, ValueError):
                return None
            if decoded == "" or decoded.isascii():
                return None
            decoded_labels.append(decoded)
        else:
            decoded_labels.append(label)
    out: list[str] = []
    for original, label in zip(labels, decoded_labels, strict=True):
        if not label.isascii() and not _valid_label(idna, label):
            return None
        if original.startswith("xn--") or label.isascii():
            out.append(original)
        else:
            out.append("xn--" + label.encode("punycode").decode("ascii"))
    return ".".join(out)


def _valid_label(idna_module, label: str) -> bool:  # noqa: ANN001
    if not unicodedata.is_normalized("NFC", label):
        return False
    if unicodedata.category(label[0]).startswith("M"):
        return False
    try:
        # Every code point must be "valid" (or a deviation) under non-transitional UTS #46.
        if idna_module.uts46_remap(label, std3_rules=False, transitional=False) != label:
            return False
        for pos, ch in enumerate(label):
            if ch in "\u200c\u200d" and not idna_module.valid_contextj(label, pos):
                return False
    except (idna_module.IDNAError, ValueError):
        return False
    return True


def _parse_ipv4_number(part: str) -> int | None:
    if part == "":
        return None
    radix = 10
    if len(part) >= 2 and part[:2] in ("0x", "0X"):
        part, radix = part[2:], 16
    elif len(part) >= 2 and part[0] == "0":
        part, radix = part[1:], 8
    if part == "":
        return 0
    allowed = _ASCII_HEX if radix == 16 else (frozenset("01234567") if radix == 8 else _ASCII_DIGITS)
    if any(c not in allowed for c in part):
        return None
    return int(part, radix)


def _ends_in_number(domain: str) -> bool:
    parts = domain.split(".")
    if parts[-1] == "":
        if len(parts) == 1:
            return False
        parts.pop()
    last = parts[-1]
    if last != "" and all(c in _ASCII_DIGITS for c in last):
        return True
    return _parse_ipv4_number(last) is not None


def _parse_ipv4(domain: str) -> int | None:
    parts = domain.split(".")
    if parts[-1] == "" and len(parts) > 1:
        parts.pop()
    if len(parts) > 4:
        return None
    numbers: list[int] = []
    for part in parts:
        n = _parse_ipv4_number(part)
        if n is None:
            return None
        numbers.append(n)
    if any(n > 255 for n in numbers[:-1]):
        return None
    if numbers[-1] >= 256 ** (5 - len(numbers)):
        return None
    ipv4 = numbers[-1]
    for i, n in enumerate(numbers[:-1]):
        ipv4 += n * 256 ** (3 - i)
    return ipv4


def _parse_ipv6(text: str) -> list[int] | None:
    address = [0] * 8
    piece = 0
    compress: int | None = None
    i = 0
    n = len(text)

    def at(k: int) -> str:
        return text[k] if k < n else ""

    if at(i) == ":":
        if at(i + 1) != ":":
            return None
        i += 2
        piece += 1
        compress = piece
    while at(i) != "":
        if piece == 8:
            return None
        if at(i) == ":":
            if compress is not None:
                return None
            i += 1
            piece += 1
            compress = piece
            continue
        value = length = 0
        while length < 4 and at(i) in _ASCII_HEX and at(i) != "":
            value = value * 16 + int(at(i), 16)
            i += 1
            length += 1
        if at(i) == ".":
            if length == 0:
                return None
            i -= length
            if piece > 6:
                return None
            numbers_seen = 0
            while at(i) != "":
                ipv4_piece: int | None = None
                if numbers_seen > 0:
                    if at(i) == "." and numbers_seen < 4:
                        i += 1
                    else:
                        return None
                if at(i) == "" or at(i) not in _ASCII_DIGITS:
                    return None
                while at(i) != "" and at(i) in _ASCII_DIGITS:
                    number = int(at(i))
                    if ipv4_piece is None:
                        ipv4_piece = number
                    elif ipv4_piece == 0:
                        return None
                    else:
                        ipv4_piece = ipv4_piece * 10 + number
                    if ipv4_piece > 255:
                        return None
                    i += 1
                address[piece] = address[piece] * 0x100 + (ipv4_piece or 0)
                numbers_seen += 1
                if numbers_seen in (2, 4):
                    piece += 1
            if numbers_seen != 4:
                return None
            break
        if at(i) == ":":
            i += 1
            if at(i) == "":
                return None
        elif at(i) != "":
            return None
        address[piece] = value
        piece += 1
    if compress is not None:
        swaps = piece - compress
        piece = 7
        while piece != 0 and swaps > 0:
            j = compress + swaps - 1
            address[piece], address[j] = address[j], address[piece]
            piece -= 1
            swaps -= 1
    elif piece != 8:
        return None
    return address


def _serialize_ipv6(address: list[int]) -> str:
    best_start, best_len = -1, 1
    i = 0
    while i < 8:
        if address[i] == 0:
            j = i
            while j < 8 and address[j] == 0:
                j += 1
            if j - i > best_len:
                best_start, best_len = i, j - i
            i = j
        else:
            i += 1
    out = ""
    ignore0 = False
    for idx in range(8):
        if ignore0 and address[idx] == 0:
            continue
        ignore0 = False
        if idx == best_start:
            out += "::" if idx == 0 else ":"
            ignore0 = True
            continue
        out += format(address[idx], "x")
        if idx != 7:
            out += ":"
    return out
