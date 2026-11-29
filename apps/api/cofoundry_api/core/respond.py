"""Response envelope helpers (port of apps/server/src/http/respond.ts).

Every response carries the server-generated ``requestId``:
``{data, requestId}``, ``{data: [...], nextCursor, requestId}`` or ``{error, requestId}``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from bson import ObjectId
from fastapi import Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from .errors import ERROR_STATUS, FieldErrors
from .models import iso


def request_id_of(request: Request) -> str:
    return getattr(request.state, "request_id", None) or "unknown"


def _wire(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(by_alias=True, mode="json")
    if isinstance(value, list):
        return [_wire(v) for v in value]
    if isinstance(value, dict):
        return {k: _wire(v) for k, v in value.items()}
    if isinstance(value, (tuple, set, frozenset)):
        return [_wire(v) for v in value]
    if isinstance(value, datetime):
        return iso(value)
    if isinstance(value, ObjectId):
        return str(value)
    return value


def send_data(request: Request, data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse({"data": _wire(data), "requestId": request_id_of(request)}, status)


def send_list(request: Request, data: list[Any], next_cursor: str | None) -> JSONResponse:
    return JSONResponse(
        {"data": _wire(data), "nextCursor": next_cursor, "requestId": request_id_of(request)}, 200
    )


def no_content() -> Response:
    return Response(status_code=204)


def error_body(request_id: str, code: str, message: str, field_errors: FieldErrors | None = None):
    err: dict[str, Any] = {"code": code, "message": message}
    if field_errors:
        err["fieldErrors"] = field_errors
    return {"error": err, "requestId": request_id}


def send_error(
    request_id: str,
    code: str,
    message: str,
    field_errors: FieldErrors | None = None,
    headers: dict[str, str] | None = None,
    status: int | None = None,
) -> JSONResponse:
    return JSONResponse(
        error_body(request_id, code, message, field_errors),
        status or ERROR_STATUS[code],
        headers=headers,
    )
