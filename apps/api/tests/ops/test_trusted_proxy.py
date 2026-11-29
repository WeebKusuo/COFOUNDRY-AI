"""X-Forwarded-For counts only from a trusted reverse proxy (security review S9).

With ``TRUST_PROXY_HOPS=1`` the API used to believe the header from ANY connected peer, so a
client that reached the listener directly sent a fresh ``X-Forwarded-For`` with every request
and got a new budget from every per-IP limiter (sign-in, sign-up, email, CSRF bootstrap).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request

from cofoundry_api.config import parse_networks
from cofoundry_api.core.deps import client_ip_of
from cofoundry_api.main import TrustedProxyHeaders

ip_router = APIRouter()


@ip_router.get("/__test/client-ip")
async def seen_client_ip(request: Request):
    return {"data": {"ip": client_ip_of(request)}}


async def _seen_ip(make_app, api_client_factory, create_user, settings, peer: str) -> list[str]:
    app, c = make_app(settings, overrides={"extra_routers": [ip_router]})
    email = f"proxy-{uuid.uuid4().hex[:8]}@example.test"
    await create_user(email, ["founder"], container_override=c)
    client = api_client_factory(app, ip=peer)
    assert (await client.login(email)).status_code == 200
    seen = []
    for forged in ("198.51.100.1", "198.51.100.2"):
        r = await client.get("/__test/client-ip", headers={"X-Forwarded-For": forged})
        assert r.status_code == 200, r.text
        seen.append(r.json()["data"]["ip"])
    return seen


async def test_a_direct_client_cannot_choose_its_rate_limit_address(
        make_app, api_client_factory, create_user, settings_factory):
    settings = settings_factory(TRUST_PROXY_HOPS="1")
    # Not a proxy: keyed on its own address whatever it writes.
    assert await _seen_ip(make_app, api_client_factory, create_user, settings,
                          "203.0.113.7") == ["203.0.113.7", "203.0.113.7"]
    # The local reverse proxy (default trust: loopback): the address it appended counts.
    assert await _seen_ip(make_app, api_client_factory, create_user, settings,
                          "127.0.0.1") == ["198.51.100.1", "198.51.100.2"]


async def test_trusted_proxy_cidrs_name_the_proxies(make_app, api_client_factory, create_user,
                                                    settings_factory):
    settings = settings_factory(TRUST_PROXY_HOPS="1", TRUSTED_PROXY_CIDRS="172.18.0.0/16")
    assert await _seen_ip(make_app, api_client_factory, create_user, settings,
                          "172.18.0.5") == ["198.51.100.1", "198.51.100.2"]
    assert await _seen_ip(make_app, api_client_factory, create_user, settings,
                          "127.0.0.1") == ["127.0.0.1", "127.0.0.1"]


async def test_the_filter_strips_every_forwarded_for_line_from_untrusted_peers():
    seen: list[list[tuple[bytes, bytes]]] = []

    async def app(scope, receive, send):
        seen.append(scope["headers"])

    nets = parse_networks("127.0.0.0/8,::1")
    assert nets is not None
    guard = TrustedProxyHeaders(app, nets)
    headers = [(b"x-forwarded-for", b"198.51.100.1"), (b"X-Forwarded-For", b"198.51.100.2"),
               (b"accept", b"*/*")]
    for peer, kept in ((("203.0.113.7", 1), False), (("::ffff:127.0.0.1", 1), True),
                       (("::1", 1), True), (None, False), (("unknown", 0), False)):
        await guard({"type": "http", "client": peer, "headers": headers}, None, None)
        assert seen[-1] == (headers if kept else [(b"accept", b"*/*")]), peer
