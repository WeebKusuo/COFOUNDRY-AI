"""The production-safe default adapter (port of ai/adapters/disabled.ts)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..errors import ProviderCallError
from ..prompts import PROMPT_VERSIONS
from ..types import AdapterOutput, AiCapability, CallContext, ProviderDescriptor


class DisabledAdapter:
    """Every call fails with ``disabled``, which callers surface as "AI interviewer
    unavailable" — never as a fabricated question, score or report."""

    def __init__(self, capability: AiCapability) -> None:
        self.descriptor = ProviderDescriptor(
            capability=capability,
            provider_id="disabled",
            model=None,
            adapter_version="1",
            prompt_version=PROMPT_VERSIONS[capability],
        )

    async def run(self, input: Mapping[str, Any], ctx: CallContext) -> AdapterOutput:  # noqa: A002, ARG002
        raise ProviderCallError(
            "disabled", f"No provider is configured for {self.descriptor.capability}."
        )


def create_disabled_adapter(capability: AiCapability) -> DisabledAdapter:
    return DisabledAdapter(capability)
