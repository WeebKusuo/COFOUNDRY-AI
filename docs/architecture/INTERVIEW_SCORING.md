# Interview scoring — `rubric-interview-v1`

Source of truth: `packages/shared/src/rubric.ts` (weights, level anchors, aggregation and
calibration fixtures). Tests (`packages/shared/test/interview.test.ts`) assert the aggregation
reproduces every fixture exactly before any report uses it. Changing a weight requires a new
rubric version and new fixtures; reports store the version they were computed with.

**These weights are a documented initial configuration chosen for transparency (correctness
first, then reasoning), not an empirically validated model.** Calibrate them against
human-reviewed interviews before relying on them. Reports support human review and never accept
or reject a candidate.

## Technical answers

Each answer is judged by the evaluator model on six dimensions, levels 0–4 with written anchors.
Every non-null level must quote the answer verbatim, and the quote must be substantial (≥ 12
characters, or ≥ 3 words and ≥ 8 characters, or the whole answer); levels whose quotes are not
found are discarded as **insufficient evidence** (null) — missing evidence is never treated as
wrong. An answer whose correctness level is discarded is reported as **not assessed**.

| Dimension               | Weight |
| ----------------------- | -----: |
| Correctness             |   0.30 |
| Reasoning quality       |   0.20 |
| Practical understanding |   0.15 |
| Specificity & depth     |   0.15 |
| Relevance               |   0.10 |
| Consistency             |   0.10 |

- Answer score = 25 × Σ(weight × level) / Σ(weight) over non-null dimensions (0–100).
- Correctness null → the answer is excluded ("not assessed"). Skipped or timed-out questions
  score 0. Evaluation failures never produce a score.
- Technical score = mean answer score. Coverage = scored answers / max(asked, 6).

## Coding

| Part                              | Weight | Source                                                 |
| --------------------------------- | -----: | ------------------------------------------------------ |
| Functional tests (visible+hidden) |   0.60 | deterministic, Judge0                                  |
| Performance check                 |   0.15 | large input within a CPU limit (when the task has one) |
| Code review (AI)                  |   0.25 | readability, approach, edge cases (0–4, quoted code)   |

Weights are re-normalised over the available parts. **Without executed tests there is no coding
score** — an AI review alone never scores code. A compile error scores 0 on tests and
performance. No submission, or blank code, scores 0. A sandbox fault (Judge0 internal error or
outage) is never counted as failed tests: the evaluation retries, and if the fault persists to
the last attempt the execution is recorded as `failed` with no coding score.

The task bank (`apps/api/cofoundry_api/coding/tasks.py`, every expected value checked against a
trusted reference and every reference solution run through the real harness in JavaScript and
Python) has eight tasks, tagged with the canonical skills they exercise: duplicate-event removal
(javascript, debugging, testing), query-string parsing (rest-api, javascript, testing),
sliding-window rate limiting (rest-api, system-design, nodejs), booking merges (debugging,
system-design, javascript), keyset pagination (rest-api, mongodb, sql), bearer-token
authorization (authentication, rest-api, javascript), MongoDB-style filters (mongodb,
javascript, testing) and a SQL-style revenue report (sql, debugging, javascript). Every task has
visible and hidden tests; all but query-string parsing have a performance check. Docker, git and
TypeScript are not exercised by any task (the sandbox runs single JavaScript or Python files).
When the selected task shares no skill with the brief's required skills, the reliability
section says so (`coding_task_skill_mismatch`). The report's coding part carries the graded
run's `execution.diagnostics` (e.g. the compile error), the review's line-level `issues` and
`explanationFeedback`; the communication part carries `strengths` and `suggestions`.

## Overall technical assessment

0.60 × technical + 0.40 × coding (re-normalised when one part is missing). **AI score bands**
(stored as `overall.evidenceLevel` for compatibility; labels `High AI score band`, `Middle AI
score band`, `Low AI score band`): ≥ 75 `strong`, ≥ 50 `moderate`, otherwise `limited`;
coverage below 60 % gives no band (`insufficient`, "Too little evidence for a band") regardless
of the number. A band describes the AI score only — it is **not** evidence strength; how much
evidence the assessment rests on is `reliability.evidenceStrength` (below). The report summary
says "… — high AI score band" and never calls the band "evidence"; reports stored before this
wording are shown with it (the template sentences are rewritten at read time, numbers are not).
**Communication is reported on its own scale (clarity 0.25, technical explanation 0.25,
structure 0.20, reasoning communication 0.20, grammar 0.10, lenient) and never enters any
technical or coding number.** Accent, fluency and transcription errors are not penalised; low
transcript confidence and candidate edits are shown next to the answer.

## Calibration fixtures (excerpt)

| Case                                    |     Expected |
| --------------------------------------- | -----------: |
| all levels 4                            |          100 |
| levels 3,4,2,3,1,4                      |         67.5 |
| correctness 4, reasoning 4, others null |          100 |
| correctness null                        |     excluded |
| coding 8/10 tests, perf 1/1, review 3s  |        81.75 |
| execution unavailable, review 4s        |     no score |
| technical 70, coding 90, coverage 1     |    78 strong |
| technical 90, coding 90, coverage 0.5   | insufficient |

Aggregation uses integer micro-unit weights so results never drift in floating point.

## Reliability and human review

An AI score alone is never presented as proof of competence. Next to the rubric numbers (which
are unchanged), every report read adds three sections, computed at read time from the stored
report and session (`apps/api/cofoundry_api/interviews/trust.py`, `reviews.py`):

**Skill breakdown** (both participants). Answers are grouped by the skills the interviewer
targeted (`targetSkills` of the planned or generated question; a follow-up without its own
targets counts for the question it follows up). Questions without targeted skills are grouped
by their coverage-plan question type. Every required skill of the brief is listed, also when no
question targeted it. **Required skills are assigned by the server, not left to the model**
(`interviews/policy.py: assign_slot_skills`): before the interview the brief's required skills,
most important first, are dealt round-robin over the topics that **every** conversation reaches
(a topic takes at most 1 + `maxFollowUpDepth` questions, so the 10-question budget always opens
the first four topics: slots 1–3 after the opening background question; at most three skills
each for the at most eight required skills), and dealt again over the later prepared topics
(slots 4–6, reached when topics end early). Every required skill is therefore asked in every
interview however many follow-ups the interviewer uses, and two candidates for the same brief
are asked about the same skills. Each slot's skills are sent to the planner as `slots[].targetSkills`, and a
plan whose questions leave them out is repaired (the server's skills first, the model's own
additions kept). A topic the live interviewer writes instead of a prepared one keeps that slot's
skills (`policy.newTopicTargetSkills`); beyond the prepared topics the least-asked required skill
is targeted. A required skill is therefore `not_assessed` only when the conversation ended before
its topic (time limit or the candidate finishing early) or its answers could not be assessed. Per entry: questions asked, evaluated answers, mean answer score (the same
rubric aggregation as the technical score — skipped = 0, not assessed = excluded — rounded
half-up to two decimals), number of verbatim evidence quotes, the questions with strengths and
with gaps, and `assessed` (every question evaluated) / `partially_assessed` / `not_assessed`.

**Reliability** (both participants). `evidenceStrength` describes how much evidence the
assessment rests on; it is **not** a probability that the candidate is competent, and no
confidence or probability number is produced. Rules, first match wins:

| Evidence strength | Rule                                                                                                                                                |
| ----------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| insufficient      | rubric evidence level "insufficient" (coverage < 60 %) or fewer than 3 evaluated answers                                                            |
| strong            | coverage ≥ 80 %, ≥ 6 evaluated answers, ≥ 80 % of technical judgments quoted verbatim, code executed against the tests, no failed answer evaluation |
| moderate          | ≥ 4 evaluated answers and ≥ 60 % of judgments quoted                                                                                                |
| limited           | otherwise                                                                                                                                           |

`basis` states the inputs in plain language; `missingEvidence` lists what was not assessed
(skipped or timed-out questions, answers excluded for missing evidence, dimension levels
discarded for a missing quote, code not executed, code review or communication not assessed,
required skills never asked); `cautions` lists where the AI may be unreliable (low transcript
confidence, suspected transcription errors, transcripts edited by ≥ 30 %, prompt-injection
flags, answers under 60 characters, high evaluator uncertainty, AI-only parts such as the code
review and the communication feedback, the rule-based task-selection fallback, a coding task
that exercises none of the required skills, test-data providers). The platform stores no audio
or video recordings; the transcript with its confidence and edit indicators is the record. For
voice answers the report also carries the unedited speech-to-text output
(`questions[].answer.transcriptOriginal`, bounded like the answer) so an edited transcript can be
compared with what was recognised.

**Quarantine.** When a moderator quarantines a report after a dispute, the AI-written narrative
is hidden (rationales, quotes, strengths, gaps, uncertainty, review and feedback text). The
trust sections keep the numbers of the original evaluation (scores, counts, evidence strength)
but no longer point at hidden narrative: the skill breakdown's strength/gap question links and
the cautions derived from the evaluator's own notes (e.g. high uncertainty) are dropped, and both
sections state that the quoted evidence is hidden while the report is under review.

**Human review** (founder only). The founder of an evaluated report records a private review
(`GET/PUT /interviews/{id}/review`): per area (`technical`, `coding`, `communication`,
`overall`, `skill:<id>`) a verdict (agree / disagree / unsure), an optional human score 0–100
and a note; per answer a concern flag (score too high/low, evidence misread, transcription
error, unfair question, other); an overall note and a decision (advance / hold / decline).
Saves are revision-checked, every revision is kept, and saves are audited
(`interview.review_saved`, ids only). The founder's report view shows the latest review next to
the AI number of every reviewed area. A review never changes AI scores, corrections or the
candidate's report, and the candidate never sees it.
