# Berry, payments, negotiation and the founder plan

Code: `apps/api/cofoundry_api/{wallet,payments,billing,offers,admin}/`. Tests:
`apps/api/tests/{payments,billing,offers}/`, `tests/test_admin.py`, `tests/test_admin_billing.py`.

## Berry (🍓)

**1 Berry = ₹1.** Berry is an internal accounting unit. It is _not_ automatically withdrawable
or transferable cash: withdrawals are off (`BERRY_WITHDRAWALS_ENABLED=false`) until settlement
rules are final, and only Berry _earned for work_ can ever be withdrawn.

### Ledger (double entry)

Every movement is one `berry_journal` entry whose lines sum to zero, with a unique `key`
(idempotency). `berry_accounts.balance` is a materialised sum updated in the **same MongoDB
transaction**; user accounts are debited with a conditional `$inc` (`balance >= amount`), so a
balance can never go negative even under concurrent requests (write conflicts retry with jittered
backoff and re-check the condition). `verify_integrity()` recomputes every balance from the journal
(hourly job + admin reconciliation screen); the sum of all balances is always 0.

| Account                                    | Meaning                                                                             |
| ------------------------------------------ | ----------------------------------------------------------------------------------- |
| `user:<id>:funds`                          | Berry bought with money — spendable on agreements, refundable to the payment source |
| `user:<id>:earnings`                       | Berry received for completed work — withdrawable only when enabled                  |
| `escrow:<agreement\|sprint>:<id>`          | Berry held for one piece of agreed work                                             |
| `system:gateway`                           | counterparty of top-ups/refunds (negative = money received)                         |
| `system:payouts_pending`, `system:payouts` | withdrawals in flight / settled                                                     |
| `system:adjustments`                       | audited admin corrections                                                           |

Entry kinds: `topup`, `topup_refund`, `topup_refund_reversal`, `escrow_hold`, `escrow_release`,
`escrow_return`, `escrow_settle`, `withdrawal`, `withdrawal_settle`, `withdrawal_reversal`,
`adjustment`. Berry taken back for money returned outside CoFoundry is also a `topup_refund`
(keys `topup_external_refund:<refundId>`, `topup_chargeback:<disputeId>`,
`topup_debt:<orderId>:<n>`; see "Money returned outside CoFoundry").

## Razorpay

| Flow                                            | Implementation                                                                                                                                                                                                                                                                                                          |
| ----------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Top-up (`POST /wallet/topups`, Idempotency-Key) | server creates a Razorpay Order (amount = Berry × 100 paise, INR) → browser runs Standard Checkout → `POST /payments/orders/{id}/confirm`                                                                                                                                                                               |
| Verification                                    | checkout HMAC over `order_id\|payment_id` with the key secret **and** a server fetch of the payment: `captured`, same order, same amount, INR (authorized payments are captured server-side). Client-reported amounts are never used.                                                                                   |
| Webhook `POST /api/webhooks/razorpay`           | HMAC-SHA256 over the raw body with the webhook secret (constant-time); dedupe by `X-Razorpay-Event-Id`; unsigned/mis-signed → 400 and nothing changes; processing failure → event forgotten so Razorpay's retry is processed; test/live: every event that moves Berry re-fetched (below)                                |
| Exactly-once credit                             | order CAS `created/failed/expired → paid` + ledger key `topup:<paymentId>` in one transaction; confirm/webhook/reconciliation racing or replaying credit once; a second payment on a paid order is never credited (see "Duplicate payments")                                                                            |
| Lost confirmations                              | `reconcile()` every 10 min fetches payments of unpaid orders (`created`, `failed` and `expired`, 10 min – 3 days old) and fulfils them, least recently checked first (`reconciledAt`; up to 200 created/failed and, separately, 50 expired per run); unpaid orders expire after 24 h (see "Refunds and reconciliation") |
| Refunds                                         | owner within `BERRY_TOPUP_REFUND_DAYS` (default 7) or admin any time: Berry is taken back first (spent Berry cannot be refunded) in the same transaction as `paid → refund_pending`, then the Razorpay refund; only a definite refusal restores the Berry (below)                                                       |
| Receipts                                        | `GET /payments/orders/{id}` — receipt number `CF-YYYYMM-XXXXXXXX`, amount, payment id, status, dates                                                                                                                                                                                                                    |
| Saved payment methods                           | stay inside Razorpay (tokenised by Razorpay Checkout). CoFoundry never sees or stores card/UPI/bank credentials.                                                                                                                                                                                                        |

`RAZORPAY_MODE=mock` (local demos and tests; refused in production) uses an in-memory gateway
with real HMAC signatures; the UI shows "Test payment (no money moves)".

Gateway client (`payments/razorpay.py`, tested against `httpx.MockTransport` in
`tests/payments/test_razorpay_gateway.py`): Basic auth, redirects never followed, `X-Request-Id`
of the API request on every call. Errors are "outcome unknown" (`retryable`) for network errors,
timeouts, 5xx, 429, 409 (same idempotency key still in progress), unexpected redirects and
unreadable bodies; only other 4xx are definite refusals.

> **Verified only against the mock gateway.** Every flow on this page — Checkout, confirmation,
> webhooks, refunds, and the RazorpayX contacts, fund accounts, validations and payouts — has run
> end to end only with `RAZORPAY_MODE=mock`; the real gateway client is tested against Razorpay's
> documented request and response shapes (`tests/payments/test_razorpay_gateway.py`,
> `apps/web/src/features/wallet/razorpay.test.ts`), never with real test or live keys. Real
> Checkout (3-D Secure, netbanking, wallets, UPI popups in Chrome, Firefox and Safari) must pass
> the go-live checklist in RUNBOOK §7 before real payments are taken. With payments on, the API
> sends `Cross-Origin-Opener-Policy: same-origin-allow-popups` (`same-origin` otherwise) so those
> popups can report back to the page.

### Refunds and reconciliation

- Webhooks in test/live mode: a signed `payment.captured`/`order.paid` is **re-fetched from
  Razorpay before crediting**, so a leaked webhook secret alone cannot mint Berry. A payment
  Razorpay does not know (re-fetch answers 400/404) → outcome `unverified`, nothing credited
  (`security.webhook_payment_unverified`); Razorpay unreachable, or any other refusal such as
  401/403 from a rotated key secret (logged at ERROR, `payments.lookup_refused`) → 502 and the
  event is not stored, so Razorpay redelivers it. Mock mode trusts the signed payload.
- The same holds for **every other event that moves Berry**: `refund.processed`/`refund.failed`
  (a failure gives Berry back) are matched against `GET /payments/{id}/refunds` and settled by
  the status Razorpay lists (still `pending` → outcome `refund_pending`, nothing changes);
  `payment.dispute.*` is re-fetched with `GET /disputes/{id}`; `payout.*` with
  `GET /payouts/{id}` (a payout id is bound to a withdrawal only when RazorpayX reports its
  `reference_id` `cfw_<withdrawalId>`); `fund_account.validation.*` with
  `GET /fund_accounts/validations/{id}`. Unknown to Razorpay → `unverified`
  (`security.webhook_{refund,dispute,payout,validation}_unverified`); unreachable → 502,
  redelivered. The event name is never trusted over Razorpay's answer. These lookups, like the
  rest of the client, have only been exercised against the mock gateway.
- Refund calls carry `X-Refund-Idempotency` (the per-attempt receipt). Timeouts, 5xx and 409
  (same key still in progress) keep the order `refund_pending` with the Berry debited; a 4xx
  restores the Berry only when Razorpay lists no refund for that receipt.
- `reconcile_refunds()` re-checks unknown outcomes after 5 min and refunds Razorpay reported
  `pending` after 15 min (a lost `refund.processed/failed` webhook): processed → `refunded`,
  failed → Berry restored, nothing recorded after 1 h → Berry restored; still pending after 3 days
  → `payments.refund_stuck` alert (once a day), never guessed.
- Audited: `payment.refunded` (source `gateway` / `webhook` / `reconciliation`), `payment.expired`.
  Reconciliation gateway errors are logged at WARNING and counted (`payments.reconcile_errors`).
- Plan payments: administrators only (`POST /admin/payments/orders/{id}/refund`); the refund
  removes the period that order bought (access ends now if nothing else is left) and a failed
  refund gives the time back. Founders can refund top-ups only.

### Money returned outside CoFoundry (dashboard refunds, chargebacks)

The ledger check only proves the books add up internally; it cannot see money that went back
to the payer without a CoFoundry refund. So:

- **Refunds CoFoundry did not account for** — made in the Razorpay dashboard, or a late refund of
  an attempt whose Berry was already given back — are found by `refund.processed` for an order
  in any status, and by `reconcile_external_refunds()` (each paid order's refunds are re-checked
  once a day for 180 days, 25 per run, so a lost or unsubscribed webhook is caught too). A
  dispute **lost** at the card network (`payment.dispute.lost`, or `closed` with
  `amount_deducted`) is handled the same way.
- The Berry that money bought is **taken back**, as much as is still in the founder's funds
  (`system:gateway` counterparty, one key per refund/dispute, never twice). The rest becomes the
  order's `berryDebt`, collected by reconciliation from whatever funds come back (a returned
  escrow, a reversed refund, a new top-up). A plan payment returned in full loses the period it
  bought. An order whose money is all back becomes `refunded`; it records `externalRefunds[]` /
  `disputes[]`.
- **Alerts:** audit `payment.external_refund` / `payment.dispute_open` / `payment.dispute_lost`
  at CRITICAL, metrics `payments.external_refund` and `payments.dispute_{open,lost,won,closed}`;
  the admin reconciliation summary adds `ordersWithExternalRefunds`, `openDisputes` and
  `berryDebt` (Berry still owed).
- **Wallet hold:** while one of a user's payments has an open dispute (`payment.dispute.created`
  / `under_review` / `action_required`) or Berry is owed, no Berry leaves the wallet: escrow holds
  (funding offers and sprints), withdrawals and founder top-up refunds answer 409
  `INVALID_STATE`. A disputed or partly returned order cannot be refunded at all. The hold lifts
  when the dispute is won or closed, or the debt is collected.
- **Operators:** subscribe the webhook to `payment.dispute.created`, `payment.dispute.won`,
  `payment.dispute.lost` and `payment.dispute.closed` (in addition to the events in RUNBOOK §7);
  without them disputes are only visible in the Razorpay dashboard. To write a debt off, post an
  administrative adjustment to the founder's funds: the next reconciliation collects it. Berry
  already released to a contributor is not clawed back from the contributor; that loss (the
  chargeback itself) is outside what the code can prevent.

### Duplicate payments

A second payment on an order that is already paid (a retried UPI attempt authorised late, two
Checkout tabs, payments racing each other) is **never credited and never kept**
(`payment_orders.extraPayments[]`, ids also in `extraPaymentIds`):

- authorised, not captured → **not captured** (`not_captured`); Razorpay refunds an uncaptured
  payment automatically;
- captured → refunded automatically in full with **no ledger movement** (it was never credited):
  `refund_due → refund_pending → refunded`; unknown outcomes and pending refunds are settled by
  reconciliation (an attempt Razorpay never recorded is retried, at most 3 times); a definite
  refusal becomes `refund_failed` for an administrator. Reconciliation handles every captured
  payment of an unpaid order: the first pays it, any other is flagged and refunded;
- `GET /admin/payments/duplicates?status=` lists affected orders and
  `POST /admin/payments/orders/{id}/extra-payments/{paymentId}/refund` (`{reason}`) refunds one
  (also orders flagged before this tracking existed — `flagged` — after confirming the payment
  with Razorpay). If Razorpay refuses that refund the route answers 502 `UPSTREAM_FAILED`, the
  payment stays `refund_failed` and the owner is not emailed (they are emailed only when the
  refund is `refund_pending` or `refunded`). Audited (`payment.duplicate_payment`, `payment.extra_refund_*`,
  `admin.duplicate_payment_refund`); the owner's order view lists `duplicatePayments`.

### Contributor payouts — RazorpayX (not Route)

Razorpay **Route** splits individual customer payments to KYC'd linked accounts; CoFoundry pays
contributors from Berry earned across many agreements, so **RazorpayX payouts** fit better: one
verified fund account per contributor (bank account + IFSC, or UPI VPA) and an idempotent payout
call (`X-Payout-Idempotency` = withdrawal id).

- `PUT /payouts/account` needs the account password, sends a security email, passes the raw
  account number/VPA straight to RazorpayX and stores only the fund-account id, masked digits,
  IFSC and verification status (fund-account validation / penny drop must succeed; a VPA
  validation sends no amount; results are read from `validation_results` or `results`). The
  validation id is stored; pending validations are re-checked every 15 min (up to 8 times) and
  `POST /payouts/account/recheck` lets the contributor ask again (`canRecheck`).
  **RazorpayX account validation is not available in test mode**: there, details stay
  `pending_verification` (only the mock verifies).
- **The VPA validation request is unverified — check it with live keys first.** Both account
  types are validated with `POST /v1/fund_accounts/validations` and `{account_number,
fund_account: {id}, notes}` (a bank account adds `amount: 100, currency: "INR"`), the shape
  Razorpay documents on "Validate a Bank Account". Razorpay's current "Validate a VPA" page shows
  a different one (`source_account_number`, `validation_type`, an inline `fund_account` with its
  contact), and its own overview page still describes validating an existing fund account. With
  the pages disagreeing, no account validation in test mode and no live keys, the existing shape
  is kept (pinned by `tests/payments/test_razorpay_gateway.py`) instead of switching to another
  unverified one. The failure mode is safe: a UPI ID that Razorpay refuses to validate stays
  `pending_verification`, and withdrawals to unverified details are refused, never paid. Before
  `BERRY_WITHDRAWALS_ENABLED=true`, validate one UPI ID with live RazorpayX keys (RUNBOOK §7
  checklist) and adopt the documented VPA shape if the call is refused.
- Every password re-check here (payout details, withdrawals) draws from the account's one
  re-authentication budget (5 wrong passwords per 15 minutes, shared with password change and
  two-step verification), and a withdrawal checks the password **after** every other
  precondition, so its answer never tells a right password from a wrong one.
- Withdrawals are refused before anything is reserved when payouts cannot be sent (payments off,
  or no `RAZORPAYX_ACCOUNT_NUMBER` in test/live). They move Berry `earnings → system:payouts_pending`
  before calling RazorpayX, under a 2-minute lease (`claimedUntil`) so the request and the sweep
  never call RazorpayX for one withdrawal at once. Failed/rejected/cancelled payouts return the
  Berry; **reversed payouts return it too, also after `processed`** (a bank or clearing house can
  return a processed payout: `system:payouts → earnings`, key `withdrawal_returned:<id>`).
  Retryable errors are retried with the same idempotency key; a 4xx is a definite failure only on
  the first call — after an unknown attempt the withdrawal is flagged `needsReview` instead.
- `sweep()` every 5 min re-sends payouts that never reached RazorpayX, polls payouts still
  processing every 30 min and processed ones every 6 h for 7 days (lost `payout.*` webhooks), and
  re-checks pending validations. Contributors are emailed when a withdrawal comes back.
- In test/live mode a `payout.*` webhook is only a hint: the payout is re-fetched and the status
  RazorpayX reports is applied (a signed `payout.reversed` for a payout RazorpayX still shows as
  `processed` changes nothing), as is a `fund_account.validation.*` event (see "Refunds and
  reconciliation").

> **Before enabling withdrawals in production:** confirm the settlement model with Razorpay and
> legal counsel. Collecting money from founders and paying it out to contributors can bring the
> platform under RBI payment-aggregator / escrow rules; Razorpay's escrow or marketplace products
> may be required. This is why Berry stays an internal unit and withdrawals default to off.

## Negotiation and funded work (`/offers`)

```
offer → awaiting_contributor ⇄ awaiting_founder   (accept / reject / counter; withdraw; 7-day expiry)
              accept → agreed → funded (Berry held) → submitted → completed (paid)
                         │          │                               ├ founder silent 14 d → paid automatically
                         └ cancel   ├ contributor cancels → Berry returned
                                    ├ contributor disputes ───────► └ dispute → admin split
                                    └ founder cancels → cancellation_pending (Berry still held)
                                         ├ contributor accepts, or no claim in 7 d → Berry returned
                                         └ contributor claims payment for work done → dispute → admin split
```

- No pricing algorithm or formula: amounts are whatever the two people agree. `OfferRules` is
  the extension point for the compensation rules being defined separately.
- Strict turn-taking with `expectedRound`: nobody can accept an amount that changed under them.
- **No unpaid work:** work starts only once the agreed Berry is held in escrow; submitted work is
  paid on acceptance or automatically after `WORK_AUTO_RELEASE_DAYS`; after submission the founder
  cannot cancel to claw Berry back — only an administrator can split a disputed payment.
- **Claim window:** once funded, the founder cannot take the Berry back at will either. A founder
  cancel moves the offer to `cancellation_pending` with `claimDeadline` = now +
  `WORK_CANCEL_CLAIM_DAYS` (default 7) and keeps the Berry held; the contributor either accepts
  the cancellation (`POST /offers/{id}/accept-cancellation`, Berry returned) or claims payment
  for the work done (`POST /offers/{id}/dispute`, then an administrator splits it); without a
  claim the 60-second sweep returns the Berry at the deadline (a late claim is `409 EXPIRED`). A
  contributor cancel before submission returns the Berry at once, and the contributor may also
  dispute funded work before submitting. Administrators list the open claim windows (Berry still
  held) with `GET /admin/offers?status=cancellation_pending` (`status` is `disputed` (default),
  `submitted`, `funded` or `cancellation_pending`; each row carries `heldBerry` and
  `claimDeadline`).
- **Blocks and suspensions** settle every open offer between the pair inside the block
  transaction (or per offer for a suspension), the same way as trial sprints: negotiations and
  unfunded agreements are cancelled (`closedReason` shown as `unavailable`); funded work is
  returned on the contributor's side and enters the claim window on the founder's side (a
  founder's block or suspension); submitted work is paid on the founder's side and held for an
  administrator (`disputedBy: "system"`) on the contributor's side. Accept, counter, fund, submit
  and complete re-check blocks and both accounts (`409 "This collaboration is no longer
available."`), and auto-release never pays a suspended contributor (held for review instead).
- Anti-spam: founders can only make offers to contributors they interviewed, matched or were
  recently recommended, never across a block; non-parties get 404.
  `GET /offers/eligible-contributors?briefId=` (founder) lists exactly those contributors
  (`userId, displayName, reason: matched|interviewed|recommended, reasons, briefId`) for a picker.
- Views tell the viewer what they may do: `allowedActions` (accept, reject, counter, withdraw,
  fund, submit, complete, cancel, dispute, accept_cancellation), `canCounter` (false at the
  `maxRounds` = 12 limit) and the claim-window fields (`cancelledBy`, `cancelReason`,
  `cancelRequestedAt`, `claimDeadline`, `disputedBy`, `disputedAt`, `releasedBerry`).
- The person who acts next is emailed (new offer, counter, accepted/funded, submitted, paid,
  cancellation pending or closed, dispute, resolution, 24 h before an answer is due) with titles,
  amounts and dates only; `GET /offers/summary` counts what waits for the viewer (`yourTurn`,
  `expiringSoon`, `awaitingFunding`, `awaitingReview`, `inProgress`, `cancellationPending`,
  `actionRequired`).
- Agreements store a terms snapshot and `termsHash` (SHA-256 of canonical JSON) shown to both.

Trial sprints (collaboration module) follow the same rule: sprint compensation must be `paid` in
whole Berry (unpaid / credit-only trial terms are rejected with 422). The founder's Berry is held
in escrow (`sprint:<id>`) in the same transaction as the final approval that starts the sprint
(`409 INSUFFICIENT_BALANCE` and no approval recorded otherwise). It is released to the contributor
on completion, on review/acknowledgement timeouts or when the founder ends the sprint after
submission; returned to the founder when the contributor ends the sprint before submission or the
deadline passes; kept for the same claim window when the founder ends a started sprint before
submission (the contributor claims by reporting the sprint); and held for an administrator
(`POST /admin/sprints/{id}/resolve`, a split) when a sprint dispute is open, the contributor was
suspended, or the contributor ended the sprint after submitting. Express-era sprints that started
without escrow are flagged `legacy_unpaid` / `legacy_unfunded` instead of being charged or
cancelled. See COLLABORATION_AND_SAFETY.md, "Paid trial sprints".

## Founder plan (`/billing`)

- Free: `FREE_INTERVIEW_QUOTA` (3) interview requests. Paid: one plan, `SUBSCRIPTION_PRICE_INR`
  for `SUBSCRIPTION_PERIOD_DAYS` via a Razorpay order; paying again while active adds one more
  period after the current end (manual renewal; Razorpay Subscriptions auto-debit can replace this
  later without changing the quota logic). `SUBSCRIPTION_INTERVIEW_QUOTA` per period, 0 = unlimited.
- **Per paid period:** the subscription is cut into consecutive `periodDays` periods from its start;
  `periodUsed` counts the current period only (`periodWindowStart`) and restarts at the next one,
  so renewing early never loses the requests paid for. `GET /billing/plan` adds `periodResetsAt`
  (when the next period's allowance starts) and `blockedReason`
  (`subscription_required | period_quota_used`); an active subscriber at the cap gets a 402 whose
  message says when more become available instead of "subscribe".
- `GET /billing/plan` (and the administrator's `AdminPlanView.plan`) carries `paymentsEnabled`:
  `false` when `RAZORPAY_MODE=disabled`, the same value as `GET /wallet` `paymentsEnabled`. The
  plan cannot be bought or renewed on such a server (`POST /billing/subscription/checkout`
  answers `503 SERVICE_UNAVAILABLE`), so the UI hides the purchase; the free allowance and an
  already active plan keep working.
- `benefits` lists only what the plan adds over the free allowance (derived from the
  configuration). Evidence-based reports and human review are on every plan; there is no support
  tier.
- Enforced on the backend when an interview invitation is created (`consume_interview_request`
  in the same transaction; one usage row per interview id makes retries free). The UI shows the
  remaining allowance from `GET /billing/plan`; `402 SUBSCRIPTION_REQUIRED` when exhausted.
- `release_interview_request(interviewId, tx=None) -> bool` gives a request back (failed
  creation; invitations that end without ever starting when
  `REFUND_UNSTARTED_INTERVIEW_REQUESTS` is on; administrators): the usage row is removed in the
  same transaction that lowers the counter, so a request is returned at most once; a request from
  a period that is already over is not added to the current one. Audited
  `billing.interview_request_returned`.
- Migration 15 (`founder-plan-backfill`) counts interviews created before the plan existed
  (usage rows `source: "backfill"`, `freeUsed` raised to at most `FREE_INTERVIEW_QUOTA`, never
  lowered); invitations that already ended without starting are not counted while
  `REFUND_UNSTARTED_INTERVIEW_REQUESTS` is on. Idempotent.

## Wallet history

`GET /wallet/transactions` rows carry `referenceLabel` (receipt number of a top-up, offer title,
`Trial sprint: <scope>`, `To <masked payout destination>`) and `referencePath`, the viewer's page
for it (`/founder/wallet/receipts/{orderId}`, `/{founder|candidate}/offers/{offerId}`,
`/{founder|candidate}/matches/{matchId}`), or null. Only objects the viewer is a party to are
described; adjustment memos are never shown.

## Administration (`admin/billing.py`)

Admin role (TOTP session when `MFA_REQUIRED_FOR_PRIVILEGED`), every route (reads included)
audited at warning level, `reason` required for actions, never on the administrator's own plan,
payments or withdrawals. The same holds in `admin/module.py`: `POST /admin/payments/orders/{id}/refund`
refuses the administrator's own orders (403 — it skips the refund window and also refunds plan
payments), and an administrator cannot suspend someone they have an open request, match, sprint
or offer with (a suspension settles the pair's escrow). Ledger adjustments are capped per
adjustment (`ADMIN_ADJUSTMENT_MAX_BERRY`, 10,000) and per administrator in any 24 hours
(`ADMIN_ADJUSTMENT_DAILY_MAX_BERRY`, 25,000, both directions added up; 409 beyond it), and the
reconciliation summary lists the adjustments of the last day and week (flagged for review when
there are any). A second administrator's approval (maker-checker) is not implemented: accepted
limitation, SECURITY.md.

| Route                                                                                                    | Purpose                                                                               |
| -------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `GET /admin/billing/founders/{userId}/plan`                                                              | plan view, applied orders, grants, recent charged requests                            |
| `POST /admin/billing/founders/{userId}/subscription/extend` (Idempotency-Key)                            | `{days 1–366, reason}`: extends (or starts) the plan without payment; founder emailed |
| `POST /admin/billing/founders/{userId}/interview-requests/{interviewId}/return`                          | gives back a request charged in error; founder emailed                                |
| `GET /admin/payments/duplicates`, `POST …/extra-payments/{paymentId}/refund`                             | duplicate payments (above)                                                            |
| `GET /admin/payouts/withdrawals?status=&needsReview=`                                                    | withdrawal queue (`processing` oldest first) with RazorpayX `referenceId`             |
| `POST /admin/payouts/withdrawals/{id}/recheck`                                                           | re-poll the payout, or re-send it with the same idempotency key                       |
| `POST /admin/payouts/withdrawals/{id}/fail`                                                              | only `needsReview` without payout id, after checking RazorpayX: returns the Berry     |
| `GET /admin/payouts/accounts?status=`, `GET /admin/payouts/accounts/{userId}`, `POST …/{userId}/recheck` | payout details (masked) and verification re-check                                     |
