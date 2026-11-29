# Collaboration and safety (Phases 11–14)

Contract v3.0 Sections 11–13, 16, 20, 21, 24, 25. Code: `apps/server/src/collaboration/`,
`apps/server/src/safety/`, `apps/server/src/audit/`, `apps/server/src/db/transactions.ts`;
contracts in `packages/shared/src/collaboration.ts` and `safety.ts`; screens in
`apps/web/src/features/collaboration/` and `apps/web/src/features/safety/`. FastAPI port:
`apps/api/cofoundry_api/collaboration/` (paid sprints in `payments.py`) and
`apps/api/cofoundry_api/safety/`.

```
evaluated interview report ─► MatchRequest (pending, 7 days) ─accept─► Match (active)
                                   │ decline / withdraw / expire           │ end / dormant 30 d
                                   ▼                                       ▼
                              terminal request                      TrialSprint (one per match)
                                                                     proposed ⇄ awaiting_approval
                                                                        └─► active ─► submitted
                                                                              ─► reviewed ─► completed
                                                     any non-terminal ─► cancelled / rejected (ends match)
```

## Collections (migration 8)

| Collection            | Key constraints and indexes                                                                                           |
| --------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `match_requests`      | unique (briefId, candidateUserId) — one request per pair for the brief's lifetime; candidate+status; status+expiresAt |
| `matches`             | unique requestId; unique (briefId, candidateUserId); founder/candidate lists; status+startedAt (dormancy)             |
| `trial_sprints`       | unique matchId — one sprint per match; status+terms.deadline; founder+status (completed trials)                       |
| `blocks`              | unique directed (blockerUserId, blockedUserId); blockedUserId                                                         |
| `relationship_guards` | one row per unordered user pair (`low:high`), `revision` incremented by every paired mutation                         |
| `safety_cases`        | status+createdAt; reporter+createdAt; targetType+targetId                                                             |
| `audit_events`        | time; targetType+targetId+time. Append-only, ids only, no content                                                     |

Existing data is untouched. Interview sessions gain two optional fields (`blockedAt`,
`reportQuarantinedAt`); records written before Phase 14 read as "never". Run `npm run db:migrate`.

## Transactions and concurrency

Every paired change (request create/accept/decline/withdraw, match end, sprint create and every
sprint transition, block, suspension) runs in `TransactionRunner.run`:

1. write the pair's `RelationshipGuard` row (two transactions on the same pair now write-conflict;
   one aborts and retries, capped at 3 attempts);
2. re-read the request/match/sprint, block and account state inside the transaction;
3. compare-and-set on the record's `rev`, insert dependents (the match on accept), append the audit
   event — all or nothing.

The unique indexes are the final guard: a concurrent second accept either sees the accepted request
or fails the match insert, and returns the match the winner created. Production startup refuses to
run without MongoDB transactions (replica set). **Development and the local E2E run against
FerretDB, which has no transactions**: there the same code runs without a session (logged at
startup). Unique indexes and the `rev` compare-and-set still prevent duplicates, and an accepted
request whose match insert was lost is repaired by retrying the accept or by the 60-second sweep,
but writes are not rolled back together. Real replica-set transaction behaviour is therefore
**not verified in this environment**; `collaboration.integration.test.ts` contains the rollback test
and runs it only when the test server supports transactions.

Interview sessions keep their Phase 7 optimistic per-record writes; a block cancels pre-submit
interviews right after the block transaction commits, and every interview action re-checks the
block first.

## Time rules

Authoritative deadlines are server-side only. Handlers apply them synchronously before acting, and
the 60-second sweep (`CollaborationService.sweep`, `SprintService.sweep`) applies them durably:

| Rule                                       | Effect                                                   |
| ------------------------------------------ | -------------------------------------------------------- |
| request pending and now ≥ expiresAt (7 d)  | `expired`; accept/decline answer 409 EXPIRED             |
| proposal not active by its deadline        | sprint `cancelled/proposal_expired`, match ended         |
| active sprint reaches its deadline         | `cancelled/deadline_missed`, match ended; no late submit |
| submitted 7 d without review               | `cancelled/review_timeout`, submission kept              |
| reviewed 7 d without both acknowledgements | `cancelled/acknowledgement_timeout`, review kept         |
| active match without sprint for 30 d       | match `ended/inactivity`                                 |
| brief closed while a request was accepted  | the race-created match is ended (`brief_closed`)         |
| claim window passes (founder ended early)  | Berry returned unless claimed or a sprint case is open   |

## Sprint terms and approvals

Hours are whole 1–10 (policy constant, `TRIAL_CAP_HOURS`); the deadline must be an ISO-8601
date-time with seconds and an offset (`Z` or `±HH:MM`), after now and at most 14 days ahead at
send and approve; compensation keeps or improves the brief's terms (amount not lower, payment not
later, same payment method). The canonical `termsHash` is SHA-256 over sorted-key JSON of scope,
deliverables, criteria (with server ids), hours, deadline, compensation and IP policy version.
Every PATCH increments the version, recomputes the hash, clears all approvals and returns to
`proposed`; history keeps every version for comparison. `send` records the proposer's approval of
the current version; `approve` must name the current version **and** hash (409 VERSION_CONFLICT
otherwise) and only the non-proposer may call it. Approval identities come from the session, never
the body. There is no equity transfer anywhere.

### Paid trial sprints (no unpaid proof-of-work)

Contributors are never expected to do unpaid trial work (FastAPI backend; the Express server
allowed unpaid and credit/reference sprints):

- Sprint compensation must be `{type: "paid", amountMinor, currency: "INR", payer: "founder",
paymentDueDays, methodNote}` with `amountMinor > 0` and a whole number of Berry
  (`amountMinor % 100 == 0`; 1 Berry = ₹1 = 100 paise). `unpaid` and `credit_reference` sprint
  terms are `422` on `body.compensation.type` ("Trial sprints are paid: offer an amount in
  Berry."; `body.changes.compensation.type` for PATCH) — also on an unpaid brief, where paid is an
  allowed improvement. A fractional Berry amount is `422` on `body.compensation.amountMinor`. The
  brief's compensation stays the floor. `acknowledgeUnpaid` is still accepted on send/approve for
  compatibility: `true` is 422, absent/false is ignored. A legacy sprint stored with non-monetary
  terms cannot be sent or approved until its terms are paid.
- **Funding.** The final approval (the one that makes the sprint `active`) holds
  `amountMinor / 100` Berry from the founder's funds in escrow (`berry_escrows` `sprint:<id>`) in
  the SAME transaction (`escrow.hold_in`). Without enough Berry the approval answers
  `409 INSUFFICIENT_BALANCE`, nothing is written and the sprint stays `awaiting_approval`:
  - founder approves last (the contributor proposed): the contributor's approval, recorded at send,
    is kept; the founder's approval is not recorded. The founder tops up and approves again;
  - contributor approves last (the founder proposed): the founder's balance is checked at that
    moment; the contributor gets 409 with a message that the founder must add Berry first, and
    their approval is not recorded. They approve again once the founder has topped up (the
    founder's own view shows `payment.fundsAvailable: false` until the wallet covers the amount).

  Two racing approvals conflict on the RelationshipGuard; the loser re-reads the active sprint and
  returns it, so Berry is held once (the escrow id and the ledger key are unique as well).

- **Settlement** happens inside the transaction of the transition that ends the sprint:

  | Sprint ends                                                                                                                     | Held Berry                                                                                    |
  | ------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
  | completed (both acknowledgements, any review outcome)                                                                           | released to the contributor's earnings                                                        |
  | after submission, ended by the founder or the system: review/ack timeout, founder cancel / match end / block, founder suspended | released to the contributor (the founder cannot claw back delivered work)                     |
  | after submission, ended by the contributor: cancel, match end, block                                                            | stays held until an administrator settles it (no instant payout for an unreviewed submission) |
  | after submission with an open/in-review sprint safety case, or with the contributor suspended                                   | stays held until an administrator settles it                                                  |
  | before submission, ended by the founder: cancel, match end, block, or the founder suspended                                     | stays held for the claim window (below); without a claim it returns to the founder's funds    |
  | before submission, ended by the contributor (cancel, match end, block), deadline missed, contributor suspended                  | returned to the founder's funds (held for an administrator while a sprint case is open)       |
  | never funded (draft, rejected, proposal expired)                                                                                | nothing to settle                                                                             |

  Each settlement adds a timeline event ("2000 Berry released to the contributor", "... returned to
  the founder", "... stays held in escrow while CoFoundry reviews this sprint") and the escrow audit
  event (`berry.escrow_held|released|returned|split`).

- **Claim window (no unpaid partial work).** Once the sprint is active the founder can no longer
  take the Berry back at will. When the FOUNDER ends a started sprint before the contributor
  submitted — cancel, match end, block — or the founder is suspended, the Berry stays held for
  `WORK_CANCEL_CLAIM_DAYS` (default 7): the sprint record gets `paymentClaimDeadline` and
  `paymentClaimState: "open"`, the timeline says "N Berry stays held for 7 days so the
  contributor can claim payment for work already done", and the contributor's view offers
  `claim_payment`. The contributor claims by reporting the sprint (`POST /reports`, `targetType:
"sprint"`, normally `category: "sprint_dispute"`) before the deadline: the state becomes
  `claimed` (audited `sprint.payment_claimed`) and only an administrator settles the Berry
  (`POST /admin/sprints/{id}/resolve`, a split; the state becomes `settled`). Without a claim the
  60-second sprint sweep (`SprintService.sweep_claims`) returns the Berry when the window ends
  (`returned`) — unless an open or in-review sprint case exists then (for example the founder's
  own report), which keeps it held for an administrator (`admin_review`). Audited
  `sprint.claim_window_closed`. The contributor ending the sprint, a missed deadline or the
  contributor's suspension still return the Berry at once — unless a sprint case opened while the
  work was in progress is still open, which keeps it held for an administrator.

- `GET /admin/sprints` lists sprints with Berry held; `GET /admin/sprints/{id}` shows one.
  `GET /admin/sprints?legacy=true` lists the running Express-era sprints without escrow instead
  (see "Express-era (legacy) sprints" below).
  An administrator can never settle a sprint (or an offer dispute) they are a party to.
  Proposals are limited to 20 versions (the history lives in the sprint document).
- `POST /admin/sprints/{id}/resolve {releaseBerry, resolution}` (role `admin`) splits Berry still
  held for an ENDED sprint: `releaseBerry` to the contributor, the rest back to the founder
  (`escrow.split_in`); 409 while the sprint runs or when nothing is held, 422 outside
  `0..amount`. Audited `admin.sprint_payment_resolved`; the resolution text is shown to both
  participants as `payment.resolution`. Resolving the safety case alone does not move Berry.
- Sprint views carry `payment: {amountBerry, status: not_funded|held|released|returned|split|
legacy_unpaid|legacy_unfunded, heldAt, settledAt, releasedBerry, returnedBerry, fundsAvailable
(founder only, before funding; never the founder's balance itself), resolution, claimDeadline,
claimState (open|claimed|admin_review|returned|settled; null without a claim window), notice}`.
  The notice states that the Berry is held when the sprint starts and released on completion (and
  how a founder's early end is handled); `paymentDueDays`/`methodNote` stay in the contract but
  are informational — payment happens through escrow. `allowedActions` may contain
  `claim_payment` (contributor, claim window open): the UI opens the sprint report form.
- **Express-era (legacy) sprints — operator decision.** Sprints that were already ACTIVE under the
  Express server (no `berry_escrows` row, `startedAt` set) cannot be funded retroactively and are
  NOT cancelled automatically: cancelling would end work in flight, and charging the founder now
  would change terms both people agreed to. Their payment view says what is true instead of "Trial
  sprints are paid": `status: legacy_unpaid` (non-monetary `unpaid` / `credit_reference` terms:
  nothing is paid through CoFoundry) or `legacy_unfunded` (money terms arranged outside
  CoFoundry; no Berry held), each with its own notice, for participants and in the administrator
  sprint views. `SprintService.legacy_running()` lists the running ones (id, match, status,
  payment status, compensation type, start) so operators can contact the pair or end the sprint
  with them; administrators see them as full `AdminSprintView`s (parties, terms, payment notice)
  with `GET /admin/sprints?legacy=true` (oldest start first, audited `admin.sprints_listed` with
  target `legacy`; nothing is held, so there is nothing to resolve); new and not-yet-started sprints must be paid before they can be sent or approved.

## Blocking

A block is allowed only towards someone you have a legitimate relationship with (interview,
request, match or offer, or — for founders — a candidate in your latest results); otherwise 404. Effects:
pending requests withdrawn, active matches ended and unfinished sprints cancelled with their held
Berry settled, and every open offer between the pair settled the same way (same transaction:
negotiations and unfunded agreements cancelled; funded work returned when the contributor
blocked, kept for the claim window when the founder blocked; submitted work paid when the founder
blocked, held for an administrator when the contributor blocked); pre-submit interviews cancelled; the founder's access to the
candidate's assessment (answers, code, report) ends permanently; the candidate disappears from the founder's discovery.
Both keep the minimal historical record (terms, approvals, submission, review). The other person
only ever sees "This collaboration is no longer available": API reason codes are mapped to
`unavailable` and no timeline text mentions a block. Unblocking removes only the caller's own
record and revives nothing.

## Reports, corrections and moderation

- `POST /reports` — target types user, profile, brief, report, sprint with a structured category;
  reporter must have legitimate visibility; a repeat on the same open target links to the open case;
  10 cases per user per day.
- `POST /corrections` — own profile or own interview report. Open corrections are shown on the
  report and the request preview; they never block a human decision or change scores.
- Cases are visible to the reporter (own text, status, resolution) and to the assigned moderator
  only. Targets never see cases; reporter identity appears only in the assigned moderator's context.
- Moderators (role `moderator`) list summaries without content, claim atomically, read the minimum
  evidence (audited `case.context_read`), add internal notes and resolve. Report and sprint cases
  place a dispute hold (reviewed every 30 days) that keeps the related interview from retention
  deletion until the case is resolved.
- Resolution can add an attributed display correction (report targets), quarantine a report (no new
  requests can use it; the AI-written narrative is hidden, answers/code/numbers stay) or suspend the
  case's target user (sessions revoked, pending requests/matches/sprints/interviews ended, open
  offers settled like sprints — funded work of a suspended founder enters the claim window, a
  suspended contributor's submitted work waits for an administrator — records kept). Quarantine and suspension require `decision=resolved` and a resolution text. Moderators
  cannot edit answers, numeric scores or consent history; nothing is decided automatically or by AI.
- Conflicts of interest (accounts may hold several roles): a moderator who is the reporter, the
  target, a participant of the reported report/sprint/brief, **or has any relationship with the
  target user** (an interview, request, match, offer or recommendation between them) cannot claim,
  read or decide the case — checked on every case action, so a relationship formed after the claim
  counts too. An administrator cannot suspend someone they have an open request, match, sprint or
  offer with through `POST /admin/users/{id}/suspend`: a suspension settles the pair's escrow, so a
  party must never decide it (another administrator does).

## Audit trail

`audit_events` records request created/accepted/declined/withdrawn, match ended, sprint
created/revised/sent/approved/rejected/cancelled/submitted/reviewed/acknowledged, block created/removed,
case opened/claimed/context_read/note_added/resolved, user suspended, founder report reads, the
escrow movements of paid sprints, payment claims and the end of claim windows
(`sprint.payment_claimed`, `sprint.claim_window_closed`) and administrator sprint payment
resolutions. Each event stores the actor id, action, target, request id, time and non-content metadata only.

## Response contract

Every collaboration and safety route declares its response model (`collaboration/views.py`,
`safety/views.py`; `Envelope[...]` / `ListEnvelope[...]`), so the OpenAPI document carries the
real shapes of requests, matches, sprints (with `payment`), blocks, cases and case contexts.
`DELETE /blocks/{userId}` is a bodiless 204. The services still build the dicts; the tests
(`tests/collaboration/test_response_models.py`, `tests/safety/test_response_models.py`) check live
responses against the models field for field, so a drifting view fails the suite.
