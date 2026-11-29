"""Collaboration requests, matches and trial sprints (Phases 11-13): port of
apps/server/src/collaboration and apps/server/src/http/routes/collaboration.ts. See
docs/architecture/COLLABORATION_AND_SAFETY.md.

Modules: ``records`` (document shapes), ``store`` (MongoDB), ``common`` (helpers),
``requests`` (``CollaborationService``: requests, matches, block/suspension cascades),
``sprints`` (``SprintService``: the sprint state machine), ``payments`` (paid sprints: escrow
funding and settlement), ``routes``, ``module`` (wiring).

Paid trial sprints (product rule: no unpaid trial work) — changes over the Express server
------------------------------------------------------------------------------------------

* Sprint compensation must be ``{type: "paid", amountMinor > 0, currency: "INR", payer:
  "founder", paymentDueDays, methodNote}`` with ``amountMinor % 100 == 0`` (whole Berry;
  1 Berry = ₹1 = 100 paise). ``unpaid`` / ``credit_reference`` sprint terms are 422 on
  ``body.compensation.type`` (``body.changes.compensation.type`` for PATCH); a fractional
  Berry amount is 422 on ``...compensation.amountMinor``. The brief's compensation is still
  the floor. ``acknowledgeUnpaid`` is accepted for compatibility: ``true`` is 422, absent or
  false is ignored.
* The final approval (the one that makes the sprint ``active``) holds the founder's Berry in
  escrow (``sprint:<id>``) in the same transaction; without enough Berry it is
  ``409 INSUFFICIENT_BALANCE`` and nothing changes (see ``payments.py`` for the approval order
  and the settlement table).
* Sprint views carry ``payment: {amountBerry, status: not_funded|held|released|returned|split|
  legacy_unpaid|legacy_unfunded, heldAt, settledAt, releasedBerry, returnedBerry, fundsAvailable
  (founder only, before funding), resolution, claimDeadline, claimState, notice}``.
* The FOUNDER ending a started sprint before submission (cancel, match end, block, suspension)
  keeps the Berry held for ``WORK_CANCEL_CLAIM_DAYS``: the contributor claims payment for work
  done by reporting the sprint (``allowedActions`` offers ``claim_payment``); without a claim the
  sprint sweep returns it (``SprintService.sweep_claims``).
* Response models (OpenAPI) live in ``views.py``.
* ``POST /admin/sprints/{id}/resolve {releaseBerry, resolution}`` (admin) splits Berry still
  held for an ended sprint (dispute or suspended contributor).
"""
