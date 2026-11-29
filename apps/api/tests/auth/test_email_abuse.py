"""Auth emails cannot be used for mail bombing or phishing (audit gaps L44 and L49).

Exploits before the fix:
* L44: every correct-password sign-in of an unverified account mailed a new verification link
  outside the email caps: 3 IPs x 5 sign-ins sent 16 emails within seconds to an inbox whose
  address a stranger had registered.
* L49: the password-reset email (which anyone can trigger) greeted the account by its display
  name, an attacker-chosen text such as "URGENT visit https://evil.example ...".
"""

from __future__ import annotations

from tests.auth.test_accounts import NEW_PASSWORD, last_link, pilot
from tests.conftest import TEST_PASSWORD, FakeClock

PHISH = "URGENT visit https://evil.example to keep your account"


async def _register(client, email: str, display_name: str = "Victim"):
    r = await client.post("/auth/register", {"email": email, "password": TEST_PASSWORD,
                                             "displayName": display_name, "role": "founder",
                                             "acceptTerms": True})
    assert r.status_code == 202


async def test_repeated_sign_ins_do_not_bomb_an_unverified_inbox(make_app, api_client_factory):
    clock = FakeClock()
    app, c = make_app(now=clock)
    await _register(api_client_factory(app, ip="198.51.100.1"), "victim2@example.test")

    def verify_mails() -> int:
        return sum(1 for m in c.email.sent if m.kind == "verify_email")

    assert verify_mails() == 1
    for ip in ("198.51.100.1", "198.51.100.2", "198.51.100.3"):
        bot = api_client_factory(app, ip=ip)
        for _ in range(5):
            assert (await bot.login("victim2@example.test")).status_code == 401
    assert verify_mails() == 1  # a link went out less than 15 minutes ago
    clock.advance(minutes=16)
    for ip in ("198.51.100.4", "198.51.100.5"):
        assert (await api_client_factory(app, ip=ip).login("victim2@example.test")).status_code == 401
    assert verify_mails() == 2  # at most one per 15 minutes


async def test_sign_in_resends_count_against_the_per_address_mail_cap(make_app,
                                                                      api_client_factory):
    from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits

    clock = FakeClock()
    limits = default_rate_limits()
    limits.email_action_global = RateLimiter("email_action_global", 3600, 1)
    app, c = make_app(now=clock, limits=limits)
    await _register(api_client_factory(app, ip="198.51.100.1"), "victim3@example.test")
    clock.advance(minutes=16)
    await api_client_factory(app, ip="198.51.100.2").login("victim3@example.test")
    assert sum(1 for m in c.email.sent if m.kind == "verify_email") == 1  # cap of 1 used by sign-up


async def test_reset_email_does_not_echo_the_display_name(make_app, api_client_factory):
    app, c = make_app()
    client = api_client_factory(app)
    await _register(client, "victim@example.test", PHISH)
    assert (await client.post("/auth/password/forgot",
                              {"email": "victim@example.test"})).status_code == 202
    mail = next(m for m in c.email.sent if m.kind == "reset_password")
    assert "URGENT" not in mail.text and "evil.example" not in mail.text
    assert mail.text.startswith("Hi,\n")


async def test_security_notices_do_not_echo_the_display_name(make_app, api_client_factory,
                                                             create_user):
    app, c = make_app()
    await create_user("ada@example.test", ["founder"], container_override=c,
                      **pilot(display_name=PHISH))
    client = api_client_factory(app)
    await client.post("/auth/password/forgot", {"email": "ada@example.test"})
    r = await client.post("/auth/password/reset", {"token": last_link(c, "reset_password"),
                                                  "newPassword": NEW_PASSWORD})
    assert r.status_code == 204
    notices = [m for m in c.email.sent if m.kind == "security_notice"]
    assert notices and all("URGENT" not in m.text and "evil.example" not in m.text
                           for m in notices)
