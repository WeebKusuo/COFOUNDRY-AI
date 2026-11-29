"""Offer emails: the person who has to act next (or whose Berry moved) hears about it outside
the Offers page, so offers do not expire unseen.

Messages carry only the offer title, amounts, dates and a link to the offer — never messages,
descriptions, reasons, submission notes, the other person's name or any token. They are sent
after the change is committed (``EmailSender.dispatch`` sends in the background). Suspended
accounts and unverified sign-up addresses (when verification is required) get nothing.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from ..core.email import OutgoingEmail
from ..core.logs import get_logger
from ..core.models import as_utc

log = get_logger("offers")

_SPACE = re.compile(r"\s+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f​-‏ -‮⁠-⁤﻿]")


def title_of(doc: dict[str, Any]) -> str:
    """The title as one plain line (control and bidi characters removed, at most 120)."""
    t = _SPACE.sub(" ", _CONTROL.sub(" ", str(doc.get("title") or ""))).strip()
    return f"“{t[:120]}”" if t else "your offer"


def berry(n: int | None) -> str:
    return f"{int(n or 0):,} Berry"


def when(dt: datetime | None) -> str:
    return as_utc(dt).strftime("%d %b %Y, %H:%M UTC") if dt else "soon"


def amount_of(doc: dict[str, Any]) -> int:
    ag = doc.get("agreement") or {}
    return int(ag.get("amount") or doc.get("currentAmount") or 0)


class OfferNotifier:
    def __init__(self, *, email, identity, settings):
        self.email = email
        self.identity = identity
        self.settings = settings

    async def send(self, doc: dict[str, Any], party: str, *, kind: str, subject: str,
                   lines: list[str]) -> bool:
        """Emails ``party`` ("founder" | "contributor") of the offer. Never raises."""
        try:
            uid = str(doc["founderUserId"] if party == "founder" else doc["contributorUserId"])
            user = await self.identity.find_user_by_id(uid)
            if user is None or user.status != "active":
                return False
            if self.settings.require_email_verification and user.account_mode == "pilot" \
                    and user.email_verified_at is None:
                return False
            base = "founder" if party == "founder" else "candidate"
            link = f"{self.settings.app_origin}/{base}/offers/{doc['_id']}"
            text = "\n\n".join([f"Hi {user.display_name},", *lines, f"Open the offer: {link}",
                                "— CoFoundry AI"])
            self.email.dispatch(OutgoingEmail(to=user.email_lower, subject=subject, text=text,
                                              kind=f"offer_{kind}"))
            return True
        except Exception:  # noqa: BLE001 — a notification must never fail the offer change
            log.warning("offer email not sent", kind=kind, exc_info=True)
            return False

    # --- events --------------------------------------------------------------------------
    async def created(self, doc: dict[str, Any]) -> None:
        await self.send(doc, "contributor", kind="created", subject="New paid work offer", lines=[
            f"A founder offered you {berry(doc['currentAmount'])} for {title_of(doc)}.",
            f"It is your turn: accept, counter or decline by {when(doc.get('respondBy'))}.",
        ])

    async def countered(self, doc: dict[str, Any], by: str) -> None:
        to = "founder" if by == "contributor" else "contributor"
        await self.send(doc, to, kind="countered", subject="New counter-offer", lines=[
            f"The {by} proposed {berry(doc['currentAmount'])} for {title_of(doc)}.",
            f"It is your turn: accept, counter or decline by {when(doc.get('respondBy'))}.",
        ])

    async def declined(self, doc: dict[str, Any], by: str) -> None:
        to = "founder" if by == "contributor" else "contributor"
        await self.send(doc, to, kind="declined", subject="Offer declined", lines=[
            f"The {by} declined {title_of(doc)}. The negotiation is closed.",
        ])

    async def withdrawn(self, doc: dict[str, Any]) -> None:
        await self.send(doc, "contributor", kind="withdrawn", subject="Offer withdrawn", lines=[
            f"The founder withdrew the offer for {title_of(doc)}.",
        ])

    async def agreed(self, doc: dict[str, Any], by: str) -> None:
        """After an accept: tells the other person what happens next."""
        amount = berry(amount_of(doc))
        funded = doc["status"] == "funded"
        if by == "contributor":  # the founder hears about it
            lines = [f"The contributor accepted {title_of(doc)} at {amount}."]
            lines.append(f"{amount} from your wallet is now held in escrow until the work is "
                         "delivered." if funded else
                         "Add Berry and fund the agreement so the work can start.")
            await self.send(doc, "founder", kind="agreed",
                            subject="Offer accepted" if funded else "Fund the agreed work",
                            lines=lines)
        else:
            lines = [f"The founder accepted {title_of(doc)} at {amount}."]
            lines.append("The Berry is held in escrow: you can start the work." if funded else
                         "Do not start yet: the work starts once the founder funds the agreement.")
            await self.send(doc, "contributor", kind="agreed",
                            subject="Berry held — you can start" if funded else "Offer agreed",
                            lines=lines)

    async def funded(self, doc: dict[str, Any]) -> None:
        await self.send(doc, "contributor", kind="funded", subject="Berry held — you can start",
                        lines=[f"The founder funded {title_of(doc)}: {berry(amount_of(doc))} is "
                               "held in escrow. You can start the work."])

    async def submitted(self, doc: dict[str, Any]) -> None:
        ag = doc.get("agreement") or {}
        await self.send(doc, "founder", kind="submitted", subject="Work submitted for review",
                        lines=[
                            f"The contributor submitted the work for {title_of(doc)}.",
                            f"Accept it or open a dispute by {when(ag.get('autoReleaseAt'))}; "
                            f"otherwise the held {berry(amount_of(doc))} is released to the "
                            "contributor automatically.",
                        ])

    async def paid(self, doc: dict[str, Any], *, automatic: bool, settled: bool = False) -> None:
        """``automatic``: the review window ended; ``settled``: the collaboration ended after
        submission and the delivered work was paid (never says why)."""
        amount = berry(amount_of(doc))
        how = (" (the founder's review window ended)." if automatic else "." if settled
               else ": the founder accepted your work.")
        await self.send(doc, "contributor", kind="paid", subject="You were paid for your work",
                        lines=[f"{amount} for {title_of(doc)} was released to your earnings{how}"])
        if automatic:
            await self.send(doc, "founder", kind="auto_released", subject="Held Berry released",
                            lines=[f"The review window for {title_of(doc)} ended, so the held "
                                   f"{amount} was released to the contributor."])

    async def cancelled(self, doc: dict[str, Any], by: str, *, returned: bool) -> None:
        to = "founder" if by == "contributor" else "contributor"
        lines = [f"The {by} cancelled {title_of(doc)}."]
        if returned and to == "founder":
            lines.append(f"The held {berry(amount_of(doc))} is back in your wallet.")
        await self.send(doc, to, kind="cancelled", subject="Agreement cancelled", lines=lines)

    async def cancellation_pending(self, doc: dict[str, Any]) -> None:
        ag = doc.get("agreement") or {}
        await self.send(doc, "contributor", kind="cancellation_pending",
                        subject="Work cancelled — you can claim payment", lines=[
                            f"The work on {title_of(doc)} was cancelled before you submitted it. "
                            f"The {berry(amount_of(doc))} stays held until "
                            f"{when(ag.get('claimDeadline'))}.",
                            "If you already did some of the work, claim payment for it before "
                            "then and CoFoundry will review your claim. Otherwise accept the "
                            "cancellation — or do nothing, and the Berry returns to the founder.",
                        ])

    async def cancellation_closed(self, doc: dict[str, Any], *, accepted: bool) -> None:
        ag = doc.get("agreement") or {}
        first = (f"The contributor accepted the cancellation of {title_of(doc)}." if accepted
                 else f"No payment claim was made for {title_of(doc)} by "
                      f"{when(ag.get('claimDeadline'))}.")
        await self.send(doc, "founder", kind="cancellation_closed", subject="Held Berry returned",
                        lines=[first, f"The held {berry(amount_of(doc))} is back in your wallet."])

    async def disputed(self, doc: dict[str, Any], by: str, *, claim: bool) -> None:
        to = "founder" if by == "contributor" else "contributor"
        first = (f"The contributor claimed payment for work done on {title_of(doc)}." if claim
                 else f"The {by} opened a dispute about {title_of(doc)}.")
        await self.send(doc, to, kind="disputed", subject="Payment dispute opened", lines=[
            first, f"The {berry(amount_of(doc))} stays held until CoFoundry resolves it.",
        ])

    async def resolved(self, doc: dict[str, Any], *, released: int) -> None:
        returned = max(amount_of(doc) - released, 0)
        for party in ("founder", "contributor"):
            await self.send(doc, party, kind="resolved", subject="Dispute resolved", lines=[
                f"CoFoundry resolved the dispute about {title_of(doc)}: {berry(released)} "
                f"released to the contributor and {berry(returned)} returned to the founder.",
            ])

    async def expiring(self, doc: dict[str, Any], party: str) -> None:
        await self.send(doc, party, kind="expiring", subject="An offer is waiting for your answer",
                        lines=[f"{title_of(doc)} ({berry(doc['currentAmount'])}) expires on "
                               f"{when(doc.get('respondBy'))} unless you respond."])
