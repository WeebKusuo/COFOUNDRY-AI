"""Append-only audit trail (port of apps/server/src/audit/audit.ts, widened).

Events reference users by id only and never carry message, note, answer, URL, contact,
credential or banking content. There is no update or delete path. Besides the collaboration
and moderation events of Phases 11-14, the migration records security events (sign-in, MFA,
password and session changes), every Berry ledger movement, payment state changes,
negotiation steps, subscription changes and administrative actions.

Each event is ALSO written to the structured log (component ``audit``) so the centralised log
pipeline sees security events in real time; the collection is the durable record. Events
recorded inside a transaction are logged only AFTER it commits (``Tx.after_commit``): a rolled
back or retried attempt never shows up in the log, and a retried one shows up once.
"""

from __future__ import annotations

from typing import Any

from ..db.mongo import Mongo
from ..db.records import RecordCollection
from ..db.transactions import Tx
from .logs import get_logger, redact, request_id_var
from .models import ApiModel, ObjectIdStr, UtcDateTime, new_id, utcnow

AUDIT_COLLECTION = "audit_events"
Scalar = str | int | float | bool | None

log = get_logger("audit")


class AuditEventRecord(ApiModel):
    id: ObjectIdStr
    actor_id: ObjectIdStr | None
    action: str
    target_type: str
    target_id: str
    request_id: str | None
    time: UtcDateTime
    metadata: dict[str, Scalar]


class AuditLog:
    def __init__(self, mongo: Mongo, now=utcnow):
        self.col = RecordCollection(mongo, AUDIT_COLLECTION, AuditEventRecord, ("actorId",))
        self._now = now

    async def record(
        self,
        *,
        actor_id: str | None,
        action: str,
        target_type: str,
        target_id: str,
        metadata: dict[str, Scalar] | None = None,
        request_id: str | None = None,
        tx: Tx | None = None,
        level: str = "info",
    ) -> AuditEventRecord:
        meta: dict[str, Scalar] = {
            k: v for k, v in (metadata or {}).items() if isinstance(v, (str, int, float, bool))
            or v is None
        }
        event = AuditEventRecord(
            id=new_id(),
            actor_id=actor_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            request_id=request_id or request_id_var.get(),
            time=self._now(),
            metadata=meta,
        )
        await self.col.insert(event, tx)
        # Redact BEFORE prefixing, so a metadata key like "token" is judged by its own name.
        log_meta = {f"meta_{k}": v for k, v in redact(meta).items()}
        emit = getattr(log, level)
        fields = {"event": f"audit.{action}", "actorId": actor_id, "targetType": target_type,
                  "targetId": target_id, "auditId": event.id, **log_meta}
        if tx is not None:
            tx.after_commit(lambda: emit(action, **fields))
        else:
            emit(action, **fields)
        return event

    async def list_for_target(self, target_type: str, target_id: str) -> list[AuditEventRecord]:
        return await self.col.find(
            {"targetType": target_type, "targetId": target_id}, sort=[("time", 1), ("_id", 1)]
        )

    async def list_recent(
        self, *, limit: int = 50, action_prefix: str | None = None, before: Any = None
    ) -> list[AuditEventRecord]:
        q: dict[str, Any] = {}
        if action_prefix:
            q["action"] = {"$regex": "^" + _escape(action_prefix)}
        if before is not None:
            q["time"] = {"$lt": before}
        return await self.col.find(q, sort=[("time", -1), ("_id", -1)], limit=limit)


def _escape(s: str) -> str:
    import re

    return re.escape(s)
