"""Interview report DTOs (Phase 10). Both participants read the same report.

Port of ``packages/shared/src/report.ts``.

The TS module contains only response interfaces (``InterviewReportView``,
``QuestionEvaluationView``, ``CommunicationReportView``, ``CodingReportView``,
``PendingReportView``, ``ReportResponse``, ...) and no constants or functions. Per the migration
plan these are API response models and are defined by the reports module (as pydantic models),
so nothing is exported here. The aggregate numbers inside a report come from ``rubric.py``.

Report rules that the response models must keep (from the TS doc comments):

* ``DimensionJudgment.evidence`` holds exact quotes from the answer that support the level.
* ``QuestionEvaluationView.notAssessedReason`` explains why an answer was not assessed (e.g.
  evaluation failed, unclear audio).
* Phase 14 overlays (both participants see them): moderator-attributed correction text
  (``by: 'CoFoundry moderator'``), the number of open correction cases (shown, never an
  automatic rejection) and quarantine. A quarantined report hides the disputed AI narrative;
  source answers and numbers remain.
* ``injectionFlags`` records content resembling instructions to the AI found in
  candidate-supplied text (source ``resume`` | ``answer`` | ``code``).
* A report that is not finished yet (``PendingReportView``): sources are visible, numbers are
  null.
"""

from __future__ import annotations

__all__: list[str] = []
