"""Swagger UI at /api/docs renders under a strict CSP (audit M2): no inline script, no unpinned
or integrity-less third-party resource, and the page's CSP allows exactly what it loads."""

from __future__ import annotations

import re

import pytest

from cofoundry_api.core.openapi import SWAGGER_UI_CSS, SWAGGER_UI_JS


def directives(csp: str) -> dict[str, list[str]]:
    return {d.split()[0]: d.split()[1:] for d in csp.split("; ")}


async def test_docs_page_loads_only_same_origin_and_pinned_integrity_checked_assets(client):
    r = await client.http.get("/api/docs")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    html = r.text
    scripts = re.findall(r"<script([^>]*)>(.*?)</script>", html, re.S)
    assert scripts and all(body.strip() == "" for _, body in scripts)  # no inline code
    assert "onload=" not in html and "javascript:" not in html
    urls = re.findall(r'<script[^>]*\ssrc="([^"]+)"', html) + re.findall(
        r'<link[^>]*\shref="([^"]+)"', html)
    third_party = [u for u in urls if not u.startswith("/")]
    assert sorted(third_party) == sorted([SWAGGER_UI_JS[0], SWAGGER_UI_CSS[0]])
    for url, digest in (SWAGGER_UI_JS, SWAGGER_UI_CSS):
        tag = next(t for t in re.findall(r"<(?:script|link)[^>]*>", html) if url in t)
        assert f'integrity="{digest}"' in tag and 'crossorigin="anonymous"' in tag
        assert "@5/" not in url and re.search(r"@\d+\.\d+\.\d+/", url)  # exact version

    d = directives(r.headers["content-security-policy"])
    assert d["default-src"] == ["'none'"]
    assert d["script-src"] == ["'self'", SWAGGER_UI_JS[0]]
    assert d["style-src"] == [SWAGGER_UI_CSS[0]]
    assert d["connect-src"] == ["'self'"] and d["frame-ancestors"] == ["'none'"]
    assert "'unsafe-inline'" not in d["script-src"] and "'unsafe-eval'" not in d["script-src"]


async def test_init_script_is_served_same_origin(client):
    r = await client.http.get("/api/docs/swagger-init.js")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/javascript")
    assert "SwaggerUIBundle" in r.text and "/api/v1/auth/csrf" in r.text
    served = await client.http.get("/api/openapi.json")
    assert served.status_code == 200
    # the served document is the post-processed one (real error envelope, header parameters)
    assert "ErrorEnvelope" in served.json()["components"]["schemas"]
    assert "HTTPValidationError" not in served.text


async def test_docs_are_not_served_when_disabled(make_app, settings_factory, api_client_factory):
    app, _ = make_app(settings=settings_factory(API_DOCS="false"))
    client = api_client_factory(app)
    for path in ("/api/docs", "/api/docs/swagger-init.js", "/api/openapi.json"):
        r = await client.http.get(path)
        assert r.status_code == 404, path


_INTERCEPTOR_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(process.argv[2], "utf8");
let options = null;
const fetched = [];
const sandbox = {
  URL,
  document: { getElementById: () => ({ getAttribute: () => "/api/openapi.json" }) },
  fetch: (url) => {
    fetched.push(url);
    return Promise.resolve({ json: () => Promise.resolve({ data: { csrfToken: "fresh-token" } }) });
  },
};
sandbox.window = {
  location: { href: "http://localhost:4000/api/docs", origin: "http://localhost:4000" },
  SwaggerUIBundle: Object.assign((o) => { options = o; return {}; }, { presets: { apis: {} } }),
};
vm.runInNewContext(src, sandbox);
(async () => {
  const run = (req) => Promise.resolve(options.requestInterceptor(req));
  const typed = await run({ method: "POST", url: "http://localhost:4000/api/v1/briefs",
                            headers: { "X-CSRF-Token": "anything" } });
  const relative = await run({ method: "delete", url: "/api/v1/briefs/1", headers: {} });
  const read = await run({ method: "GET", url: "/api/v1/me", headers: {} });
  const foreign = await run({ method: "POST", url: "https://evil.example/x",
                              headers: { "X-CSRF-Token": "typed" } });
  console.log(JSON.stringify({ typed: typed.headers, relative: relative.headers,
                               read: read.headers, foreign: foreign.headers, fetched }));
})();
"""


async def test_try_it_out_overwrites_a_typed_csrf_placeholder(client, tmp_path):
    """X-CSRF-Token is a REQUIRED documented header, so Swagger UI makes the user type something;
    the interceptor must replace that placeholder with the session's real token (before the fix it
    kept any typed value and every documented mutation answered 403 CSRF_INVALID)."""
    import asyncio
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    r = await client.http.get("/api/docs/swagger-init.js")
    script = tmp_path / "swagger-init.js"
    script.write_text(r.text, encoding="utf-8")
    harness = tmp_path / "harness.js"
    harness.write_text(_INTERCEPTOR_HARNESS, encoding="utf-8")
    run = await asyncio.to_thread(subprocess.run, [node, str(harness), str(script)],
                                  capture_output=True, text=True, timeout=60, check=True)
    out = json.loads(run.stdout)
    assert out["typed"]["X-CSRF-Token"] == "fresh-token"
    assert out["relative"]["X-CSRF-Token"] == "fresh-token"
    assert "X-CSRF-Token" not in out["read"]  # reads need no token
    # a token is never fetched for (or sent to) another origin
    assert out["foreign"]["X-CSRF-Token"] == "typed"
    assert out["fetched"] == ["/api/v1/auth/csrf", "/api/v1/auth/csrf"]
