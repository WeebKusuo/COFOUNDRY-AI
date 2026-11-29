"""SMTP transport security (audit L50): implicit TLS (SMTP_SSL) and STARTTLS, both verified,
never a plaintext fallback."""

from __future__ import annotations

import smtplib
import ssl
import tempfile
from pathlib import Path

from cofoundry_api.config import EmailConfig
from cofoundry_api.core.email import EmailSender, OutgoingEmail

MAIL = OutgoingEmail(to="ada@example.test", subject="Reset your password", text="link", kind="reset")


def config(*, ssl_on: bool, starttls: bool) -> EmailConfig:
    return EmailConfig(
        provider="smtp", sender="CoFoundry <no-reply@example.test>",
        outbox_dir=Path(tempfile.mkdtemp()), smtp_host="smtp.example.test",
        smtp_port=465 if ssl_on else 587, smtp_username="mailer", smtp_password="smtp-pass-123",
        smtp_starttls=starttls, smtp_ssl=ssl_on,
    )


def verified(context) -> bool:
    return (isinstance(context, ssl.SSLContext) and context.verify_mode == ssl.CERT_REQUIRED
            and context.check_hostname)


class FakeSMTP:
    created: list[FakeSMTP] = []
    offers_starttls = True

    def __init__(self, host, port, timeout=None, context=None):
        self.calls: list[tuple] = [("connect", type(self).__name__, host, port,
                                    context is not None and verified(context))]
        FakeSMTP.created.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.calls.append(("quit",))

    def starttls(self, context=None):
        if not self.offers_starttls:
            raise smtplib.SMTPNotSupportedError("STARTTLS extension not supported by server.")
        self.calls.append(("starttls", verified(context)))

    def login(self, user, password):
        self.calls.append(("login", user))

    def send_message(self, msg):
        self.calls.append(("send", msg["To"]))


class FakeSMTPSSL(FakeSMTP):
    pass


class NoStartTls(FakeSMTP):
    offers_starttls = False


def sender(cfg: EmailConfig, plain=FakeSMTP, implicit=FakeSMTPSSL) -> EmailSender:
    FakeSMTP.created.clear()
    return EmailSender(cfg, smtp_class=plain, smtp_ssl_class=implicit)


async def test_smtp_ssl_uses_implicit_tls_with_a_verified_context():
    s = sender(config(ssl_on=True, starttls=False))
    assert await s.send(MAIL) is True
    (client,) = FakeSMTP.created
    assert client.calls == [("connect", "FakeSMTPSSL", "smtp.example.test", 465, True),
                            ("login", "mailer"), ("send", "ada@example.test"), ("quit",)]


async def test_starttls_upgrades_before_credentials_are_sent():
    s = sender(config(ssl_on=False, starttls=True))
    assert await s.send(MAIL) is True
    (client,) = FakeSMTP.created
    assert client.calls == [("connect", "FakeSMTP", "smtp.example.test", 587, False),
                            ("starttls", True), ("login", "mailer"),
                            ("send", "ada@example.test"), ("quit",)]


async def test_a_server_without_starttls_gets_neither_credentials_nor_the_message():
    s = sender(config(ssl_on=False, starttls=True), plain=NoStartTls)
    assert await s.send(MAIL) is False
    (client,) = FakeSMTP.created
    assert ("login", "mailer") not in client.calls
    assert not any(c[0] == "send" for c in client.calls)
