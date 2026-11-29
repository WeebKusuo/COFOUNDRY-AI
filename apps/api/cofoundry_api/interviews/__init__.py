"""AI technical interviews (Phases 7-10): port of apps/server/src/interviews and
apps/server/src/http/routes/interviews.ts. See docs/architecture/INTERVIEWS.md and
INTERVIEW_SCORING.md.

Modules: ``records`` (document shapes), ``store`` (MongoDB: sessions, evaluation jobs, reports,
reviews), ``policy`` (turn policy state machine), ``resume`` (redacted resume for the AI),
``view`` (participant projections), ``service`` (lifecycle, live interview, coding round,
sweepers), ``evaluation`` (durable worker), ``report`` (deterministic report), ``trust``
(read-time skill breakdown and reliability), ``reviews`` (founder human review), ``routes``,
``module`` (wiring). ``resume-question-input.ts`` is not ported: it is dead code in the TS
server (it imports ``QUESTION_GENERATION_LIMITS``/``InterviewResumeBinding``, which do not exist
in packages/shared) and nothing calls it.

API additions over the Express server
-------------------------------------

``POST /interviews`` charges one interview request against the founder plan
(``billing.consume_interview_request``) after every validation and gate, in the same
transaction as the insert: ``402 SUBSCRIPTION_REQUIRED`` (no invitation created) once the free
allowance is used and no subscription is active. Idempotent per interview id; a request that
fails after the charge is given back. The remaining allowance is read from ``GET /billing/plan``.
When the AI interviewer is not configured (``container.ai.all_enabled()`` false) it answers
``503 SERVICE_UNAVAILABLE`` before charging; ``GET /interviews/availability`` (founder or
candidate) -> ``{interviewsAvailable, message|null, providers, codeExecution: {available,
message}, refundsUnstartedInvitations}`` says so up front. An invitation that ends without the
interview ever starting (declined, expired, cancelled by either side, brief closed, block or
suspension, consent withdrawn before start) gives its request back when
``REFUND_UNSTARTED_INTERVIEW_REQUESTS`` is on (``billing.release_interview_request``, idempotent;
audited ``interview.request_refunded``). The ended status is written together with a
``requestRefundPending`` marker, so a failed or interrupted release is retried by ``sweep``.

Domain events (``audit_events``, ids and non-content metadata only): ``interview.accepted``,
``declined``, ``cancelled`` (also brief closed / block / suspension, actor null),
``consent_withdrawn`` (WARNING), ``started``, ``coding_submitted``, ``auto_submitted``,
``evaluation_retried``, ``request_refunded``, ``review_saved``. Code runs are logged with
language, test counts and judge latency (never code); background and worker crashes at ERROR
with the redacted stack, reported to error tracking.

Answer audio (``POST /interviews/{id}/turns/{n}/audio``): the upload is checked BEFORE it reaches
the speech service (``audio_probe.py``: an upper bound of the decoded length from the container
framing; bytes that do not match the declared type, other codecs, several streams, Matroska
content encodings, several MP4 sample descriptions or anything
that would decode longer than the limit are 422), and every attempt past request validation —
refused ones included — counts toward ``maxRecordingsPerTurn``, reserved before any processing;
only speech services that are not configured (always) or unreachable (once per question:
a recording that crashes the service is counted) give the attempt back. ``turns[].recordingsUsed``
(candidate only) carries the count.

Every route documents its body with ``response_model`` (``schemas.py``); the contract tests
validate real responses against those models.

``GET /interviews/{id}/report`` (``state: ready``) adds, computed at read time without changing
any stored number:

* ``skillBreakdown: {basis, skills: [{id, kind: 'role_skill'|'question_type', label, required,
  questionsAsked, questionIndexes, assessedAnswers, meanScore|null, evidenceQuotes,
  strengthQuestionIndexes, gapQuestionIndexes, status: 'assessed'|'partially_assessed'|
  'not_assessed'}]}`` — both viewers;
* ``reliability: {evidenceStrength: 'strong'|'moderate'|'limited'|'insufficient', basis: [str],
  measures: {questionsAsked, evaluatedAnswers, notAssessedAnswers, skippedQuestions,
  technicalCoverage, judgmentsWithQuotes, judgmentsTotal, codeExecuted}, missingEvidence:
  [{questionIndex|null, area, reason}], cautions: [{questionIndex|null, kind, message}],
  rules: [str], notice}`` — both viewers; it describes how much evidence the assessment rests
  on and is never a probability that the candidate is competent (rules in trust.py);
* ``humanReview`` — founder only: the latest founder review (shape below) or null.

``GET /interviews/{id}/review`` (founder of an evaluated report; 404 for anyone else including
the candidate, 409 while not evaluated) -> ``{interviewId, reportVersion, revision, review|null,
history: [review...], allowedAreas, questionIndexes}``.

``PUT /interviews/{id}/review`` body ``{expectedRevision, areaReviews: [{area: 'technical'|
'coding'|'communication'|'overall'|'skill:<skillBreakdown id>', verdict: 'agree'|'disagree'|
'unsure', humanScore: 0-100|null, note}], answerFlags: [{questionIndex, concern:
'score_too_high'|'score_too_low'|'evidence_misread'|'transcription_error'|'question_unfair'|
'other', note}], overallNote, decision: 'advance'|'hold'|'decline'|null}`` -> review
``{interviewId, revision, reportVersion, reportChangedSinceReview, areaReviews: [... ,
aiScore], answerFlags: [..., aiScore], overallNote, decision, savedAt, notice}``. Revision
checked (409 ``VERSION_CONFLICT``), every revision kept (``report_reviews``, migration 14),
audited as ``interview.review_saved`` (ids and revision numbers only).

The report ``limitations`` state that no audio or video recordings are stored. Report questions
carry ``answer.transcriptOriginal`` (the unedited speech-to-text output of voice answers; filled
from the session for reports stored before the field existed). ``overall.evidenceLevel`` is an
AI score band (``EVIDENCE_LEVEL_LABELS``: "High/Middle/Low AI score band"), never evidence
strength — that is ``reliability.evidenceStrength``.
"""
