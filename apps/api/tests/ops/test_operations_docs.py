"""Operator documentation stays runnable (audit L65, L6).

* The README's production command must start as written once its ``<…>`` placeholders are
  filled — also on a server where someone copied ``.env.example`` to ``.env`` (environment
  variables win, the file fills every gap).
* ``docs/operations/production.env.example`` must be complete, and refused while it still
  holds its ``CHANGE_ME`` placeholders.
* The README and PORTING.md describe the real test harness, not the retired Express one.
"""

from __future__ import annotations

import base64
import re
import secrets
import shlex
from pathlib import Path

import pytest
from dotenv import dotenv_values

from cofoundry_api.config import REPO_ROOT, ConfigError, load_settings

README = REPO_ROOT / "README.md"
TEMPLATE = REPO_ROOT / "docs" / "operations" / "production.env.example"
DEV_ENV_EXAMPLE = REPO_ROOT / ".env.example"
PORTING = REPO_ROOT / "apps" / "api" / "PORTING.md"
_PLACEHOLDER = re.compile(r"<[^>]*>|CHANGE_ME")


def readme_production_env() -> dict[str, str]:
    """Variables of the README's ``export NODE_ENV=production ...`` command."""
    text = README.read_text(encoding="utf-8")
    block = re.search(r"```bash\n((?:(?!```).)*?export NODE_ENV=production(?:(?!```).)*)```", text, re.S)
    assert block, "README: production block with `export NODE_ENV=production` not found"
    joined = block.group(1).replace("\\\n", " ")
    line = next(ln for ln in joined.splitlines() if ln.lstrip().startswith("export NODE_ENV="))
    tokens = shlex.split(line, comments=True)
    assert tokens[0] == "export"
    return dict(token.split("=", 1) for token in tokens[1:])


def filled(env: dict[str, str]) -> dict[str, str]:
    """Placeholders replaced by valid sample values (what an operator does)."""
    out = {}
    for key, value in env.items():
        if not _PLACEHOLDER.search(value):
            out[key] = value
        elif key == "DATA_ENCRYPTION_KEY":
            out[key] = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
        else:
            out[key] = _PLACEHOLDER.sub(secrets.token_hex(16), value)  # 32 random characters
    return out


@pytest.fixture
def web_build(tmp_path: Path) -> dict[str, str]:
    """`npm run build` output (production serves the SPA and refuses to start without it)."""
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html>", encoding="utf-8")
    return {"WEB_DIST_DIR": str(dist)}


def _assert_production(settings) -> None:
    assert settings.is_production
    assert settings.app_origin.startswith("https://")
    assert settings.trust_proxy_hops >= 1
    assert settings.demo_mode is False
    assert settings.email.provider == "smtp" and settings.email.smtp_starttls
    assert settings.payments.mode == "live"
    assert len(settings.data_encryption_key) == 32


def test_readme_production_command_starts_as_written(web_build):
    env = readme_production_env()
    for required in ("TRUST_PROXY_HOPS", "DATA_ENCRYPTION_KEY", "RESUME_STORAGE_DIR", "SMTP_HOST",
                     "RAZORPAY_WEBHOOK_SECRET", "DEMO_MODE"):
        assert required in env, f"README production command lacks {required}"
    _assert_production(load_settings({**filled(env), **web_build}))


def test_readme_production_command_also_wins_over_a_copied_development_env(web_build):
    # The audit's case: `cp .env.example .env` (README setup), then the production command.
    # The development file's mock payments / console email / demo mode used to fill the gaps
    # and make production refuse to start.
    dev = {k: v for k, v in dotenv_values(DEV_ENV_EXAMPLE).items() if v is not None}
    _assert_production(load_settings({**dev, **filled(readme_production_env()), **web_build}))


def test_the_old_readme_command_was_refused(web_build):
    # NODE_ENV/APP_ORIGIN/MONGODB_URI/DATA_ENCRYPTION_KEY only (the README before the fix).
    key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    with pytest.raises(ConfigError) as err:
        load_settings({"NODE_ENV": "production", "APP_ORIGIN": "https://cofoundry.example.com",
                       "MONGODB_URI": "mongodb://db1.internal:27017/cofoundry?replicaSet=rs0",
                       "DATA_ENCRYPTION_KEY": key, **web_build})
    assert any("RESUME_STORAGE_DIR" in p for p in err.value.problems)


def test_production_template_is_complete_and_refused_until_filled(web_build):
    template = {k: v for k, v in dotenv_values(TEMPLATE).items() if v is not None}
    assert template["NODE_ENV"] == "production"
    with pytest.raises(ConfigError) as err:
        load_settings({**template, **web_build})
    problems = " ".join(err.value.problems)
    assert "DATA_ENCRYPTION_KEY" in problems and "RAZORPAY_KEY_SECRET" in problems
    settings = load_settings({**filled(template), **web_build})
    _assert_production(settings)
    assert settings.llm.provider == "groq" and settings.payments.withdrawals_enabled is False


def test_docs_describe_the_pytest_harness_not_the_express_one():
    readme = README.read_text(encoding="utf-8")
    assert "MONGODB_TEST_EXPECT_TRANSACTIONS" not in readme  # Express harness only
    assert "MONGOD_BINARY" in readme and "MONGODB_TEST_URI" in readme
    assert "E2E_MONGODB_URI" in readme and "cofoundry_e2e_" in readme
    assert "apps/server/src/ai" not in readme  # team table points at apps/api
    porting = PORTING.read_text(encoding="utf-8")
    assert "migrations 1–8 already exist" not in porting
    assert "append-only" in porting


def test_env_example_comments_describe_the_fastapi_backend():
    # Audit L65: the development template pointed operators at the retired Express server.
    text = DEV_ENV_EXAMPLE.read_text(encoding="utf-8")
    assert "apps/server/var" not in text and "in front of Express" not in text
    assert "Development default: apps/api/var/resumes" in text
    from cofoundry_api.config import API_ROOT

    assert (API_ROOT / "var" / "resumes").relative_to(REPO_ROOT).as_posix() == "apps/api/var/resumes"


def test_the_sentry_sdk_is_a_pinned_optional_dependency():
    # Audit L14: SENTRY_DSN needs the SDK; it is pinned (one version, in both install paths).
    import tomllib

    api = REPO_ROOT / "apps" / "api"
    extra = tomllib.loads((api / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"]["optional-dependencies"]["sentry"]
    assert len(extra) == 1 and re.fullmatch(r"sentry-sdk==\d+\.\d+\.\d+", extra[0])
    lines = [ln.strip() for ln in (api / "requirements-sentry.txt").read_text(
        encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    assert lines == ["-r requirements.txt", extra[0]]
    for template in (DEV_ENV_EXAMPLE, TEMPLATE):
        assert "requirements-sentry.txt" in template.read_text(encoding="utf-8")


def test_payment_docs_never_claim_the_real_razorpay_integration_is_verified():
    # Audits M22 / L34: real Checkout and the RazorpayX VPA validation have never run with real
    # keys. The docs say so and carry the go-live checklist; SECURITY.md states the real COOP.
    docs = REPO_ROOT / "docs"
    payments = (docs / "architecture" / "BERRY_AND_PAYMENTS.md").read_text(encoding="utf-8")
    assert "Verified only against the mock gateway" in payments
    assert "The VPA validation request is unverified" in payments
    assert "BERRY_WITHDRAWALS_ENABLED=true" in payments
    runbook = (docs / "operations" / "RUNBOOK.md").read_text(encoding="utf-8")
    section = runbook.split("### Before the first real payment", 1)[1].split("\n## ", 1)[0]
    checklist = " ".join(section.split())  # Markdown line wrapping does not matter
    for item in ("3-D Secure", "netbanking", "wallet", "UPI", "Chrome", "Firefox", "Safari",
                 "same-origin-allow-popups", "UPI ID"):
        assert item in checklist, item
    security = (docs / "architecture" / "SECURITY.md").read_text(encoding="utf-8")
    assert "COOP/CORP same-origin" not in security
    assert "`same-origin-allow-popups` while payments are on" in security
    assert "## Accepted limitations" in security and "maker-checker" in security
    from cofoundry_api.core import http

    assert "same-origin-allow-popups" in Path(http.__file__).read_text(encoding="utf-8")


def test_documented_mongodb_containers_listen_on_loopback_only():
    # Security review S8: `docker run -p 27017:27017 ... mongo:8` published an unauthenticated
    # mongod on every interface (the image adds --bind_ip_all; Docker's rules bypass ufw).
    commands = []
    for doc in (README, TEMPLATE.parent / "RUNBOOK.md", DEV_ENV_EXAMPLE):
        for cmd in re.findall(r"docker run[^\n`]*", doc.read_text(encoding="utf-8")):
            commands.append(cmd)
            mappings = re.findall(r"(?:-p|--publish)[ =](\S+)", cmd)
            assert all(m.startswith("127.0.0.1:") for m in mappings), f"{doc.name}: {cmd}"
    assert any("mongo" in c for c in commands)  # the Docker alternative is still documented
    readme = README.read_text(encoding="utf-8")
    assert "The container has no authentication" in readme
    # rs.initiate() names the member by an address the host can reach (not the container name).
    assert "host: '127.0.0.1:27017'" in readme


def test_docs_describe_the_loopback_bind_and_the_trusted_proxies():
    # Security review S9: the template and README used to bind 0.0.0.0 in production.
    template = dotenv_values(TEMPLATE)
    assert template["HOST"] == "127.0.0.1"
    readme = README.read_text(encoding="utf-8")
    assert "0.0.0.0:5000 for the proxy" not in readme
    runbook = (TEMPLATE.parent / "RUNBOOK.md").read_text(encoding="utf-8")
    assert "TRUSTED_PROXY_CIDRS" in runbook and "ALLOW_NON_PRODUCTION_DEPLOYMENT" in runbook
