"""Minimal JSON-over-HTTP transport for model services (port of ai/transport/http-json.ts).

Endpoints come ONLY from server configuration — never from user input (Section 23: the backend
does not fetch user-supplied URLs). Redirects are refused, responses are size-capped, and the
API key is sent as a bearer token from the backend only.

HTTP goes through ``httpx.AsyncClient``; tests inject ``transport=httpx.MockTransport(...)``.
A new client is opened per request (no connection pool shared across event loops).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import SplitResult, urlsplit

import httpx

from ...core.logs import outbound_headers
from .._js import js_parse, js_stringify, js_trim
from ..abort import AbortSignal, race
from ..errors import ProviderCallError

__all__ = [
    "HttpJsonTransport",
    "create_http_json_transport",
    "read_capped",
    "read_capped_bytes",
    "ParsedUrl",
    "parse_url",
    "http_client",
    "is_redirect",
    "ResponseTooLarge",
]

_PATH = re.compile(r"[a-z0-9][a-z0-9/_-]*", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedUrl:
    """The parts of a WHATWG ``URL`` the adapters use."""

    protocol: str  # "https:"
    hostname: str  # lower-case; IPv6 in brackets like WHATWG ("[::1]")
    origin: str  # "https://host:port"
    pathname: str  # always starts with "/"
    username: str
    password: str


def parse_url(value: str) -> ParsedUrl:
    """``new URL(value)`` for absolute http(s)-like URLs; raises ``ValueError('Invalid URL')``."""
    try:
        parts: SplitResult = urlsplit(js_trim(value))
        hostname = parts.hostname or ""
        port = parts.port
    except ValueError as exc:
        raise ValueError("Invalid URL") from exc
    if not parts.scheme or not hostname or any(c in value for c in ("\n", "\r", "\t", " ")):
        raise ValueError("Invalid URL")
    scheme = parts.scheme.lower()
    host = f"[{hostname}]" if ":" in hostname else hostname
    default = {"http": 80, "https": 443}.get(scheme)
    origin = f"{scheme}://{host}" + (f":{port}" if port is not None and port != default else "")
    return ParsedUrl(
        protocol=f"{scheme}:",
        hostname=host,
        origin=origin,
        pathname=parts.path or "/",
        username=parts.username or "",
        password=parts.password or "",
    )


def http_client(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    """A client that never follows redirects and has no own timeout (signals bound calls)."""
    return httpx.AsyncClient(transport=transport, follow_redirects=False, timeout=None)


def is_redirect(status: int) -> bool:
    # fetch(..., {redirect: 'error'}) rejects on any redirect response.
    return 300 <= status < 400 and status != 304


class ResponseTooLarge(ProviderCallError):
    def __init__(self) -> None:
        super().__init__("invalid_output", "Model service response is too large.")


def _declared_length(response: httpx.Response) -> float:
    raw = response.headers.get("content-length")
    if raw is None:
        return 0
    try:
        n = float(js_trim(raw)) if js_trim(raw) else 0.0
    except ValueError:
        return math.nan
    return n


async def read_capped_bytes(response: httpx.Response, max_bytes: int) -> bytes:
    """Reads a (streamed) response body as bytes, refusing anything larger than max_bytes."""
    declared = _declared_length(response)
    if declared > max_bytes:
        raise ResponseTooLarge()
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise ResponseTooLarge()
        chunks.append(chunk)
    return b"".join(chunks)


async def read_capped(response: httpx.Response, max_bytes: int) -> str:
    return (await read_capped_bytes(response, max_bytes)).decode("utf-8", "replace")


class _Unreachable(Exception):
    pass


class HttpJsonTransport:
    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        *,
        allow_insecure_http: bool = False,
        max_response_bytes: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        base = parse_url(base_url)
        if base.protocol != "https:" and not (allow_insecure_http and base.protocol == "http:"):
            raise ValueError("Model service base URL must use https.")
        if base.username or base.password:
            raise ValueError("Put credentials in apiKey, not the URL.")
        self._base = base
        self._api_key = api_key
        self._max_bytes = max_response_bytes or 1_048_576
        self._transport = transport
        self._base_path = base.pathname if base.pathname.endswith("/") else f"{base.pathname}/"

    async def post_json(self, path: str, body: Any, signal: AbortSignal | None = None) -> Any:
        if not _PATH.fullmatch(path):
            raise ValueError("Invalid endpoint path.")
        url = self._base.origin + self._base_path + path
        # X-Request-Id: correlates the model service's logs with the API request (if any).
        headers = {"content-type": "application/json", "accept": "application/json",
                   **outbound_headers()}
        if self._api_key:
            headers["authorization"] = f"Bearer {self._api_key}"
        content = js_stringify(body).encode("utf-8")

        async def do() -> str:
            try:
                async with http_client(self._transport) as client:
                    async with client.stream("POST", url, headers=headers, content=content) as res:
                        if is_redirect(res.status_code):
                            raise _Unreachable()
                        if not 200 <= res.status_code < 300:
                            raise ProviderCallError(
                                "upstream_failed", f"Model service returned {res.status_code}."
                            )
                        return await read_capped(res, self._max_bytes)
            except (httpx.HTTPError, OSError) as exc:
                raise _Unreachable() from exc

        try:
            text = await race(do(), signal)
        except _Unreachable:
            raise ProviderCallError("upstream_failed", "Model service unreachable.") from None
        except ProviderCallError:
            raise
        except Exception:
            if signal is not None and signal.aborted:
                raise ProviderCallError("cancelled", "Request cancelled.") from None
            raise
        try:
            return js_parse(text)
        except ValueError:
            raise ProviderCallError(
                "invalid_output", "Model service returned non-JSON output."
            ) from None


def create_http_json_transport(
    base_url: str,
    api_key: str | None = None,
    *,
    allow_insecure_http: bool = False,
    max_response_bytes: int | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> HttpJsonTransport:
    return HttpJsonTransport(
        base_url,
        api_key,
        allow_insecure_http=allow_insecure_http,
        max_response_bytes=max_response_bytes,
        transport=transport,
    )
