"""AI interviews, evaluation, reports and founder human review (Phases 7-10).

``setup(container)`` attaches:

* ``container.interview_store`` (``InterviewStore``), ``container.evaluation_jobs``
  (``EvaluationJobStore``), ``container.report_store`` (``ReportStore``),
  ``container.report_review_store`` (``ReviewStore``);
* ``container.interviews`` (``InterviewService``), ``container.evaluation_worker``
  (``EvaluationWorker``) and ``container.report_reviews`` (``ReportReviewService``);
* the per-user limiters ``interview_audio`` (15/min), ``interview_speech`` (40/min),
  ``interview_answer`` (30/min), ``interview_code_run`` (6/min) and ``interview_code_draft``
  (30/min) in ``container.limits.extra`` (``setdefault``: tests may inject smaller ones);
* periodic jobs: ``interview_deadlines`` (15 s sweep), ``interview_retention`` (5 min) and
  ``evaluation_worker`` (2 s tick that drains due jobs), and a shutdown hook that cancels
  background question generation.

Test overrides (``container.overrides``): ``interview_sleep`` (async ``sleep(ms)`` used for AI
retry backoff, e.g. a no-op) and ``evaluation_backoff_ms`` (job-level backoff base, e.g. 0).
Await ``container.interviews.drain()`` to let background generation finish and
``container.evaluation_worker.drain()`` to run every due evaluation job.

Service methods used by other modules (collaboration / safety call them by these names):
``collaboration_facts(id)``, ``sessions_between(a, b)``, ``on_relationship_blocked(a, b,
reason)``, ``on_user_suspended(user_id)``, ``set_report_quarantine(id)``,
``moderator_evidence(id)``, ``attach_safety(hooks)``, ``on_brief_closed(brief_id)``,
``party_names(rec)``, ``participant_record(user, id)``.

Report additions (read time, see trust.py / reviews.py): ``skillBreakdown`` and ``reliability``
for both participants; ``humanReview`` (latest founder review with the AI score of each reviewed
area) for the founder only. Routes ``GET|PUT /interviews/{id}/review`` (founder only).
Invitations are charged against the founder plan (``billing.consume_interview_request``):
402 ``SUBSCRIPTION_REQUIRED`` once the free allowance is used and no subscription is active,
503 ``SERVICE_UNAVAILABLE`` before any charge while the AI interviewer is not configured
(``GET /interviews/availability``). An invitation that ends without the interview starting gives
the request back (``billing.release_interview_request``) unless
``REFUND_UNSTARTED_INTERVIEW_REQUESTS`` is off.
"""

from __future__ import annotations

from ..core.logs import get_logger
from ..core.ratelimit import RateLimiter
from .evaluation import JOB_NAME as EVALUATION_JOB
from .evaluation import EvaluationWorker
from .reviews import ReportReviewService
from .routes import INTERVIEW_LIMITERS, router
from .service import InterviewService
from .store import EvaluationJobStore, InterviewStore, ReportStore, ReviewStore

__all__ = ["router", "setup"]

log = get_logger("interviews")


def setup(container) -> None:
    for name, (_, limit) in INTERVIEW_LIMITERS.items():
        container.limits.extra.setdefault(name, RateLimiter(name, 60, limit))
    container.interview_store = InterviewStore(container.mongo)
    container.evaluation_jobs = EvaluationJobStore(container.mongo, now=container.now)
    container.report_store = ReportStore(container.mongo)
    container.report_review_store = ReviewStore(container.mongo)
    interviews = InterviewService(
        container, container.interview_store, container.evaluation_jobs, container.report_store
    )
    container.interviews = interviews
    container.evaluation_worker = EvaluationWorker(
        container, interviews, job_backoff_ms=container.overrides.get("evaluation_backoff_ms"),
    )
    container.report_reviews = ReportReviewService(container, interviews, container.report_review_store)

    async def deadlines() -> int:
        # Interview deadlines and leases every 15 seconds (contract Section 25 job table).
        return await interviews.sweep()

    async def retention() -> dict[str, int] | None:
        r = await interviews.purge_retention()
        if r["minimized"] > 0 or r["deleted"] > 0:
            log.info("interview retention applied", **r)
        return None

    container.add_periodic("interview_deadlines", 15, deadlines)
    container.add_periodic("interview_retention", 300, retention)
    # The worker handles (and counts, under the same name) its own crashes.
    container.add_periodic(EVALUATION_JOB, 2, container.evaluation_worker.tick)
    add_hook = getattr(container, "add_shutdown_hook", None)
    if add_hook is not None:
        add_hook(interviews.shutdown)
