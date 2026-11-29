"""Port of apps/server/test/ai/http-json.test.ts (local stub via httpx.MockTransport)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from cofoundry_api.ai import AbortController, ProviderCallError, create_http_json_transport

BASE_URL = "http://127.0.0.1:8123/v1"
seen: list[dict[str, Any]] = []


async def handler(request: httpx.Request) -> httpx.Response:
    body = (await request.aread()).decode()
    seen.append({"url": request.url.raw_path.decode(), "auth": request.headers.get("authorization"), "body": body})
    path = request.url.path
    if path == "/v1/ok":
        return httpx.Response(200, json={"question": "Why?"})
    if path == "/v1/fail":
        return httpx.Response(500, text="internal details")
    if path == "/v1/text":
        return httpx.Response(200, text="not json")
    if path == "/v1/redirect":
        return httpx.Response(302, headers={"location": "http://169.254.169.254/"})
    if path == "/v1/huge":
        return httpx.Response(200, text=json.dumps({"blob": "x" * 5000}))
    if path == "/v1/huge-stream":
        async def chunks():
            for _ in range(10):
                yield b"x" * 500

        return httpx.Response(200, content=chunks())
    if path == "/v1/slow":
        await asyncio.sleep(1)
        return httpx.Response(200, text="{}")
    return httpx.Response(404)


MOCK = httpx.MockTransport(handler)


def transport(max_response_bytes: int | None = None):
    return create_http_json_transport(
        BASE_URL,
        "test-key",
        allow_insecure_http=True,
        max_response_bytes=max_response_bytes,
        transport=MOCK,
    )


async def code_of(coro) -> str:
    try:
        await coro
        return "ok"
    except ProviderCallError as err:
        return err.code
    except Exception as err:  # noqa: BLE001
        return f"other:{err}"


async def test_posts_json_with_a_bearer_key_and_parses_the_response():
    out = await transport().post_json("ok", {"a": 1}, AbortController().signal)
    assert out == {"question": "Why?"}
    last = seen[-1]
    assert last["auth"] == "Bearer test-key"
    assert last["url"] == "/v1/ok"
    assert json.loads(last["body"]) == {"a": 1}


async def test_maps_non_2xx_to_upstream_failed_without_exposing_the_body():
    with pytest.raises(ProviderCallError) as info:
        await transport().post_json("fail", {}, AbortController().signal)
    assert info.value.code == "upstream_failed"
    assert "internal details" not in str(info.value)


async def test_maps_non_json_to_invalid_output():
    assert await code_of(transport().post_json("text", {}, AbortController().signal)) == "invalid_output"


async def test_refuses_to_follow_redirects():
    before = len(seen)
    assert await code_of(transport().post_json("redirect", {})) == "upstream_failed"
    assert len(seen) == before + 1  # the redirect target was never requested


async def test_caps_response_size():
    assert await code_of(transport(1000).post_json("huge", {})) == "invalid_output"
    # Also without a content-length header (streamed body).
    assert await code_of(transport(1000).post_json("huge-stream", {})) == "invalid_output"


async def test_propagates_the_abort_reason_timeout():
    controller = AbortController()
    pending = asyncio.ensure_future(transport().post_json("slow", {}, controller.signal))
    asyncio.get_running_loop().call_later(
        0.05, controller.abort, ProviderCallError("timeout", "timeout")
    )
    assert await code_of(pending) == "timeout"


async def test_plain_abort_is_reported_as_cancelled():
    controller = AbortController()
    pending = asyncio.ensure_future(transport().post_json("slow", {}, controller.signal))
    asyncio.get_running_loop().call_later(0.05, controller.abort)
    assert await code_of(pending) == "cancelled"


async def test_unreachable_service():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    t = create_http_json_transport(
        BASE_URL, allow_insecure_http=True, transport=httpx.MockTransport(refuse)
    )
    with pytest.raises(ProviderCallError, match="unreachable") as info:
        await t.post_json("ok", {})
    assert info.value.code == "upstream_failed"


def test_rejects_plain_http_unless_explicitly_allowed_and_credentials_in_urls():
    with pytest.raises(ValueError, match="https"):
        create_http_json_transport("http://models.example.com")
    with pytest.raises(ValueError):
        create_http_json_transport("https://u:p@models.example.com")


async def test_rejects_path_traversal_or_absolute_endpoint_paths():
    with pytest.raises(ValueError, match="Invalid endpoint"):
        await transport().post_json("../admin", {})
    with pytest.raises(ValueError, match="Invalid endpoint"):
        await transport().post_json("https://evil.example/x", {})
    with pytest.raises(ValueError, match="Invalid endpoint"):
        await transport().post_json("ok\n", {})
