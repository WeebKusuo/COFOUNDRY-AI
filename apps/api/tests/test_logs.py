"""Structured logging: redaction (ports apps/server/test/logger.test.ts; audits L10, L15) and one
JSON pipeline for third-party loggers (audit L16). Assertions are made on the JSON lines the
formatter writes, field values included."""

from __future__ import annotations

import json
import logging
import os
import time

import pytest

from cofoundry_api.core.logs import (
    configure_logging,
    get_logger,
    is_sensitive_key,
    key_words,
    redact,
    redact_text,
)
from tests.core.logcapture import capture_logs

TOKEN = "Zk3mQ9vT2xR7pL1nB8cW4yH6dJ0sF5gA"


def test_redacts_cookies_csrf_tokens_passwords_and_api_keys():
    """Port of the Express logger test."""
    log = get_logger("test")
    with capture_logs("cofoundry.test") as logs:
        log.info("request", req={"headers": {"cookie": "sid=abc", "x-csrf-token": "tok",
                                              "authorization": "Bearer z"}},
                 user={"password": "pw123456789012"}, llm={"apiKey": "sk-live"})
    out = logs.text
    for secret in ("sid=abc", '"tok"', "Bearer z", "pw123456789012", "sk-live"):
        assert secret not in out
    assert "[redacted]" in out


@pytest.mark.parametrize("key", [
    "password", "newPassword", "password_hash", "smtpPassword", "token", "verifyToken",
    "resetToken", "meta_token", "csrfToken", "X-CSRF-Token", "refresh_token", "secret",
    "keySecret", "RAZORPAY_KEY_SECRET", "webhookSecret", "otp", "otpCode", "totp_code",
    "totpCode", "mfaCode", "recoveryCode", "verificationCode", "apiKey", "api_key", "API_KEY",
    "privateKey", "Idempotency-Key", "authorization", "cookie", "Set-Cookie", "signature",
    "razorpay_signature", "accountNumber", "account_number", "bankAccount", "fund_account",
    "cardNumber", "cvv", "ifsc", "vpa", "upiId", "mongodbUri", "smtp.password",
    # plurals (audit L15, second review): recoveryCodes is the real wire field
    "recoveryCodes", "recovery_codes", "backupCodes", "passwords", "newPasswords", "apiKeys",
    "privateKeys", "secretKeys", "otpCodes", "cardNumbers",
])
def test_sensitive_keys_in_any_naming_convention(key):
    assert is_sensitive_key(key), key_words(key)


@pytest.mark.parametrize("key", [
    "code", "errorCode", "issueCodes", "statusCode", "returncode", "inputTokens", "outputTokens",
    "accountMode", "keyHash", "orderId", "event", "kind", "route", "ipKey", "requestId",
])
def test_ordinary_keys_stay_readable(key):
    assert not is_sensitive_key(key), key_words(key)


def test_error_codes_survive_and_one_time_codes_do_not():
    log = get_logger("test")
    with capture_logs("cofoundry.test") as logs:
        log.error("request failed", errorCode="UPSTREAM_FAILED")
        log.warning("evaluation rescheduled", code="CAPACITY_LIMIT")
        log.info("mfa", otpCode="123456", totp_code="654321", recoveryCode=True)
    a, b, c = logs.records
    assert a["errorCode"] == "UPSTREAM_FAILED" and b["code"] == "CAPACITY_LIMIT"
    assert c["otpCode"] == "[redacted]" and c["totp_code"] == "[redacted]"
    assert c["recoveryCode"] is True  # a flag carries no secret
    assert "123456" not in logs.text and "654321" not in logs.text


def test_tokens_passwords_and_account_numbers_are_masked_as_fields_values_and_errors():
    log = get_logger("test")
    with capture_logs("cofoundry.test") as logs:
        log.info("link issued", verifyToken=TOKEN, meta_token="T2", password_hash="$argon2id$x")
        log.info("payout", details={"accountNumber": "123456789012", "ifsc": "HDFC0001234"})
        log.info("upstream", detail="key rzp_live_ABCDEFGH1234 and mongodb://u:p@h/db and "
                                    "Authorization: Bearer eyJabcdefghij.klmnopqrst.uvwxyz12345")
        try:
            raise RuntimeError("smtp://mailer:hunter2hunter2@smtp.example.test refused the login")
        except RuntimeError:
            log.error("send failed", exc_info=True)
    text = logs.text
    for secret in (TOKEN, '"T2"', "$argon2id$x", "123456789012", "HDFC0001234",
                   "rzp_live_ABCDEFGH1234", "mongodb://u:p@h", "eyJabcdefghij", "hunter2hunter2"):
        assert secret not in text, secret
    # exception messages and stacks go through the value patterns too
    err = logs.records[-1]["err"]
    assert err["message"] == "smtp://[redacted]@smtp.example.test refused the login"
    assert "hunter2hunter2" not in err["stack"]


def test_audit_metadata_keys_are_judged_by_their_own_name():
    from cofoundry_api.core.logs import redact as redact_fn

    meta = {"token": "T3", "amount": 400, "recoveryCode": False}
    logged = {f"meta_{k}": v for k, v in redact_fn(meta).items()}
    assert logged == {"meta_token": "[redacted]", "meta_amount": 400, "meta_recoveryCode": False}
    # and the formatter catches a prefixed key on its own
    assert redact({"meta_token": "T4"}) == {"meta_token": "[redacted]"}


@pytest.fixture
def restore_logging():
    yield
    configure_logging(os.environ.get("TEST_LOG_LEVEL", "silent"), "console")


def test_uvicorn_pymongo_and_asyncio_records_come_out_as_json(capsys, tmp_path, restore_logging):
    log_file = tmp_path / "api.log"
    configure_logging("info", "json", str(log_file))
    logging.getLogger("uvicorn.error").warning("Invalid HTTP request received.")
    logging.getLogger("uvicorn.error").info("Uvicorn running on http://0.0.0.0:5000")
    logging.getLogger("pymongo.serverSelection").warning("server selection slow")
    logging.getLogger("pymongo.command").info("command started")  # below WARNING: dropped
    logging.getLogger("asyncio").error("Task exception was never retrieved")
    logging.getLogger("uvicorn.access").info('127.0.0.1 - "GET /x?token=1" 200')  # disabled
    get_logger("http").info("request completed", statusCode=200)
    for h in logging.getLogger().handlers:
        h.flush()
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    by_component = {line["component"]: line for line in lines}
    expected = {"uvicorn.error", "pymongo.serverSelection", "asyncio", "http"}
    assert expected <= set(by_component)
    assert "pymongo.command" not in by_component and "uvicorn.access" not in by_component
    assert by_component["asyncio"]["level"] == "error"
    assert by_component["pymongo.serverSelection"]["msg"] == "server selection slow"
    assert all(line["service"] == "cofoundry-api" and "time" in line for line in lines)
    assert [ln["msg"] for ln in lines if ln["component"] == "uvicorn.error"] == [
        "Invalid HTTP request received.", "Uvicorn running on http://0.0.0.0:5000"]
    file_lines = [json.loads(x) for x in log_file.read_text("utf-8").splitlines()]
    assert expected <= {x["component"] for x in file_lines}
    assert "token=1" not in log_file.read_text("utf-8")


def test_configuring_twice_does_not_duplicate_lines(capsys, restore_logging):
    configure_logging("info", "json")
    configure_logging("info", "json")
    logging.getLogger("uvicorn.error").warning("once")
    out = [line for line in capsys.readouterr().out.splitlines() if '"once"' in line]
    assert len(out) == 1


def test_plural_keys_are_masked_but_token_counters_stay_readable():
    out = redact({"data": {
        "recoveryCodes": ["k3j4-h5g6-f7d8", "a1b2-c3d4-e5f6"], "recovery_codes": ["x9y8-z7w6"],
        "resetTokens": ["rt-1", "rt-2"], "accessTokens": "at-1",
        "inputTokens": 1200, "outputTokens": 345, "tokens": {"input": 3, "output": 4},
        "issueCodes": ["E_SHORT"],
    }})["data"]
    assert out["recoveryCodes"] == "[redacted]" and out["recovery_codes"] == "[redacted]"
    assert out["resetTokens"] == "[redacted]" and out["accessTokens"] == "[redacted]"
    assert out["inputTokens"] == 1200 and out["outputTokens"] == 345
    assert out["tokens"] == {"input": 3, "output": 4}
    assert out["issueCodes"] == ["E_SHORT"]


def test_recovery_codes_never_reach_the_log_lines():
    log = get_logger("test")
    with capture_logs("cofoundry.test") as logs:
        log.info("codes issued", recoveryCodes=["k3j4-h5g6-f7d8"], meta={"backup_codes": ["q-1"]},
                 inputTokens=99)
    assert "k3j4-h5g6-f7d8" not in logs.text and "q-1" not in logs.text
    assert logs.records[0]["inputTokens"] == 99


def test_secrets_in_reprs_query_strings_and_otpauth_uris_are_masked():
    text = redact_text(
        "LoginBody(email='ada@example.test', password='hunter2-hunter2') "
        "link=https://app.example.com/reset-password?token=Zk3mQ9xLp2Rt&next=%2Fhome "
        "uri otpauth://totp/CoFoundry:ada?secret=JBSWY3DPEHPK3PXP&issuer=CoFoundry "
        "{'apiKey': 'k-123', \"code\": \"VALIDATION\"} cb?code=oa-55&state=s1 tokens=1200")
    for secret in ("hunter2-hunter2", "Zk3mQ9xLp2Rt", "JBSWY3DPEHPK3PXP", "k-123", "oa-55"):
        assert secret not in text, secret
    for kept in ("email='ada@example.test'", "next=%2Fhome", '"code": "VALIDATION"', "state=s1",
                 "tokens=1200"):
        assert kept in text, kept


JWT = ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
       "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U")


def _best_of_three(fn) -> float:
    best = float("inf")
    for _ in range(3):
        started = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize("unit", ["eyJ-", "-eyJ", "eyJa-"])
def test_hostile_token_runs_are_redacted_in_linear_time(unit):
    """Audit S3: the JWT pattern retried from every "eyJ" after a "-" and backtracked the whole
    run each time: "eyJ-" * 16000 (a 64 KB request path, which the access line logs) took over a
    second of event-loop time per request. Linear now, and only the kept text is scanned."""
    hostile = "/" + unit * (64_000 // len(unit))
    assert _best_of_three(lambda: redact_text(hostile, max_chars=None)) < 0.25
    assert _best_of_three(lambda: redact_text(hostile)) < 0.1


def test_json_web_tokens_are_still_masked_where_a_word_boundary_allowed_them():
    for text in (JWT, f"/reset/{JWT}/next", f"session-{JWT}", f"eyJaaaaaaaa-{JWT}",
                 f"auth {JWT[:-4]}", "x " * 900 + JWT):
        assert "dozjgNryP4J3" not in redact_text(text), text
    # a token glued to a word was never one (same as the ``\b`` rule before)
    assert redact_text("eyJshort.a.b") == "eyJshort.a.b"


def test_text_cut_before_redaction_is_always_marked_as_cut():
    # 200 tokens of which only the first ~84 are scanned: what is kept still says it is partial.
    out = redact_text((" " + JWT) * 200)
    assert "dozjgNryP4J3" not in out and out.endswith("…")
    assert redact_text("short") == "short"
