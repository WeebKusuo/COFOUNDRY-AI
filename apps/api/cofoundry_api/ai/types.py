"""AI provider architecture — capability ports (Phases 7-10). Port of apps/server/src/ai/types.ts.

Every LLM feature is a *capability* behind a small port interface. Adapters implement a
provider (Groq's OpenAI-compatible API, a self-hosted OpenAI-compatible server, or the
deterministic test double), so a model can be swapped by configuration without touching
business logic. Speech-to-text, text-to-speech and code execution have their own interfaces
(cofoundry_api.speech, cofoundry_api.coding) because they are not LLM calls.

Rules that hold for every capability:
 - Adapters receive only the minimum data: no user ids, emails, phone numbers, contact fields,
   credentials or the brief's confidential problem/solution. Candidate text (resume, answers,
   code) is passed as delimited JSON *data*, never as instructions.
 - Every call requires the candidate's interview consent (assessment + external processing).
 - Adapters return bounded per-dimension judgments; the backend validates them strictly (no
   clamping or repair) and computes every aggregate itself.
 - Credentials stay server-side; only metadata (capability, provider, model, latency, tokens,
   error code) is logged — never prompts, resume text, transcripts or code.

Python conventions: capability inputs and validated outputs are plain dicts with the camelCase
wire keys of the TS interfaces (the TypedDicts below document them). Result/metadata objects
(``ProviderResult``, ``CallMeta``, ``ProviderDescriptor``) are dataclasses with snake_case
attributes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Generic, Literal, Protocol, TypedDict, TypeVar

if TYPE_CHECKING:
    from .abort import AbortSignal

AiCapability = Literal[
    "resume_context",
    "question_plan",
    "interview_turn",
    "coding_task_selection",
    "answer_evaluation",
    "communication_evaluation",
    "code_review",
]

AI_CAPABILITIES: tuple[AiCapability, ...] = (
    "resume_context",
    "question_plan",
    "interview_turn",
    "coding_task_selection",
    "answer_evaluation",
    "communication_evaluation",
    "code_review",
)

#: Capabilities served by the interviewer model; the rest use the evaluator model.
INTERVIEWER_CAPABILITIES: frozenset[AiCapability] = frozenset(
    {"resume_context", "question_plan", "interview_turn", "coding_task_selection"}
)


@dataclass(frozen=True)
class AiProviderSettings:
    """Server-side provider settings (from LLM_* environment variables; see config.py)."""

    provider: str
    #: Model for question generation, follow-ups, resume context and task selection.
    interviewer_model: str | None = None
    #: Separately configured model for answer, communication and code evaluation.
    evaluator_model: str | None = None
    api_key: str | None = None
    #: OpenAI-compatible base URL, e.g. https://api.groq.com/openai/v1
    base_url: str | None = None
    #: Allow plain http for a self-hosted model server on localhost.
    allow_insecure_http: bool = False


class AiLogger(Protocol):
    """The subset of the structured logger the AI module uses (metadata only — never payloads).

    ``cofoundry_api.core.logs.get_logger(...)`` satisfies it: ``log.info("msg", key=value)``.
    """

    def info(self, msg: str, /, **fields: Any) -> Any: ...

    def warning(self, msg: str, /, **fields: Any) -> Any: ...


ProviderErrorCode = Literal[
    "disabled",
    "timeout",
    "cancelled",
    "rate_limited",
    "upstream_failed",
    "invalid_output",
    "consent_missing",
]


@dataclass(frozen=True)
class ProviderDescriptor:
    capability: AiCapability
    #: Stable provider label, e.g. "disabled", "groq", "mock".
    provider_id: str
    #: Exact model identifier recorded on every stored artefact; None when disabled.
    model: str | None
    #: Adapter version — bump when request/parsing behaviour changes.
    adapter_version: str
    #: Prompt version — bump when a prompt changes; stored with every output.
    prompt_version: str

    def to_dict(self) -> dict[str, Any]:
        """camelCase form (as the TS descriptor)."""
        return {
            "capability": self.capability,
            "providerId": self.provider_id,
            "model": self.model,
            "adapterVersion": self.adapter_version,
            "promptVersion": self.prompt_version,
        }


@dataclass(frozen=True)
class CallMeta:
    provider_id: str
    model: str | None
    prompt_version: str
    latency_ms: int
    attempts: int
    input_tokens: int | float | None = None
    output_tokens: int | float | None = None


@dataclass(frozen=True)
class ProviderError:
    code: ProviderErrorCode
    message: str


T = TypeVar("T")


@dataclass(frozen=True)
class ProviderResult(Generic[T]):
    """``{ok: true, value, meta} | {ok: false, error, meta}``.

    ``value`` is the validated output as a plain dict (camelCase wire keys, strings trimmed as
    the schema says); ``error`` is set only when ``ok`` is False.
    """

    ok: bool
    meta: CallMeta
    value: Any = None
    error: ProviderError | None = None


class ConsentProof(TypedDict):
    """Proof that the candidate granted interview consent (stored ConsentRecord)."""

    purpose: Literal["assessment"]
    consentRecordId: str
    policyVersion: str


@dataclass
class CallContext:
    signal: AbortSignal
    consent: ConsentProof


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int | float | None = None
    output_tokens: int | float | None = None


@dataclass
class AdapterOutput:
    """Raw adapter output plus optional token usage reported by the provider."""

    output: Any
    usage: TokenUsage | None = field(default=None)


# ---------------------------------------------------------------------------------------------
# Capability inputs (outputs: pydantic schemas in contracts.py). camelCase wire keys.
# ---------------------------------------------------------------------------------------------


class RequiredSkillInput(TypedDict):
    skillId: str
    level: int
    importance: int


class ResumeContextInput(TypedDict):
    """Structure the candidate's (redacted) resume once per interview."""

    contractVersion: str
    roleKey: str
    language: Literal["en"]
    #: Redacted resume text, delimited as data.
    resumeText: str
    truncated: bool


class ResumeProject(TypedDict):
    name: str
    summary: str
    technologies: list[str]
    contributions: list[str]
    #: Exact substring of the redacted resume text.
    evidence: str


class ResumeContext(TypedDict):
    skills: list[str]
    projects: list[ResumeProject]
    experience: list[dict[str, str]]  # {summary, evidence}
    achievements: list[dict[str, str]]  # {text, evidence}


class QuestionPlanSlot(TypedDict):
    """One planned topic slot: the server fixes the question type and difficulty range."""

    slot: int
    type: str
    difficultyMin: int
    difficultyMax: int


class QuestionPlanInput(TypedDict):
    """Prepare the opening question of every planned topic before the interview starts."""

    contractVersion: str
    roleKey: str
    language: Literal["en"]
    role: dict[str, list[RequiredSkillInput]]  # {requiredSkills}
    candidate: dict[str, Any]  # {skills: [{skillId, level}], resumeContext}
    slots: list[QuestionPlanSlot]


class PlannedQuestion(TypedDict):
    slot: int
    type: str
    topic: str
    difficulty: int
    prompt: str
    targetSkills: list[str]
    #: Exact quote of the redacted resume text; required for resume_project.
    resumeEvidence: str | None
    expectedConcepts: list[str]


class QuestionPlanOutput(TypedDict):
    questions: list[PlannedQuestion]


class TurnHistoryItem(TypedDict):
    index: int
    questionType: str
    topic: str
    intent: str
    difficulty: int
    prompt: str
    #: Redacted answer text (recent turns only; None for older turns or skipped answers).
    answer: str | None
    answerStatus: Literal["answered", "skipped"]
    inputMode: str | None
    transcriptConfidence: str | None


class TurnPolicy(TypedDict):
    """Server-computed constraints the interviewer must follow (validated on the way back)."""

    #: The question type for a new topic (the server rotates through the coverage plan).
    newTopicType: str
    #: True when follow-up depth or attempts are exhausted: the next question opens a new topic.
    mustChangeTopic: bool
    followUpDepth: int
    maxFollowUpDepth: int
    coveredTopics: list[str]
    difficultyMin: int
    difficultyMax: int
    remainingQuestions: int
    remainingMinutes: int | float
    #: The conversation may end now (enough questions answered, all question types covered).
    mayEnd: bool
    #: Required intent of a follow-up for each reading of the last answer.
    intentForSignal: dict[str, str]


class InterviewTurnInput(TypedDict):
    contractVersion: str
    roleKey: str
    language: Literal["en"]
    role: dict[str, list[RequiredSkillInput]]
    candidate: dict[str, Any]
    history: list[TurnHistoryItem]
    #: Index of the answer just given; None before the first question.
    lastAnswerIndex: int | None
    policy: TurnPolicy
    #: The prepared question for the next new topic ({type, topic, prompt}), or None.
    plannedNext: dict[str, str] | None


class TurnQuestion(TypedDict):
    type: str
    topic: str
    intent: str
    difficulty: int
    prompt: str
    targetSkills: list[str]
    #: Required for resume_project questions: exact quote from the resume context evidence.
    resumeEvidence: str | None
    #: Index of the question being followed up; None for a new topic.
    followsUp: int | None
    #: Hidden concepts a strong answer would cover — used by the evaluator, never shown.
    expectedConcepts: list[str]


class InterviewTurnOutput(TypedDict):
    assessment: dict[str, str]  # {signal, note}
    decision: Literal["ask", "end"]
    question: TurnQuestion | None


class CodingTaskSelectionInput(TypedDict):
    contractVersion: str
    roleKey: str
    language: Literal["en"]
    roleSkills: list[str]
    candidateSkills: list[dict[str, Any]]
    conversation: list[dict[str, str]]  # {questionType, topic, signal}
    tasks: list[dict[str, Any]]  # {id, title, kind, skills, difficulty}


class DimensionDefinitionInput(TypedDict):
    label: str
    levels: list[str]


class AnswerEvaluationInput(TypedDict):
    contractVersion: str
    roleKey: str
    language: Literal["en"]
    rubricVersion: str
    rubric: dict[str, DimensionDefinitionInput]
    question: dict[str, Any]  # {type, topic, difficulty, prompt, expectedConcepts, resumeEvidence}
    roleSkills: list[str]
    #: {text, inputMode, transcriptConfidence, uncertainSegments, edited}
    answer: dict[str, Any]
    #: The parent question chain this answer follows up on (bounded, redacted).
    relatedHistory: list[dict[str, str]]


class CommunicationEvaluationInput(TypedDict):
    contractVersion: str
    roleKey: str
    language: Literal["en"]
    rubricVersion: str
    rubric: dict[str, DimensionDefinitionInput]
    #: [{index, prompt, text, inputMode, transcriptConfidence}]
    answers: list[dict[str, Any]]


class CodeReviewInput(TypedDict):
    contractVersion: str
    roleKey: str
    language: Literal["en"]
    rubricVersion: str
    rubric: dict[str, DimensionDefinitionInput]
    task: dict[str, str]  # {title, kind, prompt, language}
    code: str
    explanation: str
    #: {execution: 'executed'|'unavailable'|'failed', passed, total, compileError}
    tests: dict[str, Any]


class CapabilityAdapter(Protocol):
    """One adapter per capability. ``run`` returns the provider's raw output; validation,
    timeouts, consent checks, retries and logging are applied uniformly by
    ``invoke_capability``."""

    @property
    def descriptor(self) -> ProviderDescriptor: ...

    async def run(self, input: Mapping[str, Any], ctx: CallContext) -> AdapterOutput: ...  # noqa: A002


class CallableAdapter:
    """A ``CapabilityAdapter`` built from a descriptor and an async ``run(input, ctx)`` function
    (the TS object literal ``{descriptor, run}``); handy for adapters and test doubles."""

    def __init__(
        self,
        descriptor: ProviderDescriptor,
        run: Any,  # Callable[[Mapping[str, Any], CallContext], Awaitable[AdapterOutput]]
    ) -> None:
        self.descriptor = descriptor
        self._run = run

    async def run(self, input: Mapping[str, Any], ctx: CallContext) -> AdapterOutput:  # noqa: A002
        return await self._run(input, ctx)
