"""Founder human review of an evaluated interview report (product requirement: the AI score is
never the decision; the founder records their own verdict next to it).

* Founder only, for an evaluated report (``status: submitted``, ``evaluationStatus:
  succeeded``) of the founder's OWN interview: anyone else gets 404 (the candidate too — the
  candidate never sees the founder's private review), 409 ``INVALID_STATE`` while the report is
  not ready, 403 like the report itself when consent was withdrawn or the pair is blocked.
* ``PUT`` is revision-checked: ``expectedRevision`` must equal the latest revision (0 = none
  yet), otherwise 409 ``VERSION_CONFLICT``. Every save is a NEW immutable document in
  ``report_reviews`` (unique on interviewId + revision), so earlier versions are kept as the
  history and two concurrent saves of the same revision cannot both win.
* Audited as ``interview.review_saved`` (ids and revision numbers only, never note text).
* A review never changes AI scores, corrections or the candidate's report; the founder report
  view carries the latest review as ``humanReview`` with the AI number of every reviewed area
  and answer (``aiScore``) so both can be shown side by side.
"""

from __future__ import annotations

from typing import Any

from ..core.errors import AppError
from ..core.models import iso, new_id
from .store import ReviewStore
from .trust import skill_breakdown

FIXED_AREAS = ("technical", "coding", "communication", "overall")


def _not_found() -> AppError:
    return AppError("NOT_FOUND", "The requested resource was not found.")


class ReportReviewService:
    def __init__(self, container: Any, interviews: Any, store: ReviewStore):
        self.c = container
        self.interviews = interviews
        self.store = store

    async def _context(self, user: Any, rid: str) -> tuple[dict[str, Any], dict[str, Any]]:
        rec, role = await self.interviews.access(user, rid)
        if role != "founder":
            raise _not_found()
        rec, _ = await self.interviews.founder_report_access(user, rid)
        stored = await self.interviews.reports.find_latest(rec["id"]) if rec.get("reportId") else None
        if stored is None or rec["evaluationStatus"] != "succeeded":
            raise AppError("INVALID_STATE", "The review is available once the report is ready.")
        return rec, stored

    @staticmethod
    def _ai_scores(report: dict[str, Any], rec: dict[str, Any]) -> tuple[dict[str, Any], dict[int, Any]]:
        areas: dict[str, Any] = {
            "technical": (report.get("technical") or {}).get("score"),
            "coding": (report.get("coding") or {}).get("score") if report.get("coding") else None,
            "communication": (report.get("communication") or {}).get("score"),
            "overall": (report.get("overall") or {}).get("score"),
        }
        for s in skill_breakdown(report, rec)["skills"]:
            areas[f"skill:{s['id']}"] = s["meanScore"]
        questions = {q["index"]: q["score"] for q in report.get("questions") or []}
        return areas, questions

    def _view(self, doc: dict[str, Any], report: dict[str, Any], stored_version: int,
              rec: dict[str, Any]) -> dict[str, Any]:
        areas, questions = self._ai_scores(report, rec)
        return {
            "interviewId": doc["interviewId"],
            "revision": doc["revision"],
            "reportVersion": doc["reportVersion"],
            "reportChangedSinceReview": doc["reportVersion"] != stored_version,
            "areaReviews": [{**a, "aiScore": areas.get(a["area"])} for a in doc["areaReviews"]],
            "answerFlags": [{**f, "aiScore": questions.get(f["questionIndex"])} for f in doc["answerFlags"]],
            "overallNote": doc["overallNote"],
            "decision": doc["decision"],
            "savedAt": iso(doc["createdAt"]),
            "notice": (
                "Your private review. It is never shown to the candidate and never changes the "
                "AI scores or the report."
            ),
        }

    async def latest_view(self, rec: dict[str, Any]) -> dict[str, Any] | None:
        """``humanReview`` of the founder report view (caller already checked founder access)."""
        doc = await self.store.latest(rec["id"])
        if doc is None:
            return None
        stored = await self.interviews.reports.find_latest(rec["id"])
        if stored is None:
            return None
        return self._view(doc, stored["data"], stored["version"], rec)

    async def get(self, user: Any, rid: str) -> dict[str, Any]:
        rec, stored = await self._context(user, rid)
        history = await self.store.history(rec["id"])
        report = stored["data"]
        areas, questions = self._ai_scores(report, rec)
        return {
            "interviewId": rec["id"],
            "reportVersion": stored["version"],
            "revision": history[0]["revision"] if history else 0,
            "review": self._view(history[0], report, stored["version"], rec) if history else None,
            "history": [self._view(d, report, stored["version"], rec) for d in history[1:]],
            "allowedAreas": [a for a in areas if a != "coding" or report.get("coding")],
            "questionIndexes": list(questions),
        }

    async def put(self, user: Any, rid: str, body: dict[str, Any]) -> dict[str, Any]:
        rec, stored = await self._context(user, rid)
        report = stored["data"]
        areas, questions = self._ai_scores(report, rec)
        errors: dict[str, list[str]] = {}
        seen: set[str] = set()
        for i, a in enumerate(body["areaReviews"]):
            area = a["area"]
            if area not in areas or (area == "coding" and not report.get("coding")):
                errors[f"areaReviews.{i}.area"] = ["This area is not part of the report."]
            elif area in seen:
                errors[f"areaReviews.{i}.area"] = ["Review each area once."]
            seen.add(area)
        flagged: set[tuple[int, str]] = set()
        for i, f in enumerate(body["answerFlags"]):
            if f["questionIndex"] not in questions:
                errors[f"answerFlags.{i}.questionIndex"] = ["This question is not part of the report."]
            elif (f["questionIndex"], f["concern"]) in flagged:
                errors[f"answerFlags.{i}.concern"] = ["Flag each concern once per answer."]
            flagged.add((f["questionIndex"], f["concern"]))
        if errors:
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors=errors)
        latest = await self.store.latest(rec["id"])
        current = latest["revision"] if latest else 0
        if body["expectedRevision"] != current:
            raise AppError("VERSION_CONFLICT",
                           "This review changed since you opened it. Reload to see the latest version.")
        now = self.c.now()
        doc = {
            "id": new_id(),
            "interviewId": rec["id"],
            "founderUserId": user.id,
            "revision": current + 1,
            "reportVersion": stored["version"],
            "areaReviews": [
                {"area": a["area"], "verdict": a["verdict"], "humanScore": a.get("humanScore"),
                 "note": a.get("note") or ""}
                for a in body["areaReviews"]
            ],
            "answerFlags": [
                {"questionIndex": f["questionIndex"], "concern": f["concern"], "note": f.get("note") or ""}
                for f in body["answerFlags"]
            ],
            "overallNote": body.get("overallNote") or "",
            "decision": body.get("decision"),
            "createdAt": now,
        }
        if not await self.store.insert(doc):
            raise AppError("VERSION_CONFLICT",
                           "This review changed since you opened it. Reload to see the latest version.")
        await self.c.audit.record(
            actor_id=user.id, action="interview.review_saved", target_type="interview",
            target_id=rec["id"], metadata={"revision": doc["revision"], "reportVersion": stored["version"]},
        )
        return self._view(doc, report, stored["version"], rec)
