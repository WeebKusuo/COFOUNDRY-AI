"""Environment configuration (port of apps/server/src/config/env.ts, extended).

Startup MUST fail when required values are missing or unsafe. ``load_settings`` raises
``ConfigError`` listing every problem without echoing secrets. The variable names are the same
as the Express server's, so one repository-root ``.env`` works for both during the migration.
"""

from __future__ import annotations

import base64
import ipaddress
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationError, ValidationInfo, field_validator
from pydantic_core import PydanticCustomError, PydanticUseDefault
from pydantic_settings import BaseSettings, SettingsConfigDict

API_ROOT = Path(__file__).resolve().parent.parent  # apps/api
REPO_ROOT = API_ROOT.parent.parent

SESSION_ABSOLUTE_SECONDS = 28_800

Env = Literal["development", "test", "production"]


class ConfigError(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("Invalid configuration:\n  - " + "\n  - ".join(problems))
        self.problems = problems


def _blank_to_none(v: object) -> object:
    if isinstance(v, str) and v.strip() == "":
        return None
    return v.strip() if isinstance(v, str) else v


class RawSettings(BaseSettings):
    """Raw, typed environment. Cross-field rules live in ``load_settings``."""

    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    NODE_ENV: Env = "development"
    PORT: int = Field(5000, ge=1, le=65535)
    INTERNAL_PORT: int = Field(5001, ge=0, le=65535)
    APP_ORIGIN: str
    MONGODB_URI: str
    SESSION_TTL_SECONDS: int = Field(SESSION_ABSOLUTE_SECONDS, ge=60, le=SESSION_ABSOLUTE_SECONDS)

    # --- AI interviewer/evaluator -------------------------------------------------------------
    LLM_PROVIDER: str = "disabled"
    LLM_MODEL: str | None = None
    LLM_INTERVIEWER_MODEL: str | None = None
    LLM_EVALUATOR_MODEL: str | None = None
    LLM_API_KEY: str | None = None
    LLM_BASE_URL: str | None = None
    LLM_TIMEOUT_MS: int = Field(20_000, ge=1_000, le=120_000)
    LLM_MAX_ATTEMPTS: int = Field(3, ge=1, le=5)

    # --- Speech service -----------------------------------------------------------------------
    SPEECH_PROVIDER: Literal["disabled", "http", "mock"] = "disabled"
    SPEECH_SERVICE_URL: str | None = None
    SPEECH_SERVICE_TOKEN: str | None = None
    SPEECH_TIMEOUT_MS: int = Field(90_000, ge=1_000, le=300_000)

    # --- Code execution -----------------------------------------------------------------------
    CODE_EXECUTION_PROVIDER: Literal["disabled", "judge0", "mock"] = "disabled"
    JUDGE0_URL: str | None = None
    JUDGE0_AUTH_TOKEN: str | None = None
    JUDGE0_LANGUAGE_ID_JAVASCRIPT: int = Field(63, ge=1)
    JUDGE0_LANGUAGE_ID_PYTHON: int = Field(71, ge=1)
    JUDGE0_TIMEOUT_MS: int = Field(30_000, ge=1_000, le=120_000)

    DEMO_MODE: bool = True
    #: Production refuses DEMO_MODE=true (shared demo identities) unless explicitly allowed.
    ALLOW_DEMO_MODE_IN_PRODUCTION: bool = False
    #: Bind address of the public listener (default 127.0.0.1, also in production: the TLS
    #: reverse proxy runs on the same host). Containers set 0.0.0.0 and TRUSTED_PROXY_CIDRS.
    HOST: str | None = None
    #: Peers whose X-Forwarded-For is believed (comma-separated addresses or CIDRs; default
    #: loopback). Any other peer is keyed on its own address. Required in production when HOST
    #: is not loopback, or a client reaching the API directly picks its own rate-limit address.
    TRUSTED_PROXY_CIDRS: str | None = None
    #: Outside production, a non-localhost APP_ORIGIN or a non-loopback HOST is refused: that is
    #: a deployment without production's protections (admin two-step verification, Secure
    #: cookies, HSTS, hidden API docs). Set this only for a deliberate non-production server
    #: (a LAN or tunnel demo); staging runs NODE_ENV=production.
    ALLOW_NON_PRODUCTION_DEPLOYMENT: bool = False
    #: Serve Swagger UI at /api/docs and the schema at /api/openapi.json (default: off in production).
    API_DOCS: bool | None = None
    LOG_LEVEL: str | None = None
    LOG_FORMAT: Literal["json", "console"] | None = None
    LOG_FILE: str | None = None
    TRUST_PROXY_HOPS: int = Field(0, ge=0, le=5)
    #: Production runs behind a TLS reverse proxy (TRUST_PROXY_HOPS >= 1); set this only when
    #: clients really connect to the API directly.
    ALLOW_UNPROXIED_PRODUCTION: bool = False
    SERVE_WEB: bool | None = None
    WEB_DIST_DIR: str | None = None
    RESUME_STORAGE_DIR: str | None = None
    SENTRY_DSN: str | None = None

    # --- Accounts (new) -----------------------------------------------------------------------
    SIGNUP_ENABLED: bool = True
    REQUIRE_EMAIL_VERIFICATION: bool = True
    DEFAULT_COHORT_ID: str = "pilot"
    #: 32 random bytes, base64url. Encrypts TOTP secrets at rest. Required in production.
    DATA_ENCRYPTION_KEY: str | None = None
    #: Comma-separated previous keys (base64url, 32 bytes each) still accepted for DECRYPTION
    #: while secrets are re-encrypted with DATA_ENCRYPTION_KEY (key rotation).
    DATA_ENCRYPTION_KEYS_PREVIOUS: str | None = None
    #: Consecutive wrong second-factor codes before the owner is emailed / sign-in by code is
    #: locked until the password is reset or a recovery code is used.
    MFA_FAILURE_ALERT_THRESHOLD: int = Field(10, ge=3, le=1000)
    MFA_FAILURE_LOCK_THRESHOLD: int = Field(50, ge=5, le=100_000)
    #: Admins and moderators must complete TOTP before privileged routes work.
    MFA_REQUIRED_FOR_PRIVILEGED: bool | None = None
    EMAIL_PROVIDER: Literal["console", "smtp", "memory"] = "console"
    EMAIL_FROM: str = "CoFoundry AI <no-reply@cofoundry.local>"
    EMAIL_OUTBOX_DIR: str | None = None
    SMTP_HOST: str | None = None
    SMTP_PORT: int = Field(587, ge=1, le=65535)
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_STARTTLS: bool = True
    #: Implicit TLS (SMTPS, usually port 465) instead of STARTTLS.
    SMTP_SSL: bool = False

    # --- Berry and payments (new) -------------------------------------------------------------
    #: disabled: no top-ups | test/live: Razorpay API | mock: deterministic double (tests only).
    RAZORPAY_MODE: Literal["disabled", "test", "live", "mock"] = "disabled"
    #: Production refuses RAZORPAY_MODE=disabled (the paywall and Berry would be unusable) and
    #: RAZORPAY_MODE=test (test payments would credit real Berry) unless explicitly allowed.
    ALLOW_PAYMENTS_DISABLED_IN_PRODUCTION: bool = False
    ALLOW_RAZORPAY_TEST_IN_PRODUCTION: bool = False
    RAZORPAY_KEY_ID: str | None = None
    RAZORPAY_KEY_SECRET: str | None = None
    RAZORPAY_WEBHOOK_SECRET: str | None = None
    RAZORPAY_BASE_URL: str = "https://api.razorpay.com"
    #: RazorpayX current-account number used as the payout source (payouts stay off without it).
    RAZORPAYX_ACCOUNT_NUMBER: str | None = None
    BERRY_TOPUP_MIN: int = Field(100, ge=1)
    BERRY_TOPUP_MAX: int = Field(200_000, ge=1)
    #: Settlement rules are not final: withdrawals stay off until explicitly enabled.
    BERRY_WITHDRAWALS_ENABLED: bool = False
    BERRY_WITHDRAWAL_MIN: int = Field(500, ge=1)
    #: A founder may ask for unspent top-up Berry back within this many days (0 disables).
    BERRY_TOPUP_REFUND_DAYS: int = Field(7, ge=0, le=180)
    #: Days a founder has to review submitted paid work before the held Berry is released
    #: to the contributor automatically (protects contributors from unpaid work).
    WORK_AUTO_RELEASE_DAYS: int = Field(14, ge=1, le=90)
    #: Days a negotiation may sit without a response before it expires.
    OFFER_RESPONSE_DAYS: int = Field(7, ge=1, le=60)
    #: When the FOUNDER cancels work that has started (funded offer / active sprint) before the
    #: contributor submitted, the Berry stays held this many days so the contributor can claim
    #: payment for partial work; without a claim it returns to the founder.
    WORK_CANCEL_CLAIM_DAYS: int = Field(7, ge=1, le=60)
    #: Largest single administrative Berry adjustment (either direction).
    ADMIN_ADJUSTMENT_MAX_BERRY: int = Field(10_000, ge=1, le=1_000_000)
    #: Most Berry (either direction, summed) one administrator may adjust in any 24 hours.
    ADMIN_ADJUSTMENT_DAILY_MAX_BERRY: int = Field(25_000, ge=1, le=10_000_000)

    # --- Founder plan (new) -------------------------------------------------------------------
    FREE_INTERVIEW_QUOTA: int = Field(3, ge=0, le=1000)
    SUBSCRIPTION_PRICE_INR: int = Field(999, ge=1)
    SUBSCRIPTION_PERIOD_DAYS: int = Field(30, ge=1, le=366)
    #: Interview requests included per paid period; 0 means unlimited.
    SUBSCRIPTION_INTERVIEW_QUOTA: int = Field(0, ge=0, le=100_000)
    #: Give an interview request back when the invitation ends without the interview ever
    #: starting (declined, expired, cancelled, brief closed).
    REFUND_UNSTARTED_INTERVIEW_REQUESTS: bool = True

    @field_validator("*", mode="before")
    @classmethod
    def _blank_means_default(cls, v: object, info: ValidationInfo) -> object:
        # `FOO=` in .env behaves like an unset variable (as in the Express server). Defaults
        # are validated too (pydantic-settings), so only blank *strings* are rewritten.
        if not isinstance(v, str):
            return v
        v = _blank_to_none(v)
        if v is None:
            if cls.model_fields[info.field_name].is_required():  # type: ignore[index]
                raise PydanticCustomError("missing", "is required")
            raise PydanticUseDefault()
        return v


@dataclass(frozen=True)
class LlmConfig:
    provider: str
    interviewer_model: str | None
    evaluator_model: str | None
    api_key: str | None
    base_url: str | None
    timeout_ms: int
    max_attempts: int


@dataclass(frozen=True)
class SpeechConfig:
    provider: Literal["disabled", "http", "mock"]
    url: str | None
    token: str | None
    timeout_ms: int


@dataclass(frozen=True)
class CodeExecutionConfig:
    provider: Literal["disabled", "judge0", "mock"]
    judge0_url: str | None
    judge0_auth_token: str | None
    language_ids: dict[str, int]
    timeout_ms: int


@dataclass(frozen=True)
class EmailConfig:
    provider: Literal["console", "smtp", "memory"]
    sender: str
    outbox_dir: Path
    smtp_host: str | None
    smtp_port: int
    smtp_username: str | None
    smtp_password: str | None
    smtp_starttls: bool
    smtp_ssl: bool = False


@dataclass(frozen=True)
class PaymentsConfig:
    mode: Literal["disabled", "test", "live", "mock"]
    key_id: str | None
    key_secret: str | None
    webhook_secret: str | None
    base_url: str
    payout_account_number: str | None
    topup_min: int
    topup_max: int
    withdrawals_enabled: bool
    withdrawal_min: int
    topup_refund_days: int
    work_auto_release_days: int
    offer_response_days: int
    work_cancel_claim_days: int = 7
    admin_adjustment_max: int = 10_000
    admin_adjustment_daily_max: int = 25_000

    @property
    def enabled(self) -> bool:
        return self.mode != "disabled"


@dataclass(frozen=True)
class PlanConfig:
    free_interview_quota: int
    subscription_price_inr: int
    subscription_period_days: int
    subscription_interview_quota: int  # 0 = unlimited
    refund_unstarted_invites: bool = True


@dataclass(frozen=True)
class Settings:
    env: Env
    is_production: bool
    port: int
    internal_port: int
    app_origin: str
    mongodb_uri: str
    session_ttl_seconds: int
    llm: LlmConfig
    speech: SpeechConfig
    code_execution: CodeExecutionConfig
    demo_mode: bool
    log_level: str
    log_format: Literal["json", "console"]
    log_file: str | None
    trust_proxy_hops: int
    serve_web: bool
    web_dist_dir: Path
    resume_storage_dir: Path
    sentry_dsn: str | None
    signup_enabled: bool
    require_email_verification: bool
    default_cohort_id: str
    data_encryption_key: bytes
    mfa_required_for_privileged: bool
    email: EmailConfig
    payments: PaymentsConfig
    plan: PlanConfig
    warnings: list[str] = field(default_factory=list)
    host: str = "127.0.0.1"
    api_docs: bool = True
    #: Previous data keys, accepted for decryption only (rotation).
    data_encryption_keys_previous: tuple[bytes, ...] = ()
    mfa_failure_alert_threshold: int = 10
    mfa_failure_lock_threshold: int = 50
    #: Peers whose X-Forwarded-For counts (main.TrustedProxyHeaders); others are keyed on
    #: their own address.
    trusted_proxy_networks: tuple[IPNetwork, ...] = ()


def parse_origin(value: str) -> str | None:
    """Normalise and validate a bare origin; None when it is not one."""
    try:
        u = urlsplit(value)
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.hostname:
        return None
    if u.username or u.password or u.query or u.fragment:
        return None
    if u.path not in ("", "/"):
        return None
    try:
        port = u.port
    except ValueError:
        return None
    default = {"http": 80, "https": 443}[u.scheme]
    host = u.hostname
    if ":" in host:  # IPv6
        host = f"[{host}]"
    return f"{u.scheme}://{host}" + (f":{port}" if port and port != default else "")


def is_loopback_host(hostname: str | None) -> bool:
    return hostname in ("localhost", "127.0.0.1", "::1", "[::1]")


IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
LOOPBACK_NETWORKS: tuple[IPNetwork, ...] = (ipaddress.ip_network("127.0.0.0/8"),
                                            ipaddress.ip_network("::1/128"))


def is_loopback_bind(host: str) -> bool:
    """A listen address only this machine can reach (127.0.0.0/8, ::1, localhost)."""
    if host.strip("[]").lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def parse_networks(value: str) -> tuple[IPNetwork, ...] | None:
    """Comma-separated addresses or CIDRs; None when any entry is neither (or none is given)."""
    nets: list[IPNetwork] = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            return None
    return tuple(nets) or None


#: The operator chooses the Razorpay webhook secret: production needs at least this many
#: characters (RUNBOOK §7 asks for 32+ random characters).
PRODUCTION_WEBHOOK_SECRET_MIN = 32
#: Words that only template and sample values contain (the .env.example values among them).
_PLACEHOLDER_SECRET = re.compile(r"change[-_ ]?me|placeholder|mock|dummy|example|sample|"
                                 r"your[-_ ]|secret[-_ ]?here|[<>]", re.IGNORECASE)


def looks_like_placeholder(value: str) -> bool:
    """A template or sample value rather than a generated secret (``local-mock-secret-change-me``,
    ``CHANGE_ME``, ``<webhook secret>``...), or one with almost no variety (``aaaa...``)."""
    v = value.strip()
    return bool(_PLACEHOLDER_SECRET.search(v)) or len(set(v)) < 8


def is_service_url(value: str) -> bool:
    """Service endpoints: https, or http on loopback only; never embedded credentials."""
    try:
        u = urlsplit(value)
    except ValueError:
        return False
    if u.username or u.password or not u.hostname:
        return False
    if u.scheme == "https":
        return True
    return u.scheme == "http" and is_loopback_host(u.hostname)


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


#: Insecure, fixed development key so TOTP secrets survive restarts locally. Never in production.
_DEV_DATA_KEY = b"cofoundry-development-only-key!!"


class _SourceOnlySettings(RawSettings):
    """RawSettings read from the given values ALONE: no environment variables, no .env file."""

    @classmethod
    def settings_customise_sources(cls, settings_cls, init_settings, env_settings,  # type: ignore[override]
                                   dotenv_settings, file_secret_settings):
        return (init_settings,)


def load_settings(source: dict[str, str] | None = None, *,
                  use_environment: bool = True) -> Settings:
    """Validated settings from the environment (and .env), or from ``source``. With a ``source``,
    variables it omits still come from the environment unless ``use_environment=False`` (the
    OpenAPI export, which must not depend on the shell it runs in)."""
    try:
        if source is None:
            raw = RawSettings()  # type: ignore[call-arg]
        elif use_environment:
            raw = RawSettings(_env_file=None, **source)  # type: ignore[call-arg]
        else:
            raw = _SourceOnlySettings(**source)  # type: ignore[call-arg]
    except ValidationError as exc:
        problems = []
        for err in exc.errors():
            name = ".".join(str(p) for p in err["loc"]) or "env"
            msg = "is required" if err["type"] == "missing" else err["msg"]
            problems.append(f"{name}: {msg}")
        raise ConfigError(problems) from None

    problems: list[str] = []
    warnings: list[str] = []
    prod = raw.NODE_ENV == "production"

    if "NODE_ENV" not in raw.model_fields_set:
        warnings.append("NODE_ENV is not set: running as development (no production protections)")

    origin = parse_origin(raw.APP_ORIGIN)
    origin_is_local = True
    if not origin:
        problems.append("APP_ORIGIN must be a bare origin such as https://app.example.com")
    else:
        u = urlsplit(origin)
        origin_is_local = is_loopback_host(u.hostname)
        if prod and u.scheme != "https":
            problems.append("APP_ORIGIN must use https in production")
        if not prod and u.scheme == "http" and not origin_is_local:
            problems.append("APP_ORIGIN may use http only on localhost")

    if not re.match(r"^mongodb(\+srv)?://", raw.MONGODB_URI):
        problems.append("MONGODB_URI: must start with mongodb:// or mongodb+srv://")

    provider = raw.LLM_PROVIDER
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", provider):
        problems.append('LLM_PROVIDER must be a lowercase label like "disabled"')
    interviewer = raw.LLM_INTERVIEWER_MODEL or raw.LLM_MODEL
    real_llm = provider not in ("disabled", "mock")
    if real_llm:
        if not interviewer:
            problems.append("LLM_INTERVIEWER_MODEL is required when LLM_PROVIDER is a real provider")
        if not raw.LLM_EVALUATOR_MODEL:
            problems.append("LLM_EVALUATOR_MODEL is required when LLM_PROVIDER is a real provider")
        if not raw.LLM_API_KEY:
            problems.append("LLM_API_KEY is required when LLM_PROVIDER is a real provider")
    if prod and provider in ("mock", "fake", "test"):
        problems.append(f'LLM_PROVIDER "{provider}" is not allowed in production')
    for name, value in (
        ("LLM_BASE_URL", raw.LLM_BASE_URL),
        ("SPEECH_SERVICE_URL", raw.SPEECH_SERVICE_URL),
        ("JUDGE0_URL", raw.JUDGE0_URL),
    ):
        if value and not is_service_url(value):
            problems.append(
                f"{name} must be an http(s) URL without credentials (http only on localhost)"
            )
    if raw.SPEECH_PROVIDER == "http":
        if not raw.SPEECH_SERVICE_URL:
            problems.append("SPEECH_SERVICE_URL is required when SPEECH_PROVIDER=http")
        if not raw.SPEECH_SERVICE_TOKEN or len(raw.SPEECH_SERVICE_TOKEN) < 32:
            problems.append(
                "SPEECH_SERVICE_TOKEN (at least 32 characters) is required when SPEECH_PROVIDER=http"
            )
    if raw.CODE_EXECUTION_PROVIDER == "judge0" and not raw.JUDGE0_URL:
        problems.append("JUDGE0_URL is required when CODE_EXECUTION_PROVIDER=judge0")
    if prod and raw.SPEECH_PROVIDER == "mock":
        problems.append('SPEECH_PROVIDER "mock" is not allowed in production')
    if prod and raw.CODE_EXECUTION_PROVIDER == "mock":
        problems.append('CODE_EXECUTION_PROVIDER "mock" is not allowed in production')

    # --- web build and private resume storage ----------------------------------------------
    web_dist = Path(raw.WEB_DIST_DIR).resolve() if raw.WEB_DIST_DIR else REPO_ROOT / "apps/web/dist"
    if prod and not raw.RESUME_STORAGE_DIR:
        problems.append(
            "RESUME_STORAGE_DIR is required in production (a private, persistent directory)"
        )
    resume_dir = (
        Path(raw.RESUME_STORAGE_DIR).resolve()
        if raw.RESUME_STORAGE_DIR
        else API_ROOT / "var" / "resumes"
    )
    rr, rw = resume_dir.resolve(), web_dist.resolve()
    if _is_inside(rr, rw) or _is_inside(rw, rr):
        problems.append("RESUME_STORAGE_DIR must be outside the served web directory")

    # --- data encryption key ------------------------------------------------------------------
    data_key = _DEV_DATA_KEY
    if raw.DATA_ENCRYPTION_KEY:
        try:
            padded = raw.DATA_ENCRYPTION_KEY + "=" * (-len(raw.DATA_ENCRYPTION_KEY) % 4)
            data_key = base64.urlsafe_b64decode(padded)
        except (ValueError, TypeError):
            data_key = b""
        if len(data_key) != 32:
            problems.append("DATA_ENCRYPTION_KEY must be 32 random bytes encoded as base64url")
    elif prod:
        problems.append("DATA_ENCRYPTION_KEY is required in production (32 bytes, base64url)")
    elif not origin_is_local:
        # The development key is in this file: with it, any copy of the database reveals every
        # TOTP secret. Only a localhost-only development setup may use it.
        problems.append("DATA_ENCRYPTION_KEY is required when APP_ORIGIN is not localhost "
                        "(the built-in development key is public)")
    else:
        warnings.append("DATA_ENCRYPTION_KEY not set: using the insecure development key")
    previous_keys: list[bytes] = []
    for i, part in enumerate((raw.DATA_ENCRYPTION_KEYS_PREVIOUS or "").split(",")):
        part = part.strip()
        if not part:
            continue
        try:
            k = base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
        except (ValueError, TypeError):
            k = b""
        if len(k) != 32:
            problems.append(f"DATA_ENCRYPTION_KEYS_PREVIOUS entry {i + 1} must be 32 bytes, base64url")
        else:
            previous_keys.append(k)
    if raw.MFA_FAILURE_ALERT_THRESHOLD >= raw.MFA_FAILURE_LOCK_THRESHOLD:
        problems.append("MFA_FAILURE_ALERT_THRESHOLD must be lower than MFA_FAILURE_LOCK_THRESHOLD")

    # --- deployment shape -------------------------------------------------------------------
    # Loopback by default everywhere: the documented proxy runs on the same host, and a public
    # bind would let clients skip it and write their own X-Forwarded-For.
    host = raw.HOST or "127.0.0.1"
    trusted_proxies = LOOPBACK_NETWORKS
    if raw.TRUSTED_PROXY_CIDRS:
        parsed_networks = parse_networks(raw.TRUSTED_PROXY_CIDRS)
        if parsed_networks is None:
            problems.append("TRUSTED_PROXY_CIDRS must be comma-separated IP addresses or CIDRs")
        else:
            trusted_proxies = parsed_networks
    elif prod and raw.TRUST_PROXY_HOPS > 0 and not is_loopback_bind(host):
        problems.append(
            f"HOST={host} accepts connections from other machines: set TRUSTED_PROXY_CIDRS to the "
            "reverse proxy's address or network (X-Forwarded-For from any other peer is ignored), "
            "or bind HOST=127.0.0.1 behind a proxy on the same host"
        )
    if not prod and not raw.ALLOW_NON_PRODUCTION_DEPLOYMENT and (
            not origin_is_local or not is_loopback_bind(host)):
        problems.append(
            f"NODE_ENV={raw.NODE_ENV} is for a localhost-only setup, but "
            + (f"APP_ORIGIN is {origin}" if not origin_is_local else f"HOST is {host}")
            + ": outside production admin routes skip two-step verification, cookies are not "
            "Secure, HSTS is off and the API docs are public. Set NODE_ENV=production (a staging "
            "server too), or ALLOW_NON_PRODUCTION_DEPLOYMENT=true for a deliberate LAN or tunnel "
            "demo"
        )
    if prod and raw.TRUST_PROXY_HOPS == 0 and not raw.ALLOW_UNPROXIED_PRODUCTION:
        problems.append(
            "TRUST_PROXY_HOPS must be at least 1 in production: the API is served over plain HTTP "
            "behind a TLS reverse proxy, and with 0 every client shares the proxy's IP for rate "
            "limits (set ALLOW_UNPROXIED_PRODUCTION=true only if clients connect directly)"
        )
    if prod and raw.MFA_REQUIRED_FOR_PRIVILEGED is False:
        problems.append(
            "MFA_REQUIRED_FOR_PRIVILEGED=false is refused in production: administrators and "
            "moderators must sign in with two-step verification (remove the setting)"
        )
    if prod and raw.DEMO_MODE and not raw.ALLOW_DEMO_MODE_IN_PRODUCTION:
        problems.append(
            "DEMO_MODE=true is refused in production (shared demo identities); set DEMO_MODE=false "
            "or ALLOW_DEMO_MODE_IN_PRODUCTION=true for a public demo"
        )

    # --- email -------------------------------------------------------------------------------
    if raw.EMAIL_PROVIDER == "smtp" and not raw.SMTP_HOST:
        problems.append("SMTP_HOST is required when EMAIL_PROVIDER=smtp")
    if prod and raw.EMAIL_PROVIDER == "memory":
        problems.append('EMAIL_PROVIDER "memory" is not allowed in production')
    if prod and raw.EMAIL_PROVIDER == "console":
        # Password resets and security notices must reach people even when sign-up is closed.
        problems.append("EMAIL_PROVIDER must be smtp in production")
    if raw.SMTP_SSL and raw.SMTP_STARTTLS:
        problems.append("Set either SMTP_SSL (implicit TLS) or SMTP_STARTTLS, not both")
    if prod and raw.EMAIL_PROVIDER == "smtp" and not (raw.SMTP_STARTTLS or raw.SMTP_SSL):
        problems.append("SMTP must use TLS in production (SMTP_STARTTLS=true or SMTP_SSL=true)")

    # --- payments ------------------------------------------------------------------------------
    mode = raw.RAZORPAY_MODE
    if mode in ("test", "live"):
        for name in ("RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET"):
            if not getattr(raw, name):
                problems.append(f"{name} is required when RAZORPAY_MODE={mode}")
        if raw.RAZORPAY_KEY_ID:
            expected = "rzp_live_" if mode == "live" else "rzp_test_"
            if not raw.RAZORPAY_KEY_ID.startswith(expected):
                problems.append(f"RAZORPAY_KEY_ID must start with {expected} in {mode} mode")
        if not is_service_url(raw.RAZORPAY_BASE_URL):
            problems.append("RAZORPAY_BASE_URL must be an https URL")
        if raw.RAZORPAY_KEY_SECRET and len(raw.RAZORPAY_KEY_SECRET) < 16:
            problems.append("RAZORPAY_KEY_SECRET looks like a placeholder (expected 16+ characters)")
        if raw.RAZORPAY_WEBHOOK_SECRET and len(raw.RAZORPAY_WEBHOOK_SECRET) < 16:
            problems.append("RAZORPAY_WEBHOOK_SECRET must be at least 16 random characters")
        if prod:
            # Refund, payment-failure and payout webhooks are trusted on the signature alone
            # (only captures are re-fetched from Razorpay), so the webhook secret must be strong
            # and nothing may still hold a template value (.env.example, production.env.example).
            # Razorpay generates the key secret itself (24 characters), so only its placeholders
            # are refused; the webhook secret is chosen by the operator: 32+ random characters.
            if raw.RAZORPAY_KEY_SECRET and looks_like_placeholder(raw.RAZORPAY_KEY_SECRET):
                problems.append("RAZORPAY_KEY_SECRET looks like a placeholder (use the key "
                                "secret from the Razorpay dashboard)")
            webhook = raw.RAZORPAY_WEBHOOK_SECRET
            if webhook and (len(webhook) < PRODUCTION_WEBHOOK_SECRET_MIN
                            or looks_like_placeholder(webhook)):
                problems.append(f"RAZORPAY_WEBHOOK_SECRET must be at least "
                                f"{PRODUCTION_WEBHOOK_SECRET_MIN} random characters in production "
                                "(not a template value)")
    if not prod and mode == "live":
        # Real money with every production protection off (admin two-step verification,
        # Secure cookies, HSTS, the mandatory data key): never, whatever else is allowed.
        problems.append("RAZORPAY_MODE=live (real money) needs NODE_ENV=production; use test keys "
                        "or the mock gateway elsewhere")
    if prod and mode == "mock":
        problems.append('RAZORPAY_MODE "mock" is not allowed in production')
    if prod and mode == "disabled" and not raw.ALLOW_PAYMENTS_DISABLED_IN_PRODUCTION:
        problems.append(
            "RAZORPAY_MODE=disabled in production leaves Berry top-ups, the founder plan and paid "
            "work unusable; configure live keys or set ALLOW_PAYMENTS_DISABLED_IN_PRODUCTION=true"
        )
    if prod and mode == "test" and not raw.ALLOW_RAZORPAY_TEST_IN_PRODUCTION:
        problems.append(
            "RAZORPAY_MODE=test in production would credit real Berry for test payments; use live "
            "keys or set ALLOW_RAZORPAY_TEST_IN_PRODUCTION=true for a staging deployment"
        )
    if raw.BERRY_WITHDRAWALS_ENABLED:
        if mode == "disabled":
            problems.append("BERRY_WITHDRAWALS_ENABLED=true needs payments (RAZORPAY_MODE test/live)")
        elif mode in ("test", "live") and not raw.RAZORPAYX_ACCOUNT_NUMBER:
            problems.append("BERRY_WITHDRAWALS_ENABLED=true needs RAZORPAYX_ACCOUNT_NUMBER (payout source)")
    if raw.BERRY_TOPUP_MIN > raw.BERRY_TOPUP_MAX:
        problems.append("BERRY_TOPUP_MIN cannot exceed BERRY_TOPUP_MAX")
    if raw.ADMIN_ADJUSTMENT_DAILY_MAX_BERRY < raw.ADMIN_ADJUSTMENT_MAX_BERRY:
        problems.append("ADMIN_ADJUSTMENT_DAILY_MAX_BERRY cannot be below "
                        "ADMIN_ADJUSTMENT_MAX_BERRY (one adjustment would already exceed it)")

    serve_web = raw.SERVE_WEB if raw.SERVE_WEB is not None else prod
    if prod and serve_web and not (web_dist / "index.html").exists():
        problems.append(f"SERVE_WEB is on but the SPA build is missing ({web_dist}); run npm run build")

    if problems:
        raise ConfigError(problems)

    log_level = (raw.LOG_LEVEL or ("silent" if raw.NODE_ENV == "test" else "info")).lower()
    if log_level not in ("fatal", "critical", "error", "warn", "warning", "info", "debug",
                         "trace", "silent"):
        raise ConfigError([f"LOG_LEVEL: unknown level {log_level!r}"])

    return Settings(
        env=raw.NODE_ENV,
        is_production=prod,
        port=raw.PORT,
        internal_port=raw.INTERNAL_PORT,
        app_origin=origin or "",
        mongodb_uri=raw.MONGODB_URI,
        session_ttl_seconds=raw.SESSION_TTL_SECONDS,
        llm=LlmConfig(
            provider=provider,
            interviewer_model=interviewer if real_llm else None,
            evaluator_model=raw.LLM_EVALUATOR_MODEL if real_llm else None,
            api_key=raw.LLM_API_KEY if real_llm else None,
            base_url=raw.LLM_BASE_URL if real_llm else None,
            timeout_ms=raw.LLM_TIMEOUT_MS,
            max_attempts=raw.LLM_MAX_ATTEMPTS,
        ),
        speech=SpeechConfig(
            provider=raw.SPEECH_PROVIDER,
            url=raw.SPEECH_SERVICE_URL if raw.SPEECH_PROVIDER == "http" else None,
            token=raw.SPEECH_SERVICE_TOKEN if raw.SPEECH_PROVIDER == "http" else None,
            timeout_ms=raw.SPEECH_TIMEOUT_MS,
        ),
        code_execution=CodeExecutionConfig(
            provider=raw.CODE_EXECUTION_PROVIDER,
            judge0_url=raw.JUDGE0_URL if raw.CODE_EXECUTION_PROVIDER == "judge0" else None,
            judge0_auth_token=(
                raw.JUDGE0_AUTH_TOKEN if raw.CODE_EXECUTION_PROVIDER == "judge0" else None
            ),
            language_ids={
                "javascript": raw.JUDGE0_LANGUAGE_ID_JAVASCRIPT,
                "python": raw.JUDGE0_LANGUAGE_ID_PYTHON,
            },
            timeout_ms=raw.JUDGE0_TIMEOUT_MS,
        ),
        demo_mode=raw.DEMO_MODE,
        log_level=log_level,
        log_format=raw.LOG_FORMAT or ("json" if prod else "console"),
        log_file=raw.LOG_FILE,
        trust_proxy_hops=raw.TRUST_PROXY_HOPS,
        serve_web=serve_web,
        web_dist_dir=web_dist,
        resume_storage_dir=resume_dir,
        sentry_dsn=raw.SENTRY_DSN,
        signup_enabled=raw.SIGNUP_ENABLED,
        require_email_verification=raw.REQUIRE_EMAIL_VERIFICATION,
        default_cohort_id=raw.DEFAULT_COHORT_ID,
        data_encryption_key=data_key,
        mfa_required_for_privileged=(
            raw.MFA_REQUIRED_FOR_PRIVILEGED if raw.MFA_REQUIRED_FOR_PRIVILEGED is not None else prod
        ),
        email=EmailConfig(
            provider=raw.EMAIL_PROVIDER,
            sender=raw.EMAIL_FROM,
            outbox_dir=(
                Path(raw.EMAIL_OUTBOX_DIR).resolve()
                if raw.EMAIL_OUTBOX_DIR
                else API_ROOT / "var" / "outbox"
            ),
            smtp_host=raw.SMTP_HOST,
            smtp_port=raw.SMTP_PORT,
            smtp_username=raw.SMTP_USERNAME,
            smtp_password=raw.SMTP_PASSWORD,
            smtp_starttls=raw.SMTP_STARTTLS,
            smtp_ssl=raw.SMTP_SSL,
        ),
        payments=PaymentsConfig(
            mode=mode,
            key_id=raw.RAZORPAY_KEY_ID if mode != "disabled" else None,
            key_secret=raw.RAZORPAY_KEY_SECRET if mode != "disabled" else None,
            webhook_secret=raw.RAZORPAY_WEBHOOK_SECRET if mode != "disabled" else None,
            base_url=raw.RAZORPAY_BASE_URL.rstrip("/"),
            payout_account_number=raw.RAZORPAYX_ACCOUNT_NUMBER,
            topup_min=raw.BERRY_TOPUP_MIN,
            topup_max=raw.BERRY_TOPUP_MAX,
            withdrawals_enabled=raw.BERRY_WITHDRAWALS_ENABLED,
            withdrawal_min=raw.BERRY_WITHDRAWAL_MIN,
            topup_refund_days=raw.BERRY_TOPUP_REFUND_DAYS,
            work_auto_release_days=raw.WORK_AUTO_RELEASE_DAYS,
            offer_response_days=raw.OFFER_RESPONSE_DAYS,
            work_cancel_claim_days=raw.WORK_CANCEL_CLAIM_DAYS,
            admin_adjustment_max=raw.ADMIN_ADJUSTMENT_MAX_BERRY,
            admin_adjustment_daily_max=raw.ADMIN_ADJUSTMENT_DAILY_MAX_BERRY,
        ),
        plan=PlanConfig(
            free_interview_quota=raw.FREE_INTERVIEW_QUOTA,
            subscription_price_inr=raw.SUBSCRIPTION_PRICE_INR,
            subscription_period_days=raw.SUBSCRIPTION_PERIOD_DAYS,
            subscription_interview_quota=raw.SUBSCRIPTION_INTERVIEW_QUOTA,
            refund_unstarted_invites=raw.REFUND_UNSTARTED_INTERVIEW_REQUESTS,
        ),
        warnings=warnings,
        host=host,
        api_docs=raw.API_DOCS if raw.API_DOCS is not None else not prod,
        data_encryption_keys_previous=tuple(previous_keys),
        mfa_failure_alert_threshold=raw.MFA_FAILURE_ALERT_THRESHOLD,
        mfa_failure_lock_threshold=raw.MFA_FAILURE_LOCK_THRESHOLD,
        trusted_proxy_networks=trusted_proxies,
    )


def describe_settings(s: Settings) -> dict[str, object]:
    """A safe summary for startup logs: never includes the URI, keys or other secrets."""
    return {
        "env": s.env,
        "port": s.port,
        "internalPort": s.internal_port,
        "appOrigin": s.app_origin,
        "demoMode": s.demo_mode,
        "llmProvider": s.llm.provider,
        "llmInterviewerModel": s.llm.interviewer_model,
        "llmEvaluatorModel": s.llm.evaluator_model,
        "speechProvider": s.speech.provider,
        "codeExecutionProvider": s.code_execution.provider,
        "emailProvider": s.email.provider,
        "paymentsMode": s.payments.mode,
        "withdrawalsEnabled": s.payments.withdrawals_enabled,
        "freeInterviewQuota": s.plan.free_interview_quota,
        "serveWeb": s.serve_web,
        "host": s.host,
        "trustProxyHops": s.trust_proxy_hops,
        "trustedProxies": [str(n) for n in s.trusted_proxy_networks],
    }


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").lower() in ("1", "true", "yes")
