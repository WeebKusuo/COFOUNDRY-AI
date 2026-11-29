"""Environment configuration (ports apps/server/test/config.test.ts; audits L2, L3, L50, L68).

Every production refusal in ``load_settings`` has a case here, so a refactor cannot silently
start allowing mock payments, plaintext SMTP or shared demo identities in production.
"""

from __future__ import annotations

import base64
import inspect
import json
import tempfile
from pathlib import Path

import pytest

import cofoundry_api.main as main_module
from cofoundry_api.config import (
    API_ROOT,
    ConfigError,
    RawSettings,
    describe_settings,
    load_settings,
    parse_origin,
)

KEY = base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")
OLD_KEY = base64.urlsafe_b64encode(b"o" * 32).decode().rstrip("=")

BASE = {
    "NODE_ENV": "development",
    "APP_ORIGIN": "http://localhost:5173",
    "MONGODB_URI": "mongodb://127.0.0.1:27017/cofoundry?replicaSet=rs0",
}


def _dist() -> str:
    d = Path(tempfile.mkdtemp(prefix="cofoundry-dist-"))
    (d / "index.html").write_text("<!doctype html><html><head></head><body></body></html>")
    return str(d)


def production(**overrides: str) -> dict[str, str]:
    env = {
        "NODE_ENV": "production",
        "APP_ORIGIN": "https://cofoundry.example.com",
        "MONGODB_URI": "mongodb+srv://user:secret@cluster.example.net/cofoundry",
        "LLM_PROVIDER": "disabled",
        "RESUME_STORAGE_DIR": tempfile.mkdtemp(prefix="cofoundry-resumes-"),
        "WEB_DIST_DIR": _dist(),
        "TRUST_PROXY_HOPS": "1",
        "DEMO_MODE": "false",
        "EMAIL_PROVIDER": "smtp",
        "SMTP_HOST": "smtp.example.com",
        "SMTP_PASSWORD": "smtp-password-very-secret",
        "DATA_ENCRYPTION_KEY": KEY,
        "RAZORPAY_MODE": "live",
        "RAZORPAY_KEY_ID": "rzp_live_AbCdEf123456",
        "RAZORPAY_KEY_SECRET": "live-key-secret-0123456789",
        "RAZORPAY_WEBHOOK_SECRET": "webhook-secret-0123456789-abcdefghijkl",
    }
    env.update(overrides)
    return {k: v for k, v in env.items() if v is not None}


def problems_of(env: dict[str, str]) -> list[str]:
    try:
        load_settings(env)
    except ConfigError as err:
        return err.problems
    return []


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch):
    """pydantic-settings also reads os.environ: keep the developer's shell out of these tests."""
    for name in RawSettings.model_fields:
        monkeypatch.delenv(name, raising=False)


# ---------------------------------------------------------------- ported cases
def test_applies_contract_defaults_in_development():
    s = load_settings(BASE)
    assert s.port == 5000 and s.internal_port == 5001
    assert s.session_ttl_seconds == 28_800
    assert (s.llm.provider, s.llm.interviewer_model, s.llm.evaluator_model, s.llm.api_key,
            s.llm.base_url, s.llm.timeout_ms, s.llm.max_attempts) == (
        "disabled", None, None, None, None, 20_000, 3)
    assert s.speech.provider == "disabled"
    assert s.code_execution.provider == "disabled" and s.code_execution.judge0_url is None
    assert s.demo_mode is True and s.serve_web is False
    assert s.host == "127.0.0.1" and s.api_docs is True and s.trust_proxy_hops == 0
    assert s.mfa_required_for_privileged is False


def test_accepts_a_valid_production_configuration_and_serves_the_spa():
    s = load_settings(production())
    assert s.is_production and s.serve_web
    assert s.app_origin == "https://cofoundry.example.com"
    assert s.host == "127.0.0.1" and s.api_docs is False and s.mfa_required_for_privileged
    assert s.log_format == "json" and s.payments.mode == "live"
    assert s.warnings == []


def test_fails_when_required_values_are_missing():
    text = "\n".join(problems_of({"NODE_ENV": "production"}))
    assert "APP_ORIGIN" in text and "MONGODB_URI" in text


def test_requires_a_private_resume_directory_in_production_outside_the_web_build():
    assert ("RESUME_STORAGE_DIR is required in production (a private, persistent directory)"
            in problems_of(production(RESUME_STORAGE_DIR=None)))
    dist = _dist()
    assert "RESUME_STORAGE_DIR must be outside the served web directory" in problems_of(
        production(WEB_DIST_DIR=dist, RESUME_STORAGE_DIR=str(Path(dist) / "files")))


def test_defaults_the_resume_directory_outside_the_web_build_in_development():
    assert load_settings(BASE).resume_storage_dir == API_ROOT / "var" / "resumes"


def test_refuses_a_non_https_origin_in_production():
    assert "APP_ORIGIN must use https in production" in problems_of(
        production(APP_ORIGIN="http://cofoundry.example.com"))


def test_allows_http_only_on_localhost_outside_production():
    assert "APP_ORIGIN may use http only on localhost" in problems_of(
        {**BASE, "APP_ORIGIN": "http://192.168.1.4:5173"})


def test_requires_a_bare_origin():
    assert "bare origin" in problems_of({**BASE, "APP_ORIGIN": "http://localhost:5173/app"})[0]


def test_real_llm_provider_needs_both_models_and_a_key():
    assert problems_of({**BASE, "LLM_PROVIDER": "groq"}) == [
        "LLM_INTERVIEWER_MODEL is required when LLM_PROVIDER is a real provider",
        "LLM_EVALUATOR_MODEL is required when LLM_PROVIDER is a real provider",
        "LLM_API_KEY is required when LLM_PROVIDER is a real provider",
    ]
    ok = load_settings({**BASE, "LLM_PROVIDER": "groq", "LLM_INTERVIEWER_MODEL": "llama-3.3",
                        "LLM_EVALUATOR_MODEL": "gpt-oss-120b", "LLM_API_KEY": "gsk_x"})
    assert (ok.llm.interviewer_model, ok.llm.evaluator_model) == ("llama-3.3", "gpt-oss-120b")
    legacy = load_settings({**BASE, "LLM_PROVIDER": "groq", "LLM_MODEL": "m1",
                            "LLM_EVALUATOR_MODEL": "m2", "LLM_API_KEY": "k"})
    assert legacy.llm.interviewer_model == "m1"


def test_validates_speech_and_code_execution_settings():
    assert problems_of({**BASE, "SPEECH_PROVIDER": "http"}) == [
        "SPEECH_SERVICE_URL is required when SPEECH_PROVIDER=http",
        "SPEECH_SERVICE_TOKEN (at least 32 characters) is required when SPEECH_PROVIDER=http",
    ]
    assert problems_of({**BASE, "CODE_EXECUTION_PROVIDER": "judge0"}) == [
        "JUDGE0_URL is required when CODE_EXECUTION_PROVIDER=judge0"]
    assert "JUDGE0_URL must be an http(s) URL" in problems_of(
        {**BASE, "JUDGE0_URL": "http://10.0.0.8:2358"})[0]
    assert "without credentials" in problems_of(
        {**BASE, "SPEECH_SERVICE_URL": "https://u:p@speech.example"})[0]
    assert problems_of(production(SPEECH_PROVIDER="mock", CODE_EXECUTION_PROVIDER="mock")) == [
        'SPEECH_PROVIDER "mock" is not allowed in production',
        'CODE_EXECUTION_PROVIDER "mock" is not allowed in production',
    ]
    s = load_settings({**BASE, "SPEECH_PROVIDER": "http", "SPEECH_SERVICE_URL": "http://127.0.0.1:8765",
                       "SPEECH_SERVICE_TOKEN": "x" * 32, "CODE_EXECUTION_PROVIDER": "judge0",
                       "JUDGE0_URL": "https://judge0.internal.example"})
    assert s.speech.provider == "http" and s.speech.url == "http://127.0.0.1:8765"
    assert s.code_execution.language_ids == {"javascript": 63, "python": 71}


def test_refuses_mock_providers_in_production():
    assert 'LLM_PROVIDER "mock" is not allowed in production' in problems_of(
        production(LLM_PROVIDER="mock", LLM_MODEL="m", LLM_API_KEY="k"))


def test_caps_the_session_lifetime_at_8_hours():
    assert "28800" in ",".join(problems_of({**BASE, "SESSION_TTL_SECONDS": "86400"}))


def test_parses_booleans_strictly():
    assert load_settings({**BASE, "DEMO_MODE": "false"}).demo_mode is False
    assert problems_of({**BASE, "DEMO_MODE": "maybe"})


def test_never_includes_secrets_in_the_startup_summary():
    s = load_settings(production(
        LLM_PROVIDER="groq", LLM_INTERVIEWER_MODEL="model-x", LLM_EVALUATOR_MODEL="model-y",
        LLM_API_KEY="sk-super-secret", SPEECH_PROVIDER="http",
        SPEECH_SERVICE_URL="https://speech.internal.example",
        SPEECH_SERVICE_TOKEN="speech-token-".ljust(40, "z"), CODE_EXECUTION_PROVIDER="judge0",
        JUDGE0_URL="https://judge0.internal.example", JUDGE0_AUTH_TOKEN="judge-secret-token",
        SENTRY_DSN="https://public@o1.ingest.sentry.io/1"))
    summary = json.dumps(describe_settings(s))
    for secret in ("sk-super-secret", "speech-token", "judge-secret-token", "secret@",
                   "live-key-secret", "webhook-secret", "smtp-password", KEY, "public@o1"):
        assert secret not in summary, secret


def test_parse_origin_normalises_and_rejects_non_origins():
    assert parse_origin("https://a.example.com/") == "https://a.example.com"
    assert parse_origin("https://a.example.com:443") == "https://a.example.com"
    for bad in ("https://a.example.com/x", "https://a.example.com?x=1", "https://u:p@a.example.com",
                "ftp://a.example.com", "https://a.example.com#f"):
        assert parse_origin(bad) is None, bad


# ---------------------------------------------------------------- production refusals
def test_production_needs_a_trusted_proxy_hop():
    problems = problems_of(production(TRUST_PROXY_HOPS="0"))
    assert any(p.startswith("TRUST_PROXY_HOPS must be at least 1 in production") for p in problems)
    assert not problems_of(production(TRUST_PROXY_HOPS="0", ALLOW_UNPROXIED_PRODUCTION="true"))
    assert problems_of({**BASE, "TRUST_PROXY_HOPS": "6"})  # 0..5


def test_production_refuses_demo_mode_unless_explicitly_allowed():
    assert any(p.startswith("DEMO_MODE=true is refused in production")
               for p in problems_of(production(DEMO_MODE="true")))
    assert any(p.startswith("DEMO_MODE=true is refused in production")
               for p in problems_of(production(DEMO_MODE=None)))  # the default is true
    assert load_settings(production(DEMO_MODE="true", ALLOW_DEMO_MODE_IN_PRODUCTION="true")).demo_mode


def test_production_refuses_turning_off_privileged_mfa():
    assert any(p.startswith("MFA_REQUIRED_FOR_PRIVILEGED=false is refused in production")
               for p in problems_of(production(MFA_REQUIRED_FOR_PRIVILEGED="false")))
    assert not problems_of(production(MFA_REQUIRED_FOR_PRIVILEGED="true"))
    assert not problems_of(production())  # unset means required in production
    assert not problems_of({**BASE, "MFA_REQUIRED_FOR_PRIVILEGED": "false"})  # development may


def test_production_email_must_be_smtp_even_with_sign_up_closed():
    """L68: an invite-only deployment still sends password resets and security notices."""
    for signup in ("true", "false"):
        assert "EMAIL_PROVIDER must be smtp in production" in problems_of(
            production(EMAIL_PROVIDER="console", SIGNUP_ENABLED=signup))
    assert 'EMAIL_PROVIDER "memory" is not allowed in production' in problems_of(
        production(EMAIL_PROVIDER="memory"))
    assert "SMTP_HOST is required when EMAIL_PROVIDER=smtp" in problems_of(
        production(SMTP_HOST=None))


def test_production_smtp_must_use_tls():
    assert ("SMTP must use TLS in production (SMTP_STARTTLS=true or SMTP_SSL=true)"
            in problems_of(production(SMTP_STARTTLS="false")))
    implicit = load_settings(production(SMTP_STARTTLS="false", SMTP_SSL="true", SMTP_PORT="465"))
    assert implicit.email.smtp_ssl and not implicit.email.smtp_starttls
    assert "Set either SMTP_SSL (implicit TLS) or SMTP_STARTTLS, not both" in problems_of(
        production(SMTP_SSL="true"))  # STARTTLS defaults to true
    # development may use a local plaintext relay
    assert not problems_of({**BASE, "EMAIL_PROVIDER": "smtp", "SMTP_HOST": "localhost",
                            "SMTP_STARTTLS": "false"})


def test_production_payment_modes():
    assert 'RAZORPAY_MODE "mock" is not allowed in production' in problems_of(
        production(RAZORPAY_MODE="mock"))
    assert any(p.startswith("RAZORPAY_MODE=disabled in production")
               for p in problems_of(production(RAZORPAY_MODE="disabled")))
    assert not problems_of(production(RAZORPAY_MODE="disabled",
                                      ALLOW_PAYMENTS_DISABLED_IN_PRODUCTION="true"))
    test_keys = {"RAZORPAY_MODE": "test", "RAZORPAY_KEY_ID": "rzp_test_AbCdEf123456"}
    assert any(p.startswith("RAZORPAY_MODE=test in production would credit real Berry")
               for p in problems_of(production(**test_keys)))
    assert not problems_of(production(**test_keys, ALLOW_RAZORPAY_TEST_IN_PRODUCTION="true"))


def test_razorpay_keys_are_required_prefixed_and_not_placeholders():
    problems = problems_of(production(RAZORPAY_KEY_ID=None, RAZORPAY_KEY_SECRET=None,
                                      RAZORPAY_WEBHOOK_SECRET=None))
    for name in ("RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET"):
        assert f"{name} is required when RAZORPAY_MODE=live" in problems
    assert "RAZORPAY_KEY_ID must start with rzp_live_ in live mode" in problems_of(
        production(RAZORPAY_KEY_ID="rzp_test_AbCdEf123456"))
    assert "RAZORPAY_KEY_ID must start with rzp_test_ in test mode" in problems_of(
        {**BASE, "RAZORPAY_MODE": "test", "RAZORPAY_KEY_ID": "rzp_live_x",
         "RAZORPAY_KEY_SECRET": "s" * 20, "RAZORPAY_WEBHOOK_SECRET": "w" * 20})
    assert "RAZORPAY_KEY_SECRET looks like a placeholder (expected 16+ characters)" in problems_of(
        production(RAZORPAY_KEY_SECRET="changeme"))
    assert "RAZORPAY_WEBHOOK_SECRET must be at least 16 random characters" in problems_of(
        production(RAZORPAY_WEBHOOK_SECRET="short"))
    assert "RAZORPAY_BASE_URL must be an https URL" in problems_of(
        production(RAZORPAY_BASE_URL="http://api.razorpay.com"))


def test_production_refuses_template_and_weak_razorpay_secrets():
    # Audit L46: the exact .env.example values used to start a live deployment, and refund,
    # payment-failure and payout webhooks are trusted on their signature alone.
    from dotenv import dotenv_values

    from cofoundry_api.config import REPO_ROOT

    template = dotenv_values(REPO_ROOT / ".env.example")
    problems = problems_of(production(RAZORPAY_KEY_SECRET=template["RAZORPAY_KEY_SECRET"],
                                      RAZORPAY_WEBHOOK_SECRET=template["RAZORPAY_WEBHOOK_SECRET"]))
    assert any(p.startswith("RAZORPAY_KEY_SECRET looks like a placeholder") for p in problems)
    assert any(p.startswith("RAZORPAY_WEBHOOK_SECRET must be at least 32 random characters")
               for p in problems)
    for weak in ("CHANGE_ME-0123456789abcdefghijklmnop", "<webhook secret>-0123456789abcdefgh",
                 "w" * 40, "webhook-secret-0123456789"):  # templates, no variety, < 32
        assert any(p.startswith("RAZORPAY_WEBHOOK_SECRET must be at least 32") for p in
                   problems_of(production(RAZORPAY_WEBHOOK_SECRET=weak))), weak
    assert any(p.startswith("RAZORPAY_KEY_SECRET looks like a placeholder")
               for p in problems_of(production(RAZORPAY_KEY_SECRET="your-key-secret-0123456789")))
    # Real values pass: a Razorpay-generated 24-character key secret, a 32+ random secret.
    assert not problems_of(production(RAZORPAY_KEY_SECRET="Ab3dEf6hIj9kLm2nOp5qRs8t",
                                      RAZORPAY_WEBHOOK_SECRET="Zq8-xW2_vT5rS9pN3mK7jH1gF4dB6cA0"))
    # Outside production the development template keeps working (mock mode, test keys).
    dev = {**BASE, "RAZORPAY_MODE": "test", "RAZORPAY_KEY_ID": "rzp_test_x",
           "RAZORPAY_KEY_SECRET": "local-mock-secret-change-me",
           "RAZORPAY_WEBHOOK_SECRET": "local-mock-webhook-secret"}
    assert not problems_of(dev)


def test_withdrawals_need_payments_and_a_razorpayx_source_account():
    assert "BERRY_WITHDRAWALS_ENABLED=true needs payments (RAZORPAY_MODE test/live)" in problems_of(
        {**BASE, "BERRY_WITHDRAWALS_ENABLED": "true"})
    assert ("BERRY_WITHDRAWALS_ENABLED=true needs RAZORPAYX_ACCOUNT_NUMBER (payout source)"
            in problems_of(production(BERRY_WITHDRAWALS_ENABLED="true")))
    s = load_settings(production(BERRY_WITHDRAWALS_ENABLED="true",
                                 RAZORPAYX_ACCOUNT_NUMBER="7878780080316316"))
    assert s.payments.withdrawals_enabled and s.payments.payout_account_number
    assert "BERRY_TOPUP_MIN cannot exceed BERRY_TOPUP_MAX" in problems_of(
        {**BASE, "BERRY_TOPUP_MIN": "500", "BERRY_TOPUP_MAX": "100"})


def test_production_refuses_to_serve_a_missing_spa_build():
    """L68: before, production started without the build and every page answered Not found."""
    empty = tempfile.mkdtemp(prefix="cofoundry-empty-dist-")
    problems = problems_of(production(WEB_DIST_DIR=empty))
    assert any(p.startswith("SERVE_WEB is on but the SPA build is missing") for p in problems)
    assert not problems_of(production(WEB_DIST_DIR=empty, SERVE_WEB="false"))
    # development only warns (main._mount_web) and keeps serving the API
    assert load_settings({**BASE, "SERVE_WEB": "true", "WEB_DIST_DIR": empty}).serve_web


def test_data_encryption_keys():
    assert "DATA_ENCRYPTION_KEY is required in production (32 bytes, base64url)" in problems_of(
        production(DATA_ENCRYPTION_KEY=None))
    short = base64.urlsafe_b64encode(b"k" * 16).decode()
    assert "DATA_ENCRYPTION_KEY must be 32 random bytes encoded as base64url" in problems_of(
        production(DATA_ENCRYPTION_KEY=short))
    dev = load_settings(BASE)
    assert any("insecure development key" in w for w in dev.warnings)
    s = load_settings(production(DATA_ENCRYPTION_KEYS_PREVIOUS=f" {OLD_KEY} ,"))
    assert s.data_encryption_key == b"k" * 32
    assert s.data_encryption_keys_previous == (b"o" * 32,)
    assert "DATA_ENCRYPTION_KEYS_PREVIOUS entry 2 must be 32 bytes, base64url" in problems_of(
        production(DATA_ENCRYPTION_KEYS_PREVIOUS=f"{OLD_KEY},{short}"))


def test_mfa_failure_thresholds():
    s = load_settings(BASE)
    assert (s.mfa_failure_alert_threshold, s.mfa_failure_lock_threshold) == (10, 50)
    assert "MFA_FAILURE_ALERT_THRESHOLD must be lower than MFA_FAILURE_LOCK_THRESHOLD" in problems_of(
        {**BASE, "MFA_FAILURE_ALERT_THRESHOLD": "50", "MFA_FAILURE_LOCK_THRESHOLD": "50"})
    assert problems_of({**BASE, "MFA_FAILURE_ALERT_THRESHOLD": "2"})  # at least 3
    assert problems_of({**BASE, "MFA_FAILURE_LOCK_THRESHOLD": "4"})  # at least 5
    s = load_settings({**BASE, "MFA_FAILURE_ALERT_THRESHOLD": "5", "MFA_FAILURE_LOCK_THRESHOLD": "20"})
    assert (s.mfa_failure_alert_threshold, s.mfa_failure_lock_threshold) == (5, 20)


def test_host_and_api_docs_come_from_validated_settings():
    """L3: main.py used to read HOST and API_DOCS from os.environ (so .env had no effect)."""
    assert load_settings({**BASE, "HOST": "0.0.0.0",
                          "ALLOW_NON_PRODUCTION_DEPLOYMENT": "true"}).host == "0.0.0.0"
    assert load_settings(production(HOST="10.0.0.5", TRUSTED_PROXY_CIDRS="10.0.0.2")).host == "10.0.0.5"
    assert load_settings(production(API_DOCS="true")).api_docs is True
    assert load_settings({**BASE, "API_DOCS": "false"}).api_docs is False
    assert "os.environ" not in inspect.getsource(main_module)


def test_new_payment_and_plan_settings_have_their_defaults():
    s = load_settings(BASE)
    assert s.payments.work_cancel_claim_days == 7 and s.payments.admin_adjustment_max == 10_000
    assert s.plan.refund_unstarted_invites is True and s.email.smtp_ssl is False
    assert problems_of({**BASE, "WORK_CANCEL_CLAIM_DAYS": "0"})
    assert problems_of({**BASE, "ADMIN_ADJUSTMENT_MAX_BERRY": "0"})


def test_unknown_log_level_is_refused():
    assert problems_of({**BASE, "LOG_LEVEL": "loud"}) == ["LOG_LEVEL: unknown level 'loud'"]


# ---------------------------------------------------------------- deployment shape (review S7, S9)
def _without_node_env(env: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in env.items() if k != "NODE_ENV"}


def test_a_production_deployment_without_node_env_is_refused():
    """S7: NODE_ENV defaults to development, and every production protection keys on it. A
    service environment that forgot it used to start with live money on a public origin, admin
    routes without two-step verification, a non-Secure cookie and the published data key."""
    env = _without_node_env(production(DATA_ENCRYPTION_KEY=None, HOST="0.0.0.0"))
    with pytest.raises(ConfigError) as err:
        load_settings(env, use_environment=False)
    problems = err.value.problems
    assert ("RAZORPAY_MODE=live (real money) needs NODE_ENV=production; use test keys or the mock "
            "gateway elsewhere") in problems
    assert ("DATA_ENCRYPTION_KEY is required when APP_ORIGIN is not localhost (the built-in "
            "development key is public)") in problems
    assert any(p.startswith("NODE_ENV=development is for a localhost-only setup, but APP_ORIGIN is "
                            "https://cofoundry.example.com") for p in problems)
    # The explicit escape hatch lifts the deployment-shape refusal only: never live money, never
    # the development key on a non-localhost origin.
    lifted = problems_of({**env, "ALLOW_NON_PRODUCTION_DEPLOYMENT": "true"})
    assert any(p.startswith("RAZORPAY_MODE=live (real money)") for p in lifted)
    assert any(p.startswith("DATA_ENCRYPTION_KEY is required when APP_ORIGIN") for p in lifted)
    assert not any(p.startswith("NODE_ENV=development is for a localhost-only") for p in lifted)


def test_live_payments_need_production_even_on_localhost():
    live = {"RAZORPAY_MODE": "live", "RAZORPAY_KEY_ID": "rzp_live_AbCdEf123456",
            "RAZORPAY_KEY_SECRET": "live-key-secret-0123456789",
            "RAZORPAY_WEBHOOK_SECRET": "webhook-secret-0123456789-abcdefghijkl"}
    for node_env in ("development", "test"):
        assert any(p.startswith("RAZORPAY_MODE=live (real money) needs NODE_ENV=production")
                   for p in problems_of({**BASE, "NODE_ENV": node_env, **live}))
    assert not problems_of(production())  # production with live keys stays valid
    for mode in ("mock", "disabled"):  # development keeps working
        assert not problems_of({**BASE, "RAZORPAY_MODE": mode, "RAZORPAY_KEY_ID": "rzp_test_x",
                                "RAZORPAY_KEY_SECRET": "s" * 20, "RAZORPAY_WEBHOOK_SECRET": "w" * 20})


def test_outside_production_only_localhost_is_served_unless_explicitly_allowed():
    public = {**BASE, "APP_ORIGIN": "https://demo.example.com", "DATA_ENCRYPTION_KEY": KEY}
    assert any(p.startswith("NODE_ENV=development is for a localhost-only setup, but APP_ORIGIN is "
                            "https://demo.example.com") for p in problems_of(public))
    assert not problems_of({**public, "ALLOW_NON_PRODUCTION_DEPLOYMENT": "true"})
    assert any(p.startswith("NODE_ENV=development is for a localhost-only setup, but HOST is 0.0.0.0")
               for p in problems_of({**BASE, "HOST": "0.0.0.0"}))
    for loopback in ("127.0.0.1", "127.0.0.2", "::1", "localhost"):
        assert not problems_of({**BASE, "HOST": loopback}), loopback
    # A LAN https origin (camera and microphone tests) is allowed, but not with the public key.
    lan = {**BASE, "APP_ORIGIN": "https://192.168.1.4:5173", "ALLOW_NON_PRODUCTION_DEPLOYMENT": "true"}
    assert problems_of(lan) == ["DATA_ENCRYPTION_KEY is required when APP_ORIGIN is not localhost "
                                "(the built-in development key is public)"]
    assert not problems_of({**lan, "DATA_ENCRYPTION_KEY": KEY})
    # The development template still starts as it is.
    from dotenv import dotenv_values

    from cofoundry_api.config import REPO_ROOT

    dev = {k: v for k, v in dotenv_values(REPO_ROOT / ".env.example").items() if v is not None}
    s = load_settings(dev, use_environment=False)
    assert s.env == "development" and s.host == "127.0.0.1"


def test_a_missing_node_env_is_reported_at_startup():
    s = load_settings(_without_node_env(BASE), use_environment=False)
    assert s.env == "development"
    assert "NODE_ENV is not set: running as development (no production protections)" in s.warnings
    assert not any("NODE_ENV" in w for w in load_settings(BASE).warnings)


def test_production_binds_loopback_and_trusts_forwarded_for_only_from_listed_proxies():
    """S9: production used to bind 0.0.0.0 by default with X-Forwarded-For trusted from any
    peer, so a client reaching :5000 directly picked its own rate-limit address."""
    s = load_settings(production())
    assert s.host == "127.0.0.1"
    assert [str(n) for n in s.trusted_proxy_networks] == ["127.0.0.0/8", "::1/128"]
    problems = problems_of(production(HOST="0.0.0.0"))
    assert any(p.startswith("HOST=0.0.0.0 accepts connections from other machines: set "
                            "TRUSTED_PROXY_CIDRS") for p in problems)
    containers = load_settings(production(HOST="0.0.0.0",
                                          TRUSTED_PROXY_CIDRS=" 172.18.0.0/16, 10.0.0.7 ,"))
    assert [str(n) for n in containers.trusted_proxy_networks] == ["172.18.0.0/16", "10.0.0.7/32"]
    assert "TRUSTED_PROXY_CIDRS must be comma-separated IP addresses or CIDRs" in problems_of(
        production(HOST="0.0.0.0", TRUSTED_PROXY_CIDRS="proxy.internal"))
    # Clients that connect directly (no proxy, ALLOW_UNPROXIED_PRODUCTION) never use the header.
    assert not problems_of(production(HOST="0.0.0.0", TRUST_PROXY_HOPS="0",
                                      ALLOW_UNPROXIED_PRODUCTION="true"))
