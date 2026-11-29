"""AI provider architecture (port of apps/server/src/ai). See docs/architecture/AI_PROVIDER_ARCHITECTURE.md.

Public API (TS name -> Python name):

* ``invokeCapability`` -> ``invoke_capability(registry, capability, input, *, timeout_ms,
  output_schema, logger, consent, signal=None, validate=None, retry=None, sleep=None)``
* ``AiProviderRegistry`` (``get``, ``is_enabled``, ``all_enabled``, ``disclosed_providers``,
  ``describe``), ``create_ai_registry(settings)``, ``PROVIDER_FACTORIES``, ``GROQ_BASE_URL``
* ``RetryPolicy``, ``NO_RETRY``, ``backoff_delay``, ``worst_case_call_ms``
* schemas (``resume_context_schema`` ...) and checks (``check_turn_policy`` ...) from contracts
* ``ProviderCallError``, ``AiConfigError``; ``AbortController``/``AbortSignal``/``race``
"""

from .abort import AbortController, AbortError, AbortSignal, AbortTimeoutError, race
from .adapters.disabled import DisabledAdapter, create_disabled_adapter
from .adapters.mock import MOCK_MODEL, MockAdapter, create_mock_adapters
from .adapters.openai_compatible import (
    OPENAI_COMPATIBLE_ADAPTER_VERSION,
    OpenAiCompatibleAdapter,
    create_openai_compatible_adapters,
)
from .contracts import (
    REPEAT_SIMILARITY_THRESHOLD,
    AnswerEvaluationSchema,
    CodeReviewSchema,
    CodingTaskSelectionSchema,
    CommunicationEvaluationSchema,
    EnforcedEvidence,
    InterviewTurnOutputSchema,
    PlannedQuestionSchema,
    QuestionPlanOutputSchema,
    ResumeContextSchema,
    TurnQuestionSchema,
    answer_evaluation_schema,
    check_question_plan,
    check_task_selection,
    check_turn_policy,
    code_review_schema,
    coding_task_selection_schema,
    communication_evaluation_schema,
    enforce_evidence,
    filter_resume_context,
    interview_turn_output_schema,
    is_quote_of,
    normalize_for_quote,
    planned_question_schema,
    prompt_similarity,
    question_plan_output_schema,
    resume_context_schema,
    turn_question_schema,
)
from .errors import AiConfigError, ProviderCallError
from .invoke import (
    NO_RETRY,
    RetryPolicy,
    backoff_delay,
    default_sleep,
    invoke_capability,
    worst_case_call_ms,
)
from .prompts import DATA_RULES, FAIRNESS, PROMPT_VERSIONS, SYSTEM, build_messages
from .registry import (
    GROQ_BASE_URL,
    PROVIDER_FACTORIES,
    AiProviderRegistry,
    ProviderFactory,
    create_ai_registry,
)
from .schema import StrictModel, validate_output
from .transport.http_json import (
    HttpJsonTransport,
    create_http_json_transport,
    read_capped,
    read_capped_bytes,
)
from .types import (
    AI_CAPABILITIES,
    INTERVIEWER_CAPABILITIES,
    AdapterOutput,
    AiCapability,
    AiLogger,
    AiProviderSettings,
    AnswerEvaluationInput,
    CallableAdapter,
    CallContext,
    CallMeta,
    CapabilityAdapter,
    CodeReviewInput,
    CodingTaskSelectionInput,
    CommunicationEvaluationInput,
    ConsentProof,
    DimensionDefinitionInput,
    InterviewTurnInput,
    InterviewTurnOutput,
    PlannedQuestion,
    ProviderDescriptor,
    ProviderError,
    ProviderErrorCode,
    ProviderResult,
    QuestionPlanInput,
    QuestionPlanOutput,
    QuestionPlanSlot,
    RequiredSkillInput,
    ResumeContext,
    ResumeContextInput,
    ResumeProject,
    TokenUsage,
    TurnHistoryItem,
    TurnPolicy,
    TurnQuestion,
)

__all__ = [name for name in dir() if not name.startswith("_")]
