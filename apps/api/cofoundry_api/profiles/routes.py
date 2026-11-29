"""Section 18 profile routes (port of apps/server/src/http/routes/profiles.ts).

All require a signed-in session (deny-by-default in v1).
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Request

from ..core.deps import Ctr, CurrentUser, require_role
from ..core.errors import AppError
from ..core.models import Envelope
from ..core.respond import send_data
from ..shared import discovery_gaps, discovery_requirement_message
from .models import (
    CandidateProfileBody,
    CandidateProfileData,
    FounderProfileBody,
    FounderProfileData,
    ProfilePublic,
)
from .service import gaps_input

router = APIRouter(tags=["profiles"])

_OBJECT_ID = re.compile(r"^[a-f0-9]{24}$")


def check_discovery(body: CandidateProfileBody) -> None:
    """Section 03: discovery needs every non-project field and the disclosure consent."""
    if not body.discovery_enabled:
        return
    gaps = discovery_gaps(gaps_input(body, body.discovery_consent))  # type: ignore[arg-type]
    if gaps:
        raise AppError(
            "VALIDATION_FAILED",
            "Some fields are invalid.",
            field_errors={f"body.{g}": [discovery_requirement_message(g)] for g in gaps},
        )


@router.get("/candidate/profile", response_model=Envelope[CandidateProfileData])
async def get_candidate_profile(request: Request, c: Ctr, user=require_role("candidate")):
    return send_data(request, await c.profiles.get_candidate(user))


@router.put("/candidate/profile", response_model=Envelope[CandidateProfileData])
async def put_candidate_profile(
    request: Request, body: CandidateProfileBody, c: Ctr, user=require_role("candidate")
):
    check_discovery(body)
    return send_data(request, await c.profiles.update_candidate(user, body))


@router.get("/founder/profile", response_model=Envelope[FounderProfileData])
async def get_founder_profile(request: Request, c: Ctr, user=require_role("founder")):
    return send_data(request, await c.profiles.get_founder(user))


@router.put("/founder/profile", response_model=Envelope[FounderProfileData])
async def put_founder_profile(
    request: Request, body: FounderProfileBody, c: Ctr, user=require_role("founder")
):
    return send_data(request, await c.profiles.update_founder(user, body))


@router.get("/profiles/{user_id}", response_model=Envelope[ProfilePublic])
async def get_public_profile(request: Request, user_id: str, user: CurrentUser, c: Ctr):
    # A malformed id is indistinguishable from an unknown one (no existence probing).
    if not _OBJECT_ID.match(user_id):
        raise AppError("NOT_FOUND", "The requested resource was not found.")
    return send_data(request, await c.profiles.get_public(user, user_id))
