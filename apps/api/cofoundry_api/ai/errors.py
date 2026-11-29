"""AI provider errors (port of apps/server/src/ai/errors.ts)."""

from __future__ import annotations

from .types import ProviderErrorCode


class ProviderCallError(Exception):
    """Thrown by adapters/transports; mapped to a ProviderResult error by invoke_capability."""

    def __init__(
        self, code: ProviderErrorCode, message: str, *, retry_after_ms: int | None = None
    ) -> None:
        super().__init__(message)
        self.code: ProviderErrorCode = code
        self.message = message
        #: Provider-suggested wait before retrying (429 Retry-After), when known.
        self.retry_after_ms = retry_after_ms


class AiConfigError(Exception):
    """Invalid AI provider configuration (startup error)."""
