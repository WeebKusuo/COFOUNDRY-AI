"""Interview routes (Phases 7-10). Port of apps/server/src/http/routes/interviews.ts.

Founders create invitations; candidates accept, prepare, take the interview and submit; both
read the report; the founder records a private human review. Every route checks participation
in the service (404 for anyone else); browsers never call AI, speech or execution services
directly. ``POST /interviews/{id}/turns/{n}/audio`` is the only route with a raw (audio) body.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import Field

from ..core.deps import Ctr, require_role, require_user
from ..core.errors import AppError
from ..core.http import API_PREFIX, register_raw_body_route
from ..core.idempotency import Outcome, run_idempotent
from ..core.models import Envelope, ListEnvelope, StrictInput, new_id
from ..core.pagination import PAGE_MAX, decode_cursor, encode_cursor, PagePosition
from ..core.respond import send_data, send_list
from ..shared import (
    AUDIO_CONTENT_TYPES,
    INTERVIEW_CLIENT_HEADER,
    INTERVIEW_CONSENT_POLICY_VERSION,
    INTERVIEW_LIMITS,
    INTERVIEW_STATUSES,
    VERSIONS,
    is_supported_audio_type,
)
from .schemas import (
    EvaluationRetryData,
    HeartbeatData,
    HumanReviewView,
    InterviewAvailability,
    InterviewSessionView,
    InterviewSummary,
    ReportResponse,
    ReviewData,
)

L = INTERVIEW_LIMITS
router = APIRouter(tags=["interviews"])

#: POST /interviews/:id/turns/:n/audio is the only interview route with a raw (audio) body.
INTERVIEW_AUDIO_PATH_PATTERN = (
    re.escape(f"{API_PREFIX}/interviews/") + r"[a-f0-9]{24}/turns/\d{1,2}/audio"
)
register_raw_body_route("POST", INTERVIEW_AUDIO_PATH_PATTERN, tuple(AUDIO_CONTENT_TYPES),
                        L["audioMaxBytes"])

#: Per-user limiters (60-second windows), registered in ``container.limits.extra`` by setup.
INTERVIEW_LIMITERS: dict[str, tuple[str, int]] = {
    "interview_audio": ("interview-audio", 15),
    "interview_speech": ("interview-speech", 40),
    "interview_answer": ("interview-answer", 30),
    "interview_code_run": ("code-run", 6),
    "interview_code_draft": ("code-draft", 30),
}

_OBJECT_ID = re.compile(r"^[a-f0-9]{24}$")
_TURN = re.compile(r"^\d{1,2}$")
_CLIENT = re.compile(r"^[0-9a-f-]{36}$", re.I)


def _not_found() -> AppError:
    return AppError("NOT_FOUND", "The requested resource was not found.")


def valid_id(raw: str) -> str:
    if not _OBJECT_ID.match(raw):
        raise _not_found()
    return raw


def turn_of(raw: str) -> int:
    if not _TURN.match(raw):
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                       field_errors={"params.n": ["Invalid turn."]})
    return int(raw)


def client_id_of(request: Request) -> str | None:
    v = request.headers.get(INTERVIEW_CLIENT_HEADER)
    return v.lower() if v and _CLIENT.match(v) else None


def require_client_id(request: Request) -> str:
    cid = client_id_of(request)
    if not cid:
        raise AppError("BAD_REQUEST", f"Send an {INTERVIEW_CLIENT_HEADER} header (a UUID).")
    return cid


def no_query(request: Request) -> None:
    unknown = [k for k in request.query_params]
    if unknown:
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                       field_errors={f"query.{k}": ["Unknown field."] for k in unknown})


def limiter(name: str):
    def dependency(request: Request) -> None:
        user = require_user(request)
        c = request.app.state.container
        c.limits.get(name).hit(f"{INTERVIEW_LIMITERS[name][0]}:{user.id}")

    return Depends(dependency)


Candidate = require_role("candidate")
Participant = require_role("founder", "candidate")


def _text(n: int, *, min_length: int = 0):
    return Field(max_length=n, min_length=min_length)


# ---------------------------------------------------------------- bodies
class CreateBody(StrictInput):
    brief_id: Annotated[str, Field(pattern=r"^[a-f0-9]{24}$")]
    candidate_user_id: Annotated[str, Field(pattern=r"^[a-f0-9]{24}$")]
    batch_id: Annotated[str, Field(pattern=r"^[a-f0-9]{24}$")]


class EmptyBody(StrictInput):
    pass


class BriefAccessBody(StrictInput):
    confidentiality_acknowledged: Literal[True]
    notice_version: Literal[VERSIONS["confidentialityNotice"]]  # type: ignore[valid-type]


class ConsentItems(StrictInput):
    assessment: bool
    external_ai_processing: bool = Field(alias="external_ai_processing")
    speech_transcription: bool = Field(alias="speech_transcription")


class ConsentBody(StrictInput):
    policy_version: Literal[INTERVIEW_CONSENT_POLICY_VERSION]  # type: ignore[valid-type]
    items: ConsentItems


class AcceptBody(StrictInput):
    brief_version: Annotated[int, Field(ge=1, strict=True)]
    profile_revision: Annotated[int, Field(ge=0, strict=True)]
    consent: ConsentBody


class DeclineBody(StrictInput):
    reason: Annotated[str, _text(L["reasonMaxChars"])] | None = None


class CancelBody(StrictInput):
    reason: Annotated[str, _text(L["reasonMaxChars"], min_length=1)]


class AnswerBody(StrictInput):
    text: Annotated[str, _text(L["answerMaxChars"])]
    input_mode: Literal["voice", "typed"]
    skip: bool | None = None


class FinishBody(StrictInput):
    confirm: Literal[True]


Language = Literal["javascript", "python"]


class CodeRunBody(StrictInput):
    language: Language
    code: Annotated[str, _text(L["codeMaxChars"])]


class CodeDraftBody(StrictInput):
    language: Language
    code: Annotated[str, _text(L["codeMaxChars"])]
    explanation: Annotated[str, _text(L["explanationMaxChars"])] | None = None


class SubmitCodeBody(StrictInput):
    language: Language
    code: Annotated[str, _text(L["codeMaxChars"])]
    explanation: Annotated[str, _text(L["explanationMaxChars"])]
    confirm: Literal[True]


# --- founder human review (Part 3) ---
class AreaReview(StrictInput):
    area: Annotated[str, Field(pattern=r"^(technical|coding|communication|overall|skill:[a-z0-9_-]{1,40})$")]
    verdict: Literal["agree", "disagree", "unsure"]
    human_score: Annotated[int, Field(ge=0, le=100, strict=True)] | None = None
    note: Annotated[str, _text(2_000)] = ""


class AnswerFlag(StrictInput):
    question_index: Annotated[int, Field(ge=0, le=99, strict=True)]
    concern: Literal["score_too_high", "score_too_low", "evidence_misread", "transcription_error",
                     "question_unfair", "other"]
    note: Annotated[str, _text(2_000)] = ""


class ReportReviewBody(StrictInput):
    expected_revision: Annotated[int, Field(ge=0, strict=True)]
    area_reviews: Annotated[list[AreaReview], Field(max_length=40)] = []
    answer_flags: Annotated[list[AnswerFlag], Field(max_length=60)] = []
    overall_note: Annotated[str, _text(4_000)] = ""
    decision: Literal["advance", "hold", "decline"] | None = None


def _dump(body: StrictInput) -> dict[str, Any]:
    return body.model_dump(by_alias=True)


# ---------------------------------------------------------------- OpenAPI documentation
#: Every action on an interview answers with the participant's session view. The error
#: envelope, the X-Interview-Client / CSRF / Idempotency-Key headers, the raw audio body and the
#: WAV responses are documented globally by core/openapi.py.
Session = Envelope[InterviewSessionView]


# ---------------------------------------------------------------- routes
@router.post("/interviews", status_code=201, response_model=Session)
async def create_interview(request: Request, body: CreateBody, c: Ctr, user=require_role("founder")):
    data = _dump(body)

    async def execute(rid: str):
        return Outcome(201, await c.interviews.create(user, data, rid))

    async def replay(rid: str):
        return await c.interviews.get(user, rid, None)

    out = await run_idempotent(store=c.idempotency, request=request, actor_id=user.id,
                               route="POST /interviews", body=data, resource_id=new_id(),
                               execute=execute, replay=replay, now=c.now)
    return send_data(request, out.data, out.status)


_LIST_KEYS = {"role", "briefId", "status", "cursor", "limit"}


@router.get("/interviews", response_model=ListEnvelope[InterviewSummary])
async def list_interviews(request: Request, c: Ctr, user=Participant):
    q = request.query_params
    errors: dict[str, list[str]] = {}
    for k in q:
        if k not in _LIST_KEYS:
            errors[f"query.{k}"] = ["Unknown field."]
    role = q.get("role")
    if role not in ("founder", "candidate"):
        errors["query.role"] = ["Expected one of: 'founder', 'candidate'." if role else "Required."]
    brief_id = q.get("briefId")
    if brief_id is not None and not _OBJECT_ID.match(brief_id):
        errors["query.briefId"] = ["Has an invalid format."]
    status = q.get("status")
    if status is not None and status not in INTERVIEW_STATUSES:
        errors["query.status"] = ["Invalid status."]
    limit = 20
    raw_limit = q.get("limit")
    if raw_limit is not None:
        if not re.fullmatch(r"\d{1,3}", raw_limit) or not 1 <= int(raw_limit) <= PAGE_MAX:
            errors["query.limit"] = [f"Use a whole number between 1 and {PAGE_MAX}."]
        else:
            limit = int(raw_limit)
    cursor = q.get("cursor")
    if cursor is not None and len(cursor) > 200:
        errors["query.cursor"] = ["Invalid cursor."]
    if errors:
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors=errors)
    if role not in user.roles:
        raise AppError("FORBIDDEN", "You do not have this role.")
    pos = decode_cursor(cursor)
    items, nxt = await c.interviews.list(
        user, role, brief_id=brief_id, status=status,
        after=(pos.created_at, pos.id) if pos else None, limit=limit,
    )
    return send_list(request, items, encode_cursor(PagePosition(nxt[0], nxt[1])) if nxt else None)


@router.get("/interviews/availability", response_model=Envelope[InterviewAvailability])
async def availability(request: Request, c: Ctr, user=Participant):
    """Whether interviews can be requested on this server (the AI interviewer is configured).
    Registered before ``/interviews/{iid}``."""
    no_query(request)
    return send_data(request, c.interviews.availability())


@router.get("/interviews/{iid}", response_model=Session)
async def get_interview(request: Request, iid: str, c: Ctr, user=Participant):
    no_query(request)
    return send_data(request, await c.interviews.get(user, valid_id(iid), client_id_of(request)))


@router.post("/interviews/{iid}/brief-access", response_model=Session)
async def brief_access(request: Request, iid: str, body: BriefAccessBody, c: Ctr, user=Candidate):
    return send_data(request, await c.interviews.acknowledge_brief(user, valid_id(iid)))


@router.post("/interviews/{iid}/accept", response_model=Session)
async def accept(request: Request, iid: str, body: AcceptBody, c: Ctr, user=Candidate):
    return send_data(request, await c.interviews.accept(user, valid_id(iid), _dump(body)))


@router.post("/interviews/{iid}/decline", response_model=Session)
async def decline(request: Request, iid: str, body: DeclineBody, c: Ctr, user=Candidate):
    return send_data(request, await c.interviews.decline(user, valid_id(iid), body.reason or ""))


@router.post("/interviews/{iid}/cancel", response_model=Session)
async def cancel(request: Request, iid: str, body: CancelBody, c: Ctr, user=Participant):
    return send_data(request, await c.interviews.cancel(user, valid_id(iid), body.reason))


@router.post("/interviews/{iid}/consent/withdraw", response_model=Session)
async def withdraw_consent(request: Request, iid: str, body: EmptyBody, c: Ctr, user=Candidate):
    return send_data(request, await c.interviews.withdraw_consent(user, valid_id(iid)))


@router.post("/interviews/{iid}/prepare", response_model=Session)
async def prepare(request: Request, iid: str, body: EmptyBody, c: Ctr, user=Candidate):
    return send_data(request, await c.interviews.prepare(user, valid_id(iid)))


@router.post("/interviews/{iid}/start", response_model=Session)
async def start(request: Request, iid: str, body: EmptyBody, c: Ctr, user=Candidate):
    rid = valid_id(iid)
    return send_data(request, await c.interviews.start(user, rid, require_client_id(request)))


@router.post("/interviews/{iid}/attach", response_model=Session)
async def attach(request: Request, iid: str, body: EmptyBody, c: Ctr, user=Candidate):
    rid = valid_id(iid)
    return send_data(request, await c.interviews.attach(user, rid, require_client_id(request)))


@router.post("/interviews/{iid}/heartbeat", response_model=Envelope[HeartbeatData])
async def heartbeat(request: Request, iid: str, body: EmptyBody, c: Ctr, user=Candidate):
    rid = valid_id(iid)
    return send_data(request, await c.interviews.heartbeat(user, rid, require_client_id(request)))


@router.post("/interviews/{iid}/next-question", response_model=Session)
async def next_question(request: Request, iid: str, body: EmptyBody, c: Ctr, user=Candidate):
    return send_data(request, await c.interviews.retry_generation(user, valid_id(iid), client_id_of(request)))


@router.post("/interviews/{iid}/conversation/finish", response_model=Session)
async def finish_conversation(request: Request, iid: str, body: FinishBody, c: Ctr, user=Candidate):
    return send_data(request, await c.interviews.finish_conversation(user, valid_id(iid), client_id_of(request)))


@router.post("/interviews/{iid}/coding/run", response_model=Session)
async def run_code(request: Request, iid: str, body: CodeRunBody, c: Ctr, user=Candidate,
                   _limit=limiter("interview_code_run")):
    return send_data(request, await c.interviews.run_code(
        user, valid_id(iid), client_id_of(request), body.language, body.code))


@router.post("/interviews/{iid}/coding/submit", response_model=Session)
async def submit_code(request: Request, iid: str, body: SubmitCodeBody, c: Ctr, user=Candidate):
    return send_data(request, await c.interviews.submit_code(
        user, valid_id(iid), client_id_of(request),
        {"language": body.language, "code": body.code, "explanation": body.explanation}))


@router.post("/interviews/{iid}/evaluation/retry", response_model=Envelope[EvaluationRetryData])
async def retry_evaluation(request: Request, iid: str, body: EmptyBody, c: Ctr, user=Participant):
    return send_data(request, await c.interviews.retry_evaluation(user, valid_id(iid)))


@router.put("/interviews/{iid}/coding/draft", response_model=Session)
async def save_code(request: Request, iid: str, body: CodeDraftBody, c: Ctr, user=Candidate,
                    _limit=limiter("interview_code_draft")):
    return send_data(request, await c.interviews.save_code(
        user, valid_id(iid), client_id_of(request), body.language, body.code, body.explanation))


@router.post("/interviews/{iid}/turns/{n}/answer", response_model=Session)
async def submit_answer(request: Request, iid: str, n: str, body: AnswerBody, c: Ctr,
                        user=Candidate, _limit=limiter("interview_answer")):
    turn = turn_of(n)
    return send_data(request, await c.interviews.submit_answer(
        user, valid_id(iid), turn, client_id_of(request),
        {"text": body.text, "inputMode": body.input_mode, "skip": body.skip}))


@router.post("/interviews/{iid}/turns/{n}/audio", response_model=Session)
async def upload_audio(request: Request, iid: str, n: str, c: Ctr, user=Candidate,
                       _limit=limiter("interview_audio")):
    """Body: the recording itself (webm, ogg, wav, mp4 or mpeg); never stored."""
    ctype = request.headers.get("content-type")
    if not is_supported_audio_type(ctype):
        raise AppError("VALIDATION_FAILED", "Upload the recording as audio (webm, ogg, wav, mp4 or mpeg).",
                       field_errors={"audio": ["Unsupported audio format."]})
    turn = turn_of(n)
    audio = await request.body()
    if len(audio) > L["audioMaxBytes"]:
        raise AppError("BODY_TOO_LARGE", "The request body is too large.")
    return send_data(request, await c.interviews.transcribe(
        user, valid_id(iid), turn, client_id_of(request), audio, ctype or ""))


def _wav(wav: bytes) -> Response:
    return Response(content=wav, status_code=200, media_type="audio/wav", headers={
        "Content-Security-Policy": "sandbox; default-src 'none'",
    })


@router.get("/interviews/{iid}/turns/{n}/speech")
async def turn_speech(request: Request, iid: str, n: str, c: Ctr, user=Candidate,
                      _limit=limiter("interview_speech")):
    turn = turn_of(n)
    no_query(request)
    return _wav(await c.interviews.speech(user, valid_id(iid), turn))


@router.get("/interviews/{iid}/voice-test")
async def voice_test(request: Request, iid: str, c: Ctr, user=Candidate,
                     _limit=limiter("interview_speech")):
    no_query(request)
    return _wav(await c.interviews.speech(user, valid_id(iid), "voice-test"))


@router.get("/interviews/{iid}/report", response_model=Envelope[ReportResponse])
async def report(request: Request, iid: str, c: Ctr, user=Participant):
    no_query(request)
    return send_data(request, await c.interviews.report(user, valid_id(iid)))


@router.get("/interviews/{iid}/review", response_model=Envelope[ReviewData])
async def get_review(request: Request, iid: str, c: Ctr, user=Participant):
    """Founder's private human review of the report (the candidate gets 404)."""
    no_query(request)
    return send_data(request, await c.report_reviews.get(user, valid_id(iid)))


@router.put("/interviews/{iid}/review", response_model=Envelope[HumanReviewView])
async def put_review(request: Request, iid: str, body: ReportReviewBody, c: Ctr, user=Participant):
    return send_data(request, await c.report_reviews.put(user, valid_id(iid), _dump(body)))
