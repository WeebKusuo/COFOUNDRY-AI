"""Durable evaluation worker (Phases 9-10). Port of apps/server/src/interviews/evaluation.ts.

One job per submitted session; jobs are claimed with a lease, every finished step is saved
before the next starts (so a retry or a crash never repeats completed provider calls), consent
is re-checked before each dispatch and before the report is committed, and failures back off
exponentially up to the job's attempt budget. There is no fallback that invents results: a step
that cannot run leaves the job failed (or the item explicitly "not assessed"), and the report
says so. ``tick()`` drains due jobs; the module registers it as a 2-second periodic job.
"""

from __future__ import annotations

import copy
import uuid
from datetime import datetime, timedelta
from typing import Any

from ..ai import (
    RetryPolicy,
    answer_evaluation_schema,
    code_review_schema,
    communication_evaluation_schema,
    enforce_evidence,
    invoke_capability,
    worst_case_call_ms,
)
from ..ai._js import JS_WS_RUN, js_trim
from ..ai.abort import AbortSignal
from ..coding import JudgeUnavailableError, find_task, grade_submission
from ..core.logs import get_logger
from ..core.models import iso, new_id
from ..shared import (
    CODE_REVIEW_RUBRIC,
    COMMUNICATION_RUBRIC,
    INTERVIEW_CONTRACT_VERSION,
    ROLE_KEY,
    RUBRIC_VERSION,
    TECHNICAL_RUBRIC,
    redact_for_ai,
)
from .policy import question_turns
from .report import build_report
from .view import consent_active, party_of

log = get_logger("interviews")
#: The periodic job name (``interviews/module.py``) its crashes are counted under.
JOB_NAME = "evaluation_worker"

#: Minimum evaluation lease; the effective lease also covers the slowest single step.
MIN_LEASE_MS = 5 * 60_000
ANSWER_CHARS = 4_000
CONTEXT_CHARS = 800
_WS = JS_WS_RUN


class StepFailure(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _rubric_input(r) -> dict[str, Any]:
    return {k: {"label": v["label"], "levels": list(v["levels"])} for k, v in r.items()}


def _cut(s: str, n: int) -> str:
    return s[:n]


def skipped_record() -> dict[str, Any]:
    return {
        "status": "skipped",
        "notAssessedReason": None,
        "dimensions": None,
        "downgradedDimensions": [],
        "conceptsDemonstrated": [],
        "conceptsMissing": [],
        "incorrectStatements": [],
        "strengths": [],
        "gaps": [],
        "uncertainty": None,
        "transcriptionIssuesSuspected": False,
        "provenance": None,
    }


class EvaluationWorker:
    def __init__(self, container: Any, interviews: Any, *, job_backoff_ms: float | None = None):
        self.c = container
        self.interviews = interviews
        self.jobs = interviews.jobs
        self.store = interviews.store
        self.reports = interviews.reports
        self.now = container.now
        self.owner = f"worker-{uuid.uuid4()}"
        self._sleep = container.overrides.get("interview_sleep")
        #: Base delay of the job-level backoff (10 s by default; tests use 0).
        self.job_backoff_ms = 10_000 if job_backoff_ms is None else job_backoff_ms
        self._running = False

    async def tick(self) -> int:
        """Drains due jobs (the periodic job); returns how many ran."""
        if self._running:
            return 0
        self._running = True
        n = 0
        try:
            while await self.run_once():
                n += 1
        except Exception:  # noqa: BLE001
            # Outside a job's own error handling: a bug or a storage outage. Keep the redacted
            # stack, count it (cofoundry_job_failures_total{job="evaluation_worker"}, which the
            # runbook alerts on) and report it (the job's lease makes it run again later).
            log.error("evaluation tick crashed", exc_info=True)
            self._count_failure()
            self.c.report_exception()
        finally:
            self._running = False
        return n

    def _count_failure(self) -> None:
        """The worker handles its own crashes (``tick`` never raises), so it counts them
        itself under the periodic job's name, like ``Container.run_job_once`` does."""
        metrics = getattr(self.c, "metrics", None)
        if metrics is not None:
            metrics.job_failed(JOB_NAME)

    async def run_once(self) -> bool:
        """Claims and processes one due job. Returns False when nothing was due."""
        job = await self.jobs.claim(self.now(), self.owner, self.lease_ms())
        if job is None:
            return False
        await self._process(job)
        return True

    async def drain(self) -> int:
        n = 0
        while await self.run_once():
            n += 1
        return n

    def _lease_until(self) -> datetime:
        return self.now() + timedelta(milliseconds=self.lease_ms())

    async def _process(self, job: dict[str, Any]) -> None:
        svc = self.interviews
        rec = await self.store.find_by_id(job["sessionId"])
        if rec is None or rec["status"] != "submitted" or not await svc.consent_still_active(rec):
            await self.jobs.cancel(job["sessionId"], self.now())
            if rec is not None and rec["status"] == "submitted" and rec["evaluationStatus"] != "succeeded":
                await svc.mark_evaluation(rec["id"], "failed")
            return
        await svc.mark_evaluation(rec["id"], "running")
        steps: dict[str, Any] = copy.deepcopy(job["steps"])

        async def save() -> None:
            if not await self.jobs.save_steps(job["id"], self.owner, steps, self._lease_until()):
                raise StepFailure("lease_lost")

        try:
            proof = {
                "purpose": "assessment",
                "consentRecordId": rec["consentRecordId"],
                "policyVersion": rec["consent"]["policyVersion"],
            }
            candidate = await self.c.identity.find_user_by_id(rec["candidateUserId"])
            names = [candidate.display_name] if candidate else []

            def redact(s: str) -> str:
                return redact_for_ai(s, known_names=names)["text"]

            for turn in question_turns(rec["turns"]):
                key = str(turn["index"])
                if not turn.get("answer") or steps["answers"].get(key):
                    continue
                steps["answers"][key] = (
                    skipped_record() if turn["answer"]["skipped"]
                    else await self._evaluate_answer(rec, turn, redact, proof)
                )
                await save()
            if not steps.get("communication"):
                steps["communication"] = await self._evaluate_communication(rec, redact, proof)
                await save()
            if rec.get("coding") and not steps.get("codeGrade"):
                steps["codeGrade"] = await self._grade_code(rec, job["attempts"] >= job["maxAttempts"])
                await save()
            if rec.get("coding") and not steps.get("codeReview"):
                steps["codeReview"] = await self._review_code(rec, steps, proof, names)
                await save()

            # Consent can be withdrawn while the job runs: re-check before committing anything.
            latest = await self.store.find_by_id(rec["id"])
            if latest is None or not consent_active(latest) or not await svc.consent_still_active(latest):
                await self.jobs.cancel(rec["id"], self.now())
                return
            previous = await self.reports.find_latest(rec["id"])
            version = (previous["version"] if previous else 0) + 1
            data = build_report(latest, steps, candidate=party_of(candidate),
                                report_version=version, now=self.now())
            report = await self.reports.insert({
                "id": new_id(),
                "sessionId": rec["id"],
                "version": version,
                "rubricVersion": RUBRIC_VERSION,
                "generatedAt": self.now(),
                "data": data,
            })
            await svc.mark_evaluation(rec["id"], "succeeded", report["id"])
            await self.jobs.finish(job["id"], self.owner, "succeeded", None, self.now())
            log.info("interview evaluated", interview=rec["id"], reportVersion=version)
        except Exception as err:  # noqa: BLE001
            code = err.code if isinstance(err, StepFailure) else "internal_error"
            if not isinstance(err, StepFailure):
                log.error("evaluation step crashed", interview=rec["id"], attempts=job["attempts"],
                          exc_info=True)
                self._count_failure()
                self.c.report_exception()
            if code in ("lease_lost", "consent_missing"):
                if code == "consent_missing":
                    await self.jobs.cancel(rec["id"], self.now())
                # Withdrawal can race with this run's "running" mark; never leave it standing.
                latest = await self.store.find_by_id(rec["id"])
                if (
                    latest is not None and latest["evaluationStatus"] == "running"
                    and not await svc.consent_still_active(latest)
                ):
                    await svc.mark_evaluation(rec["id"], "failed")
                return
            # Keep finished steps; back off and retry, or fail once the budget is spent.
            try:
                await self.jobs.save_steps(job["id"], self.owner, steps, self._lease_until())
            except Exception:  # noqa: BLE001
                pass
            if job["attempts"] < job["maxAttempts"] and code != "disabled":
                delay = self.job_backoff_ms * 4 ** (job["attempts"] - 1)
                await self.jobs.reschedule(
                    job["id"], self.owner, self.now() + timedelta(milliseconds=delay), code
                )
                await svc.mark_evaluation(rec["id"], "queued")
                log.warning("evaluation rescheduled", interview=rec["id"], code=code,
                            attempts=job["attempts"])
            else:
                await self.jobs.finish(job["id"], self.owner, "failed", code, self.now())
                await svc.mark_evaluation(rec["id"], "failed")
                log.warning("evaluation failed", interview=rec["id"], code=code,
                            attempts=job["attempts"])

    def lease_ms(self) -> float:
        """The lease is renewed after every saved step, so it must outlast the slowest step: one
        AI call with all retries, or the sandbox grading run (120 s), plus a margin."""
        timeout_ms, retry = self._call_timing()
        return max(MIN_LEASE_MS, worst_case_call_ms(timeout_ms, retry) + 60_000, 180_000)

    def _call_timing(self) -> tuple[float, RetryPolicy]:
        return (
            max(self.c.ai_call.timeout_ms, 30_000),
            RetryPolicy(attempts=self.c.ai_call.max_attempts, base_delay_ms=2_000, max_delay_ms=30_000),
        )

    def _common(self, proof: dict[str, Any]) -> dict[str, Any]:
        timeout_ms, retry = self._call_timing()
        out: dict[str, Any] = {"timeout_ms": timeout_ms, "retry": retry, "logger": log, "consent": proof}
        if self._sleep is not None:
            out["sleep"] = self._sleep
        return out

    def _provenance(self, meta) -> dict[str, Any]:
        return {
            "provider": meta.provider_id,
            "model": meta.model,
            "promptVersion": meta.prompt_version,
            "evaluatedAt": iso(self.now()),
        }

    async def _evaluate_answer(self, rec, turn, redact, proof) -> dict[str, Any]:
        answer_text = _cut(redact(turn["answer"]["text"]), ANSWER_CHARS)
        related: list[dict[str, str]] = []
        parent = turn.get("parentIndex")
        while parent is not None and len(related) < 2:
            p = next((t for t in rec["turns"] if t["index"] == parent), None)
            if p is None:
                break
            related.insert(0, {
                "prompt": p["prompt"],
                "answer": _cut(redact((p.get("answer") or {}).get("text") or ""), CONTEXT_CHARS),
            })
            parent = p.get("parentIndex")
        a = turn["answer"]
        res = await invoke_capability(
            self.c.ai, "answer_evaluation",
            {
                "contractVersion": INTERVIEW_CONTRACT_VERSION,
                "roleKey": ROLE_KEY,
                "language": "en",
                "rubricVersion": RUBRIC_VERSION,
                "rubric": _rubric_input(TECHNICAL_RUBRIC),
                "question": {
                    "type": turn["questionType"],
                    "topic": turn.get("topic") or "",
                    "difficulty": turn["difficulty"] if turn.get("difficulty") is not None else 2,
                    "prompt": turn["prompt"],
                    "expectedConcepts": turn.get("expectedConcepts") or [],
                    "resumeEvidence": turn.get("resumeEvidence"),
                },
                "roleSkills": [s["skillId"] for s in rec["briefFull"]["requiredSkills"]],
                "answer": {
                    "text": answer_text,
                    "inputMode": a["inputMode"],
                    "transcriptConfidence": a.get("transcriptConfidence"),
                    "uncertainSegments": a.get("uncertainSegments", 0),
                    "edited": a.get("edited", False),
                },
                "relatedHistory": related,
            },
            output_schema=answer_evaluation_schema, **self._common(proof),
        )
        if not res.ok:
            raise StepFailure(res.error.code)
        v = res.value
        dims, downgraded = enforce_evidence(v["dimensions"], answer_text)
        norm_answer = _WS.sub(" ", answer_text.lower())

        def quoted(q: str) -> bool:
            return js_trim(_WS.sub(" ", q.lower())) in norm_answer

        unc = v["uncertainty"]
        return {
            "status": "evaluated",
            "notAssessedReason": "Correctness could not be assessed from the answer."
            if dims["correctness"]["level"] is None else None,
            "dimensions": dims,
            "downgradedDimensions": downgraded,
            "conceptsDemonstrated": v["conceptsDemonstrated"],
            "conceptsMissing": v["conceptsMissing"],
            "incorrectStatements": [s for s in v["incorrectStatements"] if quoted(s["quote"])],
            "strengths": [s for s in v["strengths"] if quoted(s["evidence"])],
            "gaps": v["gaps"],
            "uncertainty": {
                "level": "medium" if unc["level"] == "low" else unc["level"],
                "reasons": [
                    *unc["reasons"],
                    f"{len(downgraded)} judgment(s) lacked quoted evidence and were discarded.",
                ][:5],
            }
            if downgraded else unc,
            "transcriptionIssuesSuspected": v["transcriptionIssuesSuspected"],
            "provenance": self._provenance(res.meta),
        }

    async def _evaluate_communication(self, rec, redact, proof) -> dict[str, Any]:
        answers = [
            {
                "index": t["index"],
                "prompt": t["prompt"],
                "text": _cut(redact(t["answer"]["text"]), 1_500),
                "inputMode": t["answer"]["inputMode"],
                "transcriptConfidence": t["answer"].get("transcriptConfidence"),
            }
            for t in question_turns(rec["turns"])
            if t.get("answer") and not t["answer"]["skipped"] and len(js_trim(t["answer"]["text"])) > 0
        ][:10]
        if not answers:
            return {
                "status": "not_assessed",
                "notAssessedReason": "No answers to assess.",
                "dimensions": None,
                "overallFeedback": "",
                "strengths": [],
                "suggestions": [],
                "provenance": None,
            }
        res = await invoke_capability(
            self.c.ai, "communication_evaluation",
            {
                "contractVersion": INTERVIEW_CONTRACT_VERSION,
                "roleKey": ROLE_KEY,
                "language": "en",
                "rubricVersion": RUBRIC_VERSION,
                "rubric": _rubric_input(COMMUNICATION_RUBRIC),
                "answers": answers,
            },
            output_schema=communication_evaluation_schema, **self._common(proof),
        )
        if not res.ok:
            raise StepFailure(res.error.code)
        dims, _ = enforce_evidence(res.value["dimensions"], "\n".join(a["text"] for a in answers))
        return {
            "status": "evaluated",
            "notAssessedReason": None,
            "dimensions": dims,
            "overallFeedback": res.value["overallFeedback"],
            "strengths": res.value["strengths"],
            "suggestions": res.value["suggestions"],
            "provenance": self._provenance(res.meta),
        }

    async def _grade_code(self, rec, final_attempt: bool) -> dict[str, Any]:
        """Deterministic tests in the sandbox. A sandbox fault (outage or Judge0 internal error)
        is never scored as the candidate's failure: it is retried with the job and, on the last
        attempt, recorded as ``failed`` with no tests so the report carries no coding score."""
        judge = self.c.judge
        sub = rec["coding"].get("submission")
        task = find_task(rec["coding"]["taskId"])
        at = iso(self.now())

        def result(status: str, message: str | None) -> dict[str, Any]:
            return {"status": status, "message": message, "compileError": False, "diagnostics": None,
                    "tests": [], "judge": judge.provider_id, "gradedAt": at}

        if not sub or task is None or js_trim(sub["code"]) == "":
            return result("not_run", "No solution was submitted.")
        if not judge.available:
            return result("unavailable", judge.unavailable_reason)

        def sandbox_failed(message: str) -> dict[str, Any]:
            if not final_attempt:
                raise StepFailure("judge_unavailable")
            return result("failed", message)

        try:
            g = await grade_submission(judge, task, sub["language"], sub["code"], AbortSignal.timeout(120_000))
        except JudgeUnavailableError:
            return sandbox_failed("The code execution sandbox could not be reached.")
        if g.status == "internal_error":
            return sandbox_failed("The code execution sandbox reported an internal error.")
        # Hidden test names describe their inputs, so reports show them generically.
        hidden = 0
        tests = []
        for t in g.tests:
            name = t.name
            if t.category == "hidden":
                hidden += 1
                name = f"Hidden check {hidden}"
            tests.append({"name": name, "category": t.category, "outcome": t.outcome})
        return {
            "status": "executed",
            "message": None,
            "compileError": g.compile_error,
            "diagnostics": g.diagnostics,
            "tests": tests,
            "judge": judge.provider_id,
            "gradedAt": at,
        }

    async def _review_code(self, rec, steps, proof, names: list[str] | None = None) -> dict[str, Any]:
        sub = rec["coding"].get("submission")
        task = find_task(rec["coding"]["taskId"])
        if not sub or task is None or js_trim(sub["code"]) == "":
            return {
                "status": "not_assessed",
                "notAssessedReason": "No solution was submitted.",
                "dimensions": None,
                "explanationFeedback": "",
                "improvements": [],
                "issues": [],
                "summary": "",
                "provenance": None,
            }
        code = redact_for_ai(sub["code"], known_names=names or [])["text"]
        grade = steps["codeGrade"]
        execution = (
            "executed" if grade["status"] == "executed"
            else "failed" if grade["status"] == "failed"
            else "unavailable"
        )
        res = await invoke_capability(
            self.c.ai, "code_review",
            {
                "contractVersion": INTERVIEW_CONTRACT_VERSION,
                "roleKey": ROLE_KEY,
                "language": "en",
                "rubricVersion": RUBRIC_VERSION,
                "rubric": _rubric_input(CODE_REVIEW_RUBRIC),
                "task": {"title": task.title, "kind": task.kind, "prompt": task.prompt,
                         "language": sub["language"]},
                "code": code,
                "explanation": _cut(redact_for_ai(sub["explanation"], known_names=names or [])["text"],
                                    2_000),
                "tests": {
                    "execution": execution,
                    "passed": sum(1 for t in grade["tests"] if t["outcome"] == "passed"),
                    "total": len(grade["tests"]),
                    "compileError": grade["compileError"],
                },
            },
            output_schema=code_review_schema, **self._common(proof),
        )
        if not res.ok:
            raise StepFailure(res.error.code)
        lines = len(code.split("\n"))
        dims, _ = enforce_evidence(res.value["dimensions"], code)
        return {
            "status": "evaluated",
            "notAssessedReason": None,
            "dimensions": dims,
            "explanationFeedback": res.value["explanationFeedback"],
            "improvements": res.value["improvements"],
            "issues": [i for i in res.value["issues"] if i["line"] is None or i["line"] <= lines],
            "summary": res.value["summary"],
            "provenance": self._provenance(res.meta),
        }
