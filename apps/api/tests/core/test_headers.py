"""Security headers with Razorpay Checkout (audits L33 and M22)."""

from __future__ import annotations

from cofoundry_api.core.http import RAZORPAY_CHECKOUT, content_security_policy, security_headers


def directives(csp: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for part in csp.split("; "):
        name, *values = part.split()
        out[name] = values
    return out


def test_payments_csp_allows_everything_razorpay_checkout_loads():
    d = directives(content_security_policy("n0nce", hsts=True, payments=True))
    assert set(d["script-src"]) == {"'self'", "https://checkout.razorpay.com",
                                    "https://api.razorpay.com", "https://cdn.razorpay.com"}
    assert set(d["connect-src"]) == {"'self'", "https://api.razorpay.com",
                                     "https://lumberjack.razorpay.com",
                                     "https://lumberjack-cx.razorpay.com",
                                     "https://lumberjack-metrics.razorpay.com"}
    assert set(d["frame-src"]) == {"https://api.razorpay.com", "https://checkout.razorpay.com"}
    assert "https://cdn.razorpay.com" in d["img-src"]
    assert d["form-action"] == ["'self'", "https://api.razorpay.com"]
    # checkout.js injects a <style> element without a nonce
    assert d["style-src-elem"] == ["'self'", "'unsafe-inline'"]
    assert d["style-src"] == ["'self'", "'nonce-n0nce'"]


def test_payments_never_loosen_scripts_objects_or_framing():
    d = directives(content_security_policy("n0nce", hsts=True, payments=True))
    assert "'unsafe-inline'" not in d["script-src"] and "'unsafe-eval'" not in d["script-src"]
    assert not any("*" in v for v in sum(d.values(), []))
    assert d["object-src"] == ["'none'"] and d["frame-ancestors"] == ["'none'"]
    assert d["default-src"] == ["'self'"]


def test_without_payments_nothing_third_party_and_no_inline_styles():
    csp = content_security_policy("n0nce", hsts=False, payments=False)
    d = directives(csp)
    assert "razorpay" not in csp
    assert "style-src-elem" not in d and "'unsafe-inline'" not in d["style-src"]
    assert d["frame-src"] == ["'none'"] and d["form-action"] == ["'self'"]
    assert "upgrade-insecure-requests" not in d


def test_every_documented_razorpay_host_is_in_the_policy():
    csp = content_security_policy("n", hsts=True, payments=True)
    for hosts in RAZORPAY_CHECKOUT.values():
        for host in hosts:
            assert host in csp


def test_coop_keeps_razorpay_payment_popups_working_only_when_payments_are_on():
    on = dict(security_headers("n", hsts=True, payments=True))
    assert on[b"cross-origin-opener-policy"] == b"same-origin-allow-popups"
    off = dict(security_headers("n", hsts=True, payments=False))
    assert off[b"cross-origin-opener-policy"] == b"same-origin"
    assert on[b"strict-transport-security"].startswith(b"max-age=")


async def test_responses_carry_the_payments_policy(make_app, settings_factory, api_client_factory):
    app, _ = make_app(settings=settings_factory(RAZORPAY_MODE="mock"))
    r = await api_client_factory(app).get("/health")
    assert "https://checkout.razorpay.com" in r.headers["content-security-policy"]
    assert r.headers["cross-origin-opener-policy"] == "same-origin-allow-popups"
    app, _ = make_app(settings=settings_factory(RAZORPAY_MODE="disabled"))
    r = await api_client_factory(app).get("/health")
    assert "razorpay" not in r.headers["content-security-policy"]
    assert r.headers["cross-origin-opener-policy"] == "same-origin"
