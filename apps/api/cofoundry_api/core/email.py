"""Transactional email (verification, password reset, security notices).

* ``console`` (development default): each message is written as an ``.eml`` file to
  ``EMAIL_OUTBOX_DIR`` (git-ignored ``apps/api/var/outbox``). Links carry single-use tokens, so
  they are NEVER written to the log — only the file name is.
* ``smtp``: sent off the event loop over TLS — STARTTLS (``SMTP_STARTTLS``, usually port 587) or
  implicit TLS (``SMTP_SSL``, SMTPS, usually port 465) — with certificate and host name
  verification; a server that does not offer STARTTLS is an error, never a plaintext fallback.
  Production refuses SMTP without TLS (config).
* ``memory``: kept in a list for tests.

Sending failures are logged and swallowed: a flaky mail server must not reveal whether an
account exists (the HTTP answer is the same either way).
"""

from __future__ import annotations

import asyncio
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path
from typing import Any

from ..config import EmailConfig
from .logs import get_logger
from .models import utcnow

log = get_logger("email")


@dataclass
class OutgoingEmail:
    to: str
    subject: str
    text: str
    kind: str


@dataclass
class EmailSender:
    config: EmailConfig
    sent: list[OutgoingEmail] = field(default_factory=list)
    _pending: set = field(default_factory=set)
    #: SMTP client classes (replaced by fakes in tests).
    smtp_class: Any = field(default=smtplib.SMTP, repr=False)
    smtp_ssl_class: Any = field(default=smtplib.SMTP_SSL, repr=False)

    def dispatch(self, mail: OutgoingEmail) -> None:
        """Sends in the background so the HTTP answer time never depends on whether a message
        was sent (no account-enumeration timing oracle). The memory provider (tests) records
        synchronously so assertions stay deterministic."""
        if self.config.provider == "memory":
            self.sent.append(mail)
            return
        task = asyncio.get_running_loop().create_task(self.send(mail))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def drain(self) -> None:
        """Waits for queued messages (shutdown, tests)."""
        while self._pending:
            tasks = list(self._pending)
            await asyncio.gather(*tasks, return_exceptions=True)
            # gather() completes without yielding when every task is already done, and the
            # done callbacks that remove them from _pending run only once the loop gets
            # control: drop the finished tasks here, or this loop would spin forever.
            self._pending.difference_update(tasks)

    def _build(self, mail: OutgoingEmail) -> EmailMessage:
        msg = EmailMessage()
        msg["From"] = self.config.sender
        msg["To"] = mail.to
        msg["Subject"] = mail.subject
        msg["Message-ID"] = make_msgid(domain="cofoundry.local")
        msg.set_content(mail.text)
        return msg

    def _smtp_send(self, msg: EmailMessage) -> None:
        c = self.config
        assert c.smtp_host
        # Verifies the certificate chain and the host name (never an unverified context).
        context = ssl.create_default_context()
        if c.smtp_ssl:
            client = self.smtp_ssl_class(c.smtp_host, c.smtp_port, timeout=20, context=context)
        else:
            client = self.smtp_class(c.smtp_host, c.smtp_port, timeout=20)
        with client as smtp:
            if c.smtp_starttls and not c.smtp_ssl:
                # Raises SMTPNotSupportedError when the server does not offer STARTTLS: the
                # credentials and the message are never sent in the clear.
                smtp.starttls(context=context)
            if c.smtp_username and c.smtp_password:
                smtp.login(c.smtp_username, c.smtp_password)
            smtp.send_message(msg)

    def _write_outbox(self, msg: EmailMessage, kind: str) -> Path:
        out = self.config.outbox_dir
        out.mkdir(parents=True, exist_ok=True)
        name = f"{utcnow().strftime('%Y%m%dT%H%M%S%f')}-{kind}.eml"
        path = out / name
        path.write_bytes(bytes(msg))
        return path

    async def send(self, mail: OutgoingEmail) -> bool:
        try:
            if self.config.provider == "memory":
                self.sent.append(mail)
            elif self.config.provider == "console":
                path = await asyncio.to_thread(self._write_outbox, self._build(mail), mail.kind)
                log.info("email written to outbox", kind=mail.kind, file=path.name)
            else:
                await asyncio.to_thread(self._smtp_send, self._build(mail))
                log.info("email sent", kind=mail.kind)
            return True
        except Exception:  # noqa: BLE001
            log.error("email delivery failed", kind=mail.kind, exc_info=True)
            return False
