"""Structured, centralised logging (replaces pino in the Express server).

* Every record is one JSON object on stdout (and optionally a file) so a collector (Loki,
  CloudWatch, ELK...) can centralise logs from the API, worker and speech service. Third-party
  loggers (uvicorn, pymongo, asyncio) go through the same handlers (``configure_logging``).
* ``request_id`` / ``user_id`` come from context variables set by the request middleware, so
  every line written while handling a request carries its correlation id automatically; calls to
  internal services and providers forward it as ``X-Request-Id`` (``outbound_headers``).
* Redaction is a safety net, NOT permission to pass secrets to the logger: passwords, OTP codes,
  tokens, cookies, keys and banking details are masked by key name (any naming convention, see
  ``is_sensitive_key``) and by value pattern. Error codes (``errorCode``/``code``) stay readable.
* Error-tracking events (Sentry) are scrubbed by ``scrub_error_event``, which keeps stack frames.

Use ``get_logger(component)`` and pass structured fields as keyword arguments::

    log = get_logger("auth")
    log.info("login succeeded", event="auth.login_success", user_id=user.id)
"""

from __future__ import annotations

import contextvars
import functools
import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None
)
user_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("user_id", default=None)

SERVICE_NAME = "cofoundry-api"

# ------------------------------------------------------------------ key-based redaction
# A key is split into lower-case words (camelCase, PascalCase, snake_case, kebab-case and dotted
# keys alike: "verifyToken", "meta_token", "X-CSRF-Token", "smtp.password", "RAZORPAY_KEY_SECRET")
# and is sensitive when ANY word is a sensitive word or two adjacent words form a sensitive pair.
# "code" alone is NOT sensitive: error codes ("errorCode", "code") must stay readable; one-time
# codes are caught by their qualifier ("otpCode", "totp_code", "recoveryCode", "mfaCode").
SENSITIVE_WORDS = frozenset({
    "password", "passwd", "passphrase", "passcode", "pwd", "secret", "secrets", "token",
    "credential", "credentials", "otp", "totp", "cookie", "cookies", "authorization", "bearer",
    "jwt", "signature", "cvv", "cvc", "ifsc", "vpa", "upi", "iban",
})
SENSITIVE_PAIRS = frozenset({
    ("api", "key"), ("private", "key"), ("secret", "key"), ("access", "key"),
    ("encryption", "key"), ("signing", "key"), ("idempotency", "key"), ("session", "key"),
    ("account", "number"), ("card", "number"), ("bank", "account"), ("fund", "account"),
    ("recovery", "code"), ("mfa", "code"), ("verification", "code"), ("auth", "code"),
    ("backup", "code"), ("security", "code"), ("reset", "code"), ("login", "code"),
    ("mongodb", "uri"), ("mongo", "uri"), ("database", "url"), ("db", "uri"),
    ("connection", "string"),
})
#: Examples kept for readers and older imports; matching uses the word rules above.
SENSITIVE_KEYS = frozenset({
    "password", "passwordHash", "otp", "totpCode", "recoveryCode", "secret", "token",
    "csrfToken", "apiKey", "authorization", "cookie", "set-cookie", "x-csrf-token",
    "idempotency-key", "mongodbUri", "keySecret", "accountNumber", "ifsc", "vpa", "upi",
    "cardNumber", "cvv", "bankAccount", "fund_account", "razorpay_signature", "smtpPassword",
})

_CAMEL_1 = re.compile(r"([a-z0-9])([A-Z])")
_CAMEL_2 = re.compile(r"([A-Z]+)([A-Z][a-z])")
_NON_WORD = re.compile(r"[^A-Za-z0-9]+")


def key_words(key: str) -> list[str]:
    """``"verifyTokenHash"`` → ``["verify", "token", "hash"]`` (any naming convention)."""
    spaced = _CAMEL_2.sub(r"\1 \2", _CAMEL_1.sub(r"\1 \2", key))
    return [w for w in _NON_WORD.split(spaced.lower()) if w]


def _singular(word: str) -> str:
    """``"passwords"`` → ``"password"``, ``"codes"`` → ``"code"`` (``"pass"``/``"status"`` keep
    their ``s``: only a plain plural ``s`` after at least three letters is dropped)."""
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _matches(words: list[str]) -> bool:
    if any(w in SENSITIVE_WORDS for w in words):
        return True
    return any(pair in SENSITIVE_PAIRS for pair in zip(words, words[1:]))


_NO_VALUE = object()


def _is_texty(value: object) -> bool:
    if isinstance(value, str):
        return True
    return isinstance(value, (list, tuple)) and any(isinstance(v, str) for v in value)


def is_sensitive_key(key: object, value: object = _NO_VALUE) -> bool:
    """Whether a value stored under ``key`` must be masked.

    Plurals count like their singular ("passwords", "recoveryCodes", "recovery_codes",
    "backupCodes", "apiKeys", "privateKeys", "resetTokens"), except that a plural "tokens" is
    also the name of LLM usage counters ("inputTokens": 1200): such a key is sensitive only when
    its ``value`` is text (a string or a list holding strings); without a value it is not."""
    verdict = _key_verdict(str(key))
    if verdict != _IF_TEXT:
        return verdict == _ALWAYS
    return value is not _NO_VALUE and _is_texty(value)


_NEVER, _ALWAYS, _IF_TEXT = 0, 1, 2


@functools.lru_cache(maxsize=4096)
def _key_verdict(key: str) -> int:
    # Cached: keys repeat endlessly (log fields, repr names), and the name=value scrubbing of
    # redact_text calls this once per pair, so it must stay cheap on 4000 characters of input.
    words = key_words(key)
    if _matches(words):
        return _ALWAYS
    singular = [_singular(w) for w in words]
    if singular == words or not _matches(singular):
        return _NEVER
    # Sensitive only through a plural: certain unless the plural is "tokens" (a usage counter).
    without_tokens = [w if w == "tokens" else s for w, s in zip(words, singular)]
    return _ALWAYS if _matches(without_tokens) else _IF_TEXT


_REDACTED = "[redacted]"
# Value patterns that look like credentials even under an innocent key.
_VALUE_PATTERNS = [
    re.compile(r"\brzp_(live|test)_[A-Za-z0-9]{6,}"),
    re.compile(r"\bgsk_[A-Za-z0-9]{10,}"),
    re.compile(r"\b(sk|pk)-[A-Za-z0-9_-]{16,}"),
    re.compile(r"mongodb(\+srv)?://[^\s\"']+"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
    re.compile(r"\bBasic\s+[A-Za-z0-9+/=]{8,}", re.IGNORECASE),
    # JSON Web Tokens. Linear on hostile input (``\beyJ…`` took over a second on "eyJ-" * 16000,
    # a 64 KB request path, by retrying from every "eyJ" after a "-"): a match may only start
    # where a run of base64url characters starts, and the atomic group commits to the run's
    # first "eyJ" (at the start or after a "-", where ``\b`` allowed one). A later "eyJ" in the
    # same run would end at the same "." with a shorter first segment, so it could never match
    # where the first one failed.
    re.compile(
        r"(?<![A-Za-z0-9_-])(?>eyJ|[A-Za-z0-9_-]*?-eyJ)"
        r"[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]{8,}"
    ),
    # credentials embedded in any URL (smtp://user:pass@host, redis://:pass@host ...)
    re.compile(r"(?<=://)[^/\s:@\"']*:[^/\s@\"']+(?=@)"),
    # TOTP provisioning URIs carry the shared secret (otpauth://totp/...?secret=...)
    re.compile(r"\botpauth(?:-migration)?://[^\s\"'<>]+", re.IGNORECASE),
]
#: Query parameters whose value is a credential whatever the key rules say about the name
#: (``?code=`` is an OAuth/verification code in a URL, unlike an error ``code`` field).
_QUERY_SECRET_NAMES = frozenset({"code", "key", "sig", "auth"})
# ?token=...&x=1 in any URL (reset/verification links in an e-mail body, provider callbacks...).
_QUERY_PARAM = re.compile(r"([?&;])([A-Za-z0-9_.\-]{1,64})=([^&\s\"'#<>;]*)")
# name=value pairs in reprs and messages ("LoginBody(email='a@b', password='hunter2')",
# "secret=abc") and quoted "key": "value" pairs (dict reprs, JSON). A match starts only at a word
# boundary or a quote, its key is bounded and its value is scanned once: the cost stays linear
# (redact_text also runs on browser-supplied text on the event loop, see core/client_errors.py).
_ASSIGNMENT = re.compile(
    r"(?:\b(?P<key>[A-Za-z_][A-Za-z0-9_]{0,63})="
    r"|(?P<q>['\"])(?P<qkey>[A-Za-z_][\w.\-]{0,63})(?P=q)[ \t]*:[ \t]*)"
    r"(?:'(?P<sq>[^'\n]*)'|\"(?P<dq>[^\"\n]*)\"|(?P<bare>[^\s,()'\"&=;<>\[\]{}]+))"
)


def _query_param(m: re.Match[str]) -> str:
    name = m.group(2)
    if m.group(3) and (name.lower() in _QUERY_SECRET_NAMES or is_sensitive_key(name, "")):
        return f"{m.group(1)}{name}={_REDACTED}"
    return m.group(0)


def _assignment(m: re.Match[str]) -> str:
    key = m["key"] or m["qkey"]
    if m["bare"] is not None:
        bare = m["bare"]
        # "inputTokens=1200" is a counter, "resetTokens=abc" is not
        sensitive = is_sensitive_key(key, 0 if bare.isdigit() else bare)
        return m.string[m.start():m.start("bare")] + _REDACTED if sensitive else m.group(0)
    group = "sq" if m["sq"] is not None else "dq"
    quote, inner = ("'" if group == "sq" else '"'), m[group]
    head = m.string[m.start():m.start(group)]  # up to and including the opening quote
    if is_sensitive_key(key, inner):
        return f"{head}{_REDACTED}{quote}"
    # A harmless field may still hold a repr with secrets inside (quoted the other way).
    return f"{head}{_ASSIGNMENT.sub(_assignment, inner)}{quote}"


_LEVELS = {
    "trace": logging.DEBUG,
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warn": logging.WARNING,
    "warning": logging.WARNING,
    "error": logging.ERROR,
    "fatal": logging.CRITICAL,
    "critical": logging.CRITICAL,
    "silent": logging.CRITICAL + 10,
}


#: Characters scanned past ``max_chars`` before the patterns run, so that a credential which
#: starts in the kept text and ends after the cut is still recognised whole.
_REDACT_LOOKAHEAD = 4096


def redact_text(value: str, max_chars: int | None = 2000) -> str:
    """Masks credential-looking substrings (keys, bearer tokens, URIs with passwords...)."""
    # Only what can reach the output is scanned: the cost stays bounded whatever the caller
    # passes (request paths, exception messages, browser text...), on the event loop.
    scan = len(value) if max_chars is None else 2 * max_chars + _REDACT_LOOKAHEAD
    s = value[:scan]
    for pat in _VALUE_PATTERNS:
        s = pat.sub(_REDACTED, s)
    if "=" in s or ":" in s:
        s = _QUERY_PARAM.sub(_query_param, s)
        s = _ASSIGNMENT.sub(_assignment, s)
    if max_chars is not None and (len(s) > max_chars or len(value) > scan):
        return s[:max_chars] + "…"
    return s


def _mask(value: Any) -> Any:
    # A boolean (or a missing value) cannot carry a secret: "recoveryCode": true stays readable.
    return value if isinstance(value, bool) or value is None else _REDACTED


def redact(value: Any, depth: int = 0) -> Any:
    """Recursively masks sensitive keys and credential-looking strings."""
    if depth > 6:
        return "[truncated]"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key = str(k)
            out[key] = _mask(v) if is_sensitive_key(key, v) else redact(v, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact(v, depth + 1) for v in value[:50]]
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    return redact(str(value), depth + 1)


# ------------------------------------------------------------------ error tracking (Sentry)
#: Request headers an error event may keep; every other header is dropped.
_SAFE_HEADERS = frozenset({
    "accept", "accept-language", "content-type", "content-length", "user-agent", "origin",
    "x-request-id", "x-cofoundry-activity", "host",
})
_URL_QUERY = re.compile(r"[?#][^\s\"'<>]*")


def _scrub(value: Any, depth: int = 0) -> Any:
    """Like ``redact`` but keeps the structure (stack frames, contexts) instead of truncating:
    only sensitive keys and credential-looking values are masked."""
    if depth > 40:
        return "[truncated]"
    if isinstance(value, dict):
        return {
            str(k): (_mask(v) if is_sensitive_key(k, v) else _scrub(v, depth + 1))
            for k, v in value.items()
            # Frame locals are never sent (see scrub_error_event); frames keep everything else.
            if not (k == "vars" and _is_frame(value))
        }
    if isinstance(value, (list, tuple)):
        return [_scrub(v, depth + 1) for v in value]
    if isinstance(value, str):
        return redact_text(value, max_chars=8_000)
    return value


def _is_frame(value: dict[Any, Any]) -> bool:
    return any(k in value for k in ("filename", "abs_path", "lineno", "function", "module"))


def scrub_error_event(event: dict[str, Any], hint: Any = None) -> dict[str, Any]:  # noqa: ARG001
    """``before_send`` for Sentry: masks secrets while keeping stack frames usable.

    Stack frames keep their file, line, function and code context but LOSE their local variables
    (``vars``): locals hold request bodies, e-mails being sent and TOTP enrolments as repr strings
    (``LoginBody(email=..., password=...)``) whose secrets no key rule can see. ``_init_sentry``
    also asks the SDK not to collect them; this is the version-independent backstop.
    The request part keeps only the method, the URL WITHOUT its query string and a small allowlist
    of headers (cookies, bodies, query strings and environment are dropped); the user is reduced to
    its id; everything else (exception values, breadcrumbs, extra, contexts) is key- and
    pattern-redacted (including ``name=value`` / ``"key": "value"`` pairs and URL query secrets
    inside strings) without depth truncation."""
    out = _scrub({k: v for k, v in event.items() if k not in ("request", "user")})
    request = event.get("request")
    if isinstance(request, dict):
        req: dict[str, Any] = {}
        if isinstance(request.get("method"), str):
            req["method"] = request["method"]
        if isinstance(request.get("url"), str):
            req["url"] = redact_text(_URL_QUERY.sub("", request["url"]), max_chars=2_000)
        headers = request.get("headers")
        if isinstance(headers, dict):
            req["headers"] = {
                k: redact_text(_URL_QUERY.sub("", str(v)), max_chars=500)
                for k, v in headers.items() if str(k).lower() in _SAFE_HEADERS
            }
        out["request"] = req
    user = event.get("user")
    if isinstance(user, dict) and user.get("id") is not None:
        out["user"] = {"id": str(user["id"])}
    return out


def outbound_headers() -> dict[str, str]:
    """Correlation header for calls to internal services and providers (speech service, model
    service, Judge0...): the current request id, when the call happens inside a request."""
    rid = request_id_var.get()
    return {"x-request-id": rid} if rid and _SAFE_REQUEST_ID.fullmatch(rid) else {}


_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname.lower(),
            "service": SERVICE_NAME,
            "component": record.name.removeprefix("cofoundry."),
            "msg": redact(record.getMessage()),
        }
        rid = getattr(record, "request_id", None) or request_id_var.get()
        if rid:
            payload["requestId"] = rid
        uid = getattr(record, "user_id", None) or user_id_var.get()
        if uid:
            payload["userId"] = uid
        fields = getattr(record, "fields", None)
        if fields:
            payload.update(redact(fields))
        if record.exc_info:
            # Exception type and message only by default; tracebacks at debug level.
            etype, evalue, _ = record.exc_info
            payload["err"] = {
                "type": getattr(etype, "__name__", str(etype)),
                "message": redact(str(evalue))[:500],
            }
            if record.levelno >= logging.ERROR:
                payload["err"]["stack"] = redact(self.formatException(record.exc_info))[-4000:]
        return json.dumps(payload, ensure_ascii=False, default=str)


class ConsoleFormatter(JsonFormatter):
    """Readable single-line output for development (still redacted)."""

    def format(self, record: logging.LogRecord) -> str:
        data = json.loads(super().format(record))
        head = f"{data.pop('time')[11:23]} {data.pop('level').upper():<5} [{data.pop('component')}]"
        data.pop("service", None)
        msg = data.pop("msg")
        extra = " ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in data.items())
        return f"{head} {msg}" + (f"  {extra}" if extra else "")


class StructuredLogger(logging.LoggerAdapter):
    """``log.info("msg", key=value)`` puts the keyword arguments in the JSON record."""

    def process(self, msg: Any, kwargs: Any) -> tuple[Any, Any]:
        std = {k: kwargs.pop(k) for k in ("exc_info", "stack_info", "stacklevel") if k in kwargs}
        fields = {**(self.extra or {}), **kwargs}
        return msg, {**std, "extra": {"fields": fields}}

    def bind(self, **fields: Any) -> StructuredLogger:
        return StructuredLogger(self.logger, {**(self.extra or {}), **fields})


def get_logger(component: str, **fields: Any) -> StructuredLogger:
    return StructuredLogger(logging.getLogger(f"cofoundry.{component}"), fields)


_HANDLER_MARK = "_cofoundry_handler"


def configure_logging(level: str, fmt: str = "json", log_file: str | None = None) -> None:
    """One pipeline for every logger: JSON (or console) lines on stdout, JSON in ``LOG_FILE``.

    The handlers sit on the ROOT logger, so besides ``cofoundry.*`` (at ``level``) the records of
    third-party loggers reach the collector in the same format: uvicorn's server errors and
    lifecycle lines, the MongoDB driver, asyncio's "Task exception was never retrieved"... Those
    are kept at WARNING and above (uvicorn: INFO and above).
    """
    app_level = _LEVELS.get(level.lower(), logging.INFO)
    formatter: logging.Formatter = JsonFormatter() if fmt == "json" else ConsoleFormatter()
    handlers: list[logging.Handler] = []
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    handlers.append(stream)
    if log_file:
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setFormatter(JsonFormatter())
        handlers.append(fh)

    root = logging.getLogger()
    app = logging.getLogger("cofoundry")
    for logger in (root, app):  # replace only what an earlier call installed
        for old in [h for h in logger.handlers if getattr(h, _HANDLER_MARK, False)]:
            logger.removeHandler(old)
            old.close()
    for h in handlers:
        setattr(h, _HANDLER_MARK, True)
        h.setLevel(app_level)
        root.addHandler(h)
    root.setLevel(max(app_level, logging.WARNING))
    app.setLevel(app_level)
    app.propagate = True
    logging.getLogger("uvicorn").setLevel(max(app_level, logging.INFO))
    # Uvicorn's access log would duplicate ours and print query strings: keep only its errors.
    logging.getLogger("uvicorn.access").disabled = True
