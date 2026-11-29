"""Same-origin SPA hosting (ports apps/server/test/static-web.test.ts; audits L2, L51)."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

import httpx
import pytest_asyncio

from tests.core.logcapture import capture_logs


def build_dist() -> Path:
    dist = Path(tempfile.mkdtemp(prefix="cofoundry-web-"))
    (dist / "assets").mkdir()
    (dist / "index.html").write_text(
        "<!doctype html><html><head><title>CoFoundry AI</title></head><body></body></html>")
    (dist / "assets" / "app-abc123.js").write_text("console.log(1)")
    (dist / "assets" / "app-abc123.js.map").write_text('{"sourcesContent":["secret source"]}')
    (dist / "robots.txt").write_text("User-agent: *")
    (dist / "stray.js.map").write_text('{"sourcesContent":["also secret"]}')
    return dist


@pytest_asyncio.fixture(loop_scope="session")
async def web(make_app, settings_factory):
    app, _ = make_app(settings=settings_factory(SERVE_WEB="true", WEB_DIST_DIR=str(build_dist())))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://testserver") as http:
        yield http


async def test_serves_index_html_at_root_without_caching(web):
    r = await web.get("/", headers={"Accept": "text/html"})
    assert r.status_code == 200 and "CoFoundry AI" in r.text
    assert r.headers["cache-control"] == "no-cache"


async def test_injects_a_per_response_csp_nonce_matching_the_style_src_header(web):
    a = await web.get("/", headers={"Accept": "text/html"})
    b = await web.get("/", headers={"Accept": "text/html"})
    nonce = re.search(r'<meta name="csp-nonce" nonce="([^"]+)"', a.text).group(1)
    assert f"'nonce-{nonce}'" in a.headers["content-security-policy"]
    assert nonce not in b.text


async def test_falls_back_to_index_html_for_client_routes(web):
    r = await web.get("/founder/briefs", headers={"Accept": "text/html"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")


async def test_caches_hashed_assets_immutably(web):
    r = await web.get("/assets/app-abc123.js")
    assert r.status_code == 200 and "immutable" in r.headers["cache-control"]


async def test_returns_a_plain_404_for_a_missing_asset(web):
    r = await web.get("/assets/missing.js")
    assert r.status_code == 404 and "text/html" not in r.headers["content-type"]


async def test_never_serves_source_maps(web):
    """L51: hidden source maps (the full original TS/TSX) were downloadable from production."""
    for path in ("/assets/app-abc123.js.map", "/stray.js.map", "/assets/APP-ABC123.JS.MAP"):
        r = await web.get(path, headers={"Accept": "*/*"})
        assert r.status_code == 404, path
        assert "secret" not in r.text
    assert (await web.get("/robots.txt")).status_code == 200  # other root files still served


async def test_never_applies_the_spa_fallback_to_api(web):
    r = await web.get("/api/v2/unknown", headers={"Accept": "text/html"})
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")
    assert r.json()["error"]["code"] == "NOT_FOUND"
    v1 = await web.get("/api/v1/unknown", headers={"Accept": "text/html"})
    assert v1.headers["content-type"].startswith("application/json")


async def test_missing_build_outside_production_only_warns(make_app, settings_factory):
    """Production refuses to start without the build (test_config); development keeps the API."""
    empty = tempfile.mkdtemp(prefix="cofoundry-empty-web-")
    with capture_logs("cofoundry.app") as logs:
        app, _ = make_app(settings=settings_factory(SERVE_WEB="true", WEB_DIST_DIR=empty))
    assert any(r["msg"] == "web build not found; SPA is not served" for r in logs.records)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://testserver") as http:
        assert (await http.get("/api/v1/health")).status_code == 200
        assert (await http.get("/", headers={"Accept": "text/html"})).status_code == 404
