"""Keyset pagination (port of apps/server/src/http/pagination.ts).

Opaque cursor ordered by createdAt then _id (newest first), default 20, max 50. The cursor
encodes only a position, never filters or user data; its format is identical to the Express
server's (base64url JSON ``[isoCreatedAt, hexId]``) so cursors stay valid across the migration.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any

from bson import ObjectId
from fastapi import Query

from .errors import AppError
from .models import OBJECT_ID_RE, iso, parse_iso

PAGE_DEFAULT = 20
PAGE_MAX = 50


@dataclass(frozen=True)
class PagePosition:
    created_at: datetime
    id: str


@dataclass(frozen=True)
class PageRequest:
    after: PagePosition | None
    limit: int


def encode_cursor(position: PagePosition | None) -> str | None:
    if position is None:
        return None
    raw = json.dumps([iso(position.created_at), position.id], separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("utf-8")).rstrip(b"=").decode("ascii")


def _invalid() -> AppError:
    return AppError(
        "VALIDATION_FAILED",
        "Some fields are invalid.",
        field_errors={"query.cursor": ["Invalid cursor."]},
    )


def decode_cursor(cursor: str | None) -> PagePosition | None:
    if cursor is None or cursor == "":
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode("utf-8")
        parsed = json.loads(raw)
        if (
            isinstance(parsed, list)
            and len(parsed) == 2
            and all(isinstance(p, str) for p in parsed)
            and OBJECT_ID_RE.match(parsed[1])
        ):
            return PagePosition(parse_iso(parsed[0]), parsed[1])
    except (ValueError, OverflowError, UnicodeDecodeError, json.JSONDecodeError):
        pass
    raise _invalid()


CursorParam = Annotated[str | None, Query(max_length=200)]
LimitParam = Annotated[int | None, Query(ge=1, le=PAGE_MAX)]


def page_request(cursor: str | None, limit: int | None) -> PageRequest:
    return PageRequest(after=decode_cursor(cursor), limit=limit or PAGE_DEFAULT)


def page_filter(after: PagePosition | None) -> dict[str, Any]:
    """Newest-first keyset filter over (createdAt, _id)."""
    if after is None:
        return {}
    return {
        "$or": [
            {"createdAt": {"$lt": after.created_at}},
            {"createdAt": after.created_at, "_id": {"$lt": ObjectId(after.id)}},
        ]
    }


def split_page(rows: list[Any], limit: int, position_of) -> tuple[list[Any], str | None]:
    """Given up to limit+1 rows, returns (page, nextCursor)."""
    if len(rows) > limit:
        page = rows[:limit]
        return page, encode_cursor(position_of(page[-1]))
    return rows, None
