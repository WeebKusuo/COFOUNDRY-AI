"""Identity contracts (Sections 14, 18, 22).

Port of ``packages/shared/src/auth.ts``.

Accounts are provisioned by the seed command or the operator only: there is no signup, email
verification or password reset in v3.0. The request/response interfaces (``SessionUser``,
``CsrfData``, ``LoginRequest``, ``LoginData``, ``MeData``) are API models and are defined by the
auth module, not here.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from types import MappingProxyType
from typing import Final, Literal

from ._jscompat import js_trim

__all__ = [
    "ACCOUNT_STATUSES",
    "AccountStatus",
    "ACCOUNT_MODES",
    "AccountMode",
    "PASSWORD_LIMITS",
    "CSRF_HEADER",
    "normalize_email",
]

ACCOUNT_STATUSES: Final = ("active", "suspended", "deletion_pending", "deleted")
AccountStatus = Literal["active", "suspended", "deletion_pending", "deleted"]

ACCOUNT_MODES: Final = ("demo", "pilot")
AccountMode = Literal["demo", "pilot"]

# Section 22: provisioned passwords are 12-128 characters.
PASSWORD_LIMITS: Final[Mapping[str, int]] = MappingProxyType({"min": 12, "max": 128})

CSRF_HEADER: Final = "X-CSRF-Token"


def normalize_email(email: str) -> str:
    """Normalised account key used for lookup and per-account rate limiting (NFKC, trim, lower)."""
    return js_trim(unicodedata.normalize("NFKC", email)).lower()
