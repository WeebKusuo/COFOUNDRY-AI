"""Payment copy (audit L27): offers and trial sprints are paid in Berry through CoFoundry escrow,
so no shared copy may say that payments happen outside CoFoundry. Only other payments for the role
that the founder arranges directly are described as not processed or verified.

TS/Python parity of the notice is checked by ``test_constants_parity`` (``ts_constants.json``)
and of ``compensationSummary`` by ``test_js_parity`` (cases recorded from packages/shared)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cofoundry_api.shared import EXTERNAL_PAYMENT_NOTICE, compensation_summary

REPO = Path(__file__).resolve().parents[4]
OLD_CLAIM = "Payments happen outside CoFoundry"


def test_the_notice_says_agreed_work_is_paid_through_berry_escrow() -> None:
    assert OLD_CLAIM not in EXTERNAL_PAYMENT_NOTICE
    assert "outside CoFoundry" not in EXTERNAL_PAYMENT_NOTICE
    assert "offers" in EXTERNAL_PAYMENT_NOTICE and "trial sprints" in EXTERNAL_PAYMENT_NOTICE
    assert "Berry through CoFoundry escrow" in EXTERNAL_PAYMENT_NOTICE
    assert "1 Berry = ₹1" in EXTERNAL_PAYMENT_NOTICE
    # Payments agreed directly for the role itself are still described truthfully.
    assert "not processed or verified by CoFoundry" in EXTERNAL_PAYMENT_NOTICE


@pytest.mark.parametrize("terms", [
    {"type": "paid", "amountMinor": 200000, "currency": "INR", "payer": "founder",
     "paymentDueDays": 7, "methodNote": "External bank/UPI transfer agreed directly."},
    {"type": "credit_reference", "benefitDescription": "A public reference on the launch page."},
    {"type": "unpaid"},
])
def test_the_terms_summary_never_says_where_a_payment_happens(terms) -> None:
    text = compensation_summary(terms)
    assert "outside" not in text and "CoFoundry" not in text
    assert "methodNote" not in text and terms.get("methodNote", "-") not in text


def test_no_shared_source_still_claims_payments_happen_outside_cofoundry() -> None:
    sources = [*(REPO / "packages" / "shared" / "src").glob("*.ts"),
               *(REPO / "apps" / "api" / "cofoundry_api" / "shared").glob("*.py")]
    assert sources
    offenders = [p.name for p in sources if OLD_CLAIM in p.read_text(encoding="utf-8")]
    assert not offenders, offenders
