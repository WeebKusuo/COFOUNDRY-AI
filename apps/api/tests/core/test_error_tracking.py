"""Error tracking (audit L14): Sentry events keep usable stack frames while secrets are masked,
and periodic/background failures are logged at ERROR, counted and reported."""

from __future__ import annotations

import asyncio
import copy

from cofoundry_api.container import PeriodicJob
from cofoundry_api.core.logs import scrub_error_event
from cofoundry_api.main import loop_exception_handler
from tests.core.logcapture import capture_logs


def sentry_event() -> dict:
    frame = {
        "filename": "cofoundry_api/payments/service.py", "lineno": 240, "function": "confirm",
        "module": "cofoundry_api.payments.service", "in_app": True,
        "vars": {"order_id": "64b7f0a1c2d3e4f5a6b7c8d9", "password": "hunter2-hunter2",
                 "headers": {"Authorization": "Bearer abc.def.ghi"},
                 "nested": {"a": {"b": {"c": {"d": {"e": {"f": {"key_secret": "s3cr3t"}}}}}}}},
    }
    return {
        "event_id": "a" * 32,
        "level": "error",
        "exception": {"values": [{
            "type": "RuntimeError", "value": "gateway said rzp_live_ABCDEFGHIJ1234 is invalid",
            "stacktrace": {"frames": [copy.deepcopy(frame) for _ in range(3)]},
        }]},
        "request": {
            "method": "POST", "url": "https://app.example.com/api/v1/auth/password/reset?token=t0k3n",
            "query_string": "token=t0k3n", "data": {"newPassword": "pw-pw-pw-pw-pw"},
            "cookies": {"__Host-cofoundry": "session-token"},
            "headers": {"Cookie": "__Host-cofoundry=session-token", "X-CSRF-Token": "csrf-1",
                        "User-Agent": "Mozilla/5.0", "Referer": "https://app.example.com/r?token=t"},
            "env": {"REMOTE_ADDR": "203.0.113.9"},
        },
        "user": {"id": "64b7f0a1c2d3e4f5a6b7c8d9", "email": "ada@example.test",
                 "ip_address": "203.0.113.9"},
        "breadcrumbs": {"values": [{"category": "http", "message": "Authorization: Bearer zzz.yyy",
                                    "data": {"otpCode": "123456", "status": 200}}]},
        "extra": {"apiKey": "sk-abcdefghijklmnopqrstuvwxyz", "orderId": "o-1"},
        "contexts": {"runtime": {"name": "CPython", "version": "3.14"}},
    }


def test_scrubbed_events_keep_their_stack_frames():
    out = scrub_error_event(sentry_event(), {})
    frames = out["exception"]["values"][0]["stacktrace"]["frames"]
    assert len(frames) == 3
    for f in frames:
        # before the fix redact() turned every one of these into "[truncated]"
        assert f["filename"] == "cofoundry_api/payments/service.py"
        assert f["lineno"] == 240 and f["function"] == "confirm" and f["in_app"] is True
        assert f["module"] == "cofoundry_api.payments.service"
        assert "vars" not in f  # frame locals are never sent (audit L14, second review)
    assert out["contexts"]["runtime"] == {"name": "CPython", "version": "3.14"}
    assert out["extra"]["orderId"] == "o-1"


def test_scrubbed_events_carry_no_secrets_or_personal_data():
    out = scrub_error_event(sentry_event(), {})
    text = str(out)
    for secret in ("hunter2", "abc.def.ghi", "s3cr3t", "rzp_live_ABCDEFGHIJ1234", "t0k3n",
                   "pw-pw-pw", "session-token", "csrf-1", "ada@example.test", "203.0.113.9",
                   "zzz.yyy", "123456", "sk-abcdefghijklmnopqrstuvwxyz"):
        assert secret not in text, secret
    req = out["request"]
    assert req == {"method": "POST", "url": "https://app.example.com/api/v1/auth/password/reset",
                   "headers": {"User-Agent": "Mozilla/5.0"}}
    assert out["user"] == {"id": "64b7f0a1c2d3e4f5a6b7c8d9"}
    assert out["breadcrumbs"]["values"][0]["data"]["status"] == 200


class FakeSentry:
    def __init__(self):
        self.captured: list[BaseException | None] = []

    def capture_exception(self, exc=None):
        self.captured.append(exc)


async def test_failing_periodic_jobs_are_logged_at_error_counted_and_reported(app_ctx):
    _, c = app_ctx
    c._sentry = FakeSentry()

    async def broken():
        raise RuntimeError("sweeper exploded")

    with capture_logs("cofoundry.container") as logs:
        await c.run_job_once(PeriodicJob("payments.reconcile", 60, broken))
        await c.run_job_once(PeriodicJob("payments.reconcile", 60, broken))
    line = logs.records[0]
    assert line["level"] == "error" and line["job"] == "payments.reconcile"
    assert line["err"]["type"] == "RuntimeError" and "sweeper exploded" in line["err"]["stack"]
    assert c.metrics.job_failures["payments.reconcile"] == 2
    assert 'cofoundry_job_failures_total{job="payments.reconcile"} 2' in c.metrics.render()
    assert [str(e) for e in c._sentry.captured] == ["sweeper exploded", "sweeper exploded"]


async def test_report_job_failure_is_usable_by_workers(app_ctx):
    _, c = app_ctx
    c._sentry = FakeSentry()
    try:
        raise ValueError("evaluation crashed")
    except ValueError as exc:
        with capture_logs("cofoundry.container") as logs:
            c.report_job_failure("interviews.evaluation", exc)
    assert logs.records[0]["level"] == "error"
    assert c.metrics.job_failures["interviews.evaluation"] == 1
    assert isinstance(c._sentry.captured[0], ValueError)


async def test_exceptions_nobody_awaited_are_reported(app_ctx):
    _, c = app_ctx
    c._sentry = FakeSentry()
    handler = loop_exception_handler(c)

    async def crash():
        raise KeyError("lost")

    task = asyncio.get_running_loop().create_task(crash(), name="email:send")
    await asyncio.gather(task, return_exceptions=True)
    with capture_logs("cofoundry.container", "cofoundry.app") as logs:
        handler(asyncio.get_running_loop(), {"message": "Task exception was never retrieved",
                                             "exception": task.exception(), "task": task})
        handler(asyncio.get_running_loop(), {"message": "socket.send() raised exception."})
    assert [r["level"] for r in logs.records] == ["error", "error"]
    assert c.metrics.job_failures["email:send"] == 1
    assert c.metrics.job_failures["asyncio"] == 1
    assert isinstance(c._sentry.captured[0], KeyError)


def _secret_bearing_values() -> dict[str, str]:
    """What a crashing sign-in, reset e-mail or TOTP enrolment really holds: repr strings of the
    request body and of the outgoing e-mail, and the provisioning URI."""
    from cofoundry_api.auth.routes import LoginBody
    from cofoundry_api.core.email import OutgoingEmail

    return {
        "body": repr(LoginBody(email="ada@example.test", password="hunter2-hunter2")),
        "mail": repr(OutgoingEmail(
            to="ada@example.test", subject="Reset your password",
            text="Open https://app.example.com/reset-password?token=Zk3mQ9xLp2Rt to continue",
            kind="password_reset")),
        "enrolment": "{'otpauthUri': 'otpauth://totp/CoFoundry:ada?secret=JBSWY3DPEHPK3PXP"
                     "&issuer=CoFoundry', 'qr': 'png'}",
        "kwargs": "ResetBody(token='rst-tok-981', new_password='n3w-pa55-word')",
        "json": '{"password": "js0n-pw", "inputTokens": 1200}',
    }


_LEAKED = ("hunter2-hunter2", "Zk3mQ9xLp2Rt", "JBSWY3DPEHPK3PXP", "rst-tok-981", "n3w-pa55-word",
           "js0n-pw")


def test_frame_locals_with_secrets_in_reprs_are_never_sent():
    event = sentry_event()
    for frame in event["exception"]["values"][0]["stacktrace"]["frames"]:
        frame["vars"] = _secret_bearing_values()
    event["threads"] = {"values": [{"stacktrace": {"frames": [
        {"filename": "x.py", "lineno": 1, "function": "f", "vars": _secret_bearing_values()}]}}]}
    text = str(scrub_error_event(event, {}))
    for secret in _LEAKED:
        # before the fix the frame variables were sent with every one of these in clear
        assert secret not in text, secret
    frame = scrub_error_event(event, {})["threads"]["values"][0]["stacktrace"]["frames"][0]
    assert frame == {"filename": "x.py", "lineno": 1, "function": "f"}


def test_secrets_inside_repr_strings_are_masked_anywhere_in_an_event():
    event = sentry_event()
    event["extra"] = _secret_bearing_values()
    event["exception"]["values"][0]["value"] = "send failed: " + _secret_bearing_values()["mail"]
    out = scrub_error_event(event, {})
    text = str(out)
    for secret in _LEAKED:
        assert secret not in text, secret
    # the rest of each value stays readable
    assert "LoginBody(email='ada@example.test', password='[redacted]')" == out["extra"]["body"]
    assert "reset-password?token=[redacted] to continue" in out["extra"]["mail"]
    assert "subject='Reset your password'" in out["extra"]["mail"]
    assert '"inputTokens": 1200' in out["extra"]["json"]


def test_sentry_is_initialised_without_frame_locals(monkeypatch):
    import sys
    import types

    from cofoundry_api.main import _init_sentry, sentry_no_frame_locals

    calls: list[dict] = []
    fake = types.ModuleType("sentry_sdk")
    fake.consts = types.SimpleNamespace(  # type: ignore[attr-defined]
        DEFAULT_OPTIONS={"dsn": None, "include_local_variables": True})
    fake.init = lambda **kw: calls.append(kw)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentry_sdk", fake)
    container = types.SimpleNamespace(
        settings=types.SimpleNamespace(sentry_dsn="https://k@o1.ingest.example/1", env="test"),
        _sentry=None)
    _init_sentry(container)  # type: ignore[arg-type]
    assert calls and calls[0]["include_local_variables"] is False
    assert calls[0]["send_default_pii"] is False
    assert calls[0]["before_send"] is scrub_error_event
    # an SDK that renamed the option gets the new spelling (unknown options make init fail)
    renamed = types.SimpleNamespace(consts=types.SimpleNamespace(
        DEFAULT_OPTIONS={"data_collection": None}))
    assert sentry_no_frame_locals(renamed) == {
        "data_collection": {"stack_frame_variables": False}}
