"""Pydantic conventions shared by every module.

* Python attributes are snake_case; the wire format AND the MongoDB documents use the same
  camelCase names as the Express server (so existing data stays readable). ``ApiModel``
  handles the aliasing; always dump with ``by_alias=True`` (``to_wire`` / ``to_doc`` do).
* Request bodies use ``StrictInput``: unknown fields are rejected (422 "Unknown field."), never
  silently dropped — the same rule as the zod ``strictObject`` schemas.
* ``UtcDateTime`` serialises exactly like JavaScript's ``Date.toISOString()``
  (``2026-01-02T03:04:05.678Z``). Hashes over canonical JSON (sprint terms, idempotency bodies)
  depend on this, so never format datetimes another way on the wire.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Annotated, Any, Generic, TypeVar

from bson import ObjectId
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    PlainSerializer,
    StringConstraints,
)
from pydantic.alias_generators import to_camel

OBJECT_ID_RE = re.compile(r"^[a-f0-9]{24}$")


def utcnow() -> datetime:
    """Current time, millisecond precision (what MongoDB stores), timezone-aware UTC."""
    now = datetime.now(UTC)
    return now.replace(microsecond=(now.microsecond // 1000) * 1000)


def as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    try:
        return dt.astimezone(UTC)
    except OverflowError:
        # "0001-01-01T00:00:00+01:00" is before year 1 in UTC. A ValueError is what pydantic
        # (422) and the callers that parse client input (cursors...) treat as invalid input.
        raise ValueError("Date-time is out of range.") from None


def iso(dt: datetime | None) -> str | None:
    """JavaScript ``toISOString()`` format."""
    if dt is None:
        return None
    dt = as_utc(dt)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def parse_iso(value: str) -> datetime:
    """Parses an ISO-8601 timestamp; naive values are UTC."""
    v = value.strip()
    if v.endswith("Z") or v.endswith("z"):
        v = v[:-1] + "+00:00"
    return as_utc(datetime.fromisoformat(v))


def _to_utc(v: Any) -> Any:
    if isinstance(v, datetime):
        return as_utc(v)
    return v


UtcDateTime = Annotated[
    datetime,
    AfterValidator(as_utc),
    PlainSerializer(lambda d: iso(d), return_type=str, when_used="json"),
]


def _oid_str(v: Any) -> Any:
    if isinstance(v, ObjectId):
        return str(v)
    return v


ObjectIdStr = Annotated[
    str,
    BeforeValidator(_oid_str),
    StringConstraints(pattern=r"^[a-f0-9]{24}$"),
]


def new_id() -> str:
    return str(ObjectId())


def is_object_id(value: object) -> bool:
    return isinstance(value, str) and bool(OBJECT_ID_RE.match(value))


def oid(value: str) -> ObjectId:
    return ObjectId(value)


class ApiModel(BaseModel):
    """Output/record model: snake_case in Python, camelCase on the wire and in MongoDB."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        from_attributes=True,
        ser_json_timedelta="float",
    )

    def to_wire(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True, mode="json")


class StrictInput(ApiModel):
    """Request body/query model: unknown fields are a validation error."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=False,
        extra="forbid",
        str_strip_whitespace=False,
    )


T = TypeVar("T")


class Envelope(BaseModel, Generic[T]):
    """``{data, requestId}`` — documentation model for every success response."""

    data: T
    requestId: str


class ListEnvelope(BaseModel, Generic[T]):
    data: list[T]
    nextCursor: str | None
    requestId: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    fieldErrors: dict[str, list[str]] | None = None


class ErrorEnvelope(BaseModel):
    error: ErrorDetail
    requestId: str
