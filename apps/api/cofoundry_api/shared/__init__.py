"""Contract v3.0 constants, API envelope types and pure helpers shared by every API module.

Python port of the TypeScript package ``packages/shared`` (``src/index.ts`` re-exports every
module; so does this package). Names follow Python conventions: constants keep their
UPPER_SNAKE names, functions are snake_case (``normalizeEmail`` -> ``normalize_email``), and
TS union/``as const`` types are ``typing.Literal`` aliases or ``TypedDict`` classes named as in
TS. ``TypedDict`` keys stay camelCase because they are wire and database field names.

Behaviour is identical to the TS helpers, including JavaScript-specific semantics (Math.round,
toFixed, en-IN locale formatting, UTF-16 lengths, WHATWG URL parsing, JS RegExp classes); the
emulation lives in the private ``_jscompat`` module.
"""

from __future__ import annotations

from . import (
    api,
    auth,
    brief,
    collaboration,
    constants,
    interview,
    matching,
    profile,
    redaction,
    report,
    resume,
    rubric,
    safety,
    text,
    url,
)
from .api import *  # noqa: F403
from .auth import *  # noqa: F403
from .brief import *  # noqa: F403
from .collaboration import *  # noqa: F403
from .constants import *  # noqa: F403
from .interview import *  # noqa: F403
from .matching import *  # noqa: F403
from .profile import *  # noqa: F403
from .redaction import *  # noqa: F403
from .report import *  # noqa: F403
from .resume import *  # noqa: F403
from .rubric import *  # noqa: F403
from .safety import *  # noqa: F403
from .text import *  # noqa: F403
from .url import *  # noqa: F403

__all__ = [
    *constants.__all__,
    *api.__all__,
    *text.__all__,
    *url.__all__,
    *auth.__all__,
    *profile.__all__,
    *brief.__all__,
    *resume.__all__,
    *interview.__all__,
    *matching.__all__,
    *rubric.__all__,
    *report.__all__,
    *redaction.__all__,
    *collaboration.__all__,
    *safety.__all__,
]
