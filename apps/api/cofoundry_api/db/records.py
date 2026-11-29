"""Typed collection helper (port of apps/server/src/db/record-collection.ts).

Records are ``ApiModel`` subclasses with an ``id`` field (24-hex string). In MongoDB the id is
stored as ``_id: ObjectId``, listed id fields are stored as ObjectIds (so they index and join
like the rest of the schema) and every other field keeps its camelCase alias — documents are
byte-compatible with what the Express server wrote.
"""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..core.models import ApiModel
from .mongo import Mongo
from .transactions import Tx, session_opt

R = TypeVar("R", bound=ApiModel)


def is_duplicate_key(err: BaseException) -> bool:
    return isinstance(err, DuplicateKeyError) or getattr(err, "code", None) == 11000


def _to_oid(v: Any) -> Any:
    if isinstance(v, str) and len(v) == 24:
        try:
            return ObjectId(v)
        except Exception:  # noqa: BLE001
            return v
    return v


class RecordCollection(Generic[R]):
    def __init__(self, mongo: Mongo, name: str, model: type[R], id_fields: tuple[str, ...] = (),
                 omit_if_none: tuple[str, ...] = ()):
        """``id_fields`` are WIRE (camelCase) names of top-level fields holding ids.

        ``omit_if_none`` fields are left OUT of the document when None instead of being stored
        as null. Required for fields under a *sparse* unique index (``seedKey``, ``activeKey``):
        MongoDB indexes an explicit null, so two null values would collide. The Express server
        never wrote these fields when absent.
        """
        self.mongo = mongo
        self.name = name
        self.model = model
        self.id_fields = id_fields
        self.omit_if_none = omit_if_none

    @property
    def col(self):
        return self.mongo.db[self.name]

    def to_doc(self, record: R) -> dict[str, Any]:
        data = record.model_dump(by_alias=True, mode="python")
        rid = data.pop("id")
        doc: dict[str, Any] = {"_id": ObjectId(rid), **data}
        for f in self.id_fields:
            if f in doc:
                doc[f] = _to_oid(doc[f])
        for f in self.omit_if_none:
            if doc.get(f, 0) is None:
                del doc[f]
        return doc

    def from_doc(self, doc: dict[str, Any]) -> R:
        d = dict(doc)
        d["id"] = str(d.pop("_id"))
        for f in self.id_fields:
            v = d.get(f)
            if isinstance(v, ObjectId):
                d[f] = str(v)
        return self.model.model_validate(d)

    def filter(self, q: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in q.items():
            if k == "id":
                out["_id"] = _to_oid(v) if isinstance(v, str) else v
            elif k in self.id_fields and isinstance(v, str):
                out[k] = _to_oid(v)
            else:
                out[k] = v
        return out

    async def insert(self, record: R, tx: Tx | None = None) -> str:
        """'created', 'exists' (same id: idempotent retry) or 'duplicate' (another unique key)."""
        try:
            await self.col.insert_one(self.to_doc(record), **session_opt(tx))
            return "created"
        except DuplicateKeyError:
            if tx is not None and tx.session is not None:
                raise  # the write error aborts the transaction; callers handle it
            same = await self.col.find_one({"_id": ObjectId(record.id)})  # type: ignore[attr-defined]
            return "exists" if same else "duplicate"

    async def find_by_id(self, rid: str, tx: Tx | None = None) -> R | None:
        try:
            _id = ObjectId(rid)
        except Exception:  # noqa: BLE001
            return None
        d = await self.col.find_one({"_id": _id}, **session_opt(tx))
        return self.from_doc(d) if d else None

    async def find_one(self, q: dict[str, Any], tx: Tx | None = None) -> R | None:
        d = await self.col.find_one(self.filter(q), **session_opt(tx))
        return self.from_doc(d) if d else None

    async def find(
        self,
        q: dict[str, Any],
        *,
        sort: list[tuple[str, int]] | None = None,
        limit: int | None = None,
        tx: Tx | None = None,
    ) -> list[R]:
        cursor = self.col.find(self.filter(q), **session_opt(tx))
        if sort:
            cursor = cursor.sort(sort)
        if limit:
            cursor = cursor.limit(limit)
        return [self.from_doc(d) async for d in cursor]

    async def replace(self, nxt: R, expected_rev: int, tx: Tx | None = None) -> R | None:
        """Writes ``nxt`` with rev = expected_rev + 1 only if the stored rev equals expected_rev."""
        doc = self.to_doc(nxt.model_copy(update={"rev": expected_rev + 1}))
        _id = doc.pop("_id")
        res = await self.col.find_one_and_replace(
            {"_id": _id, "rev": expected_rev},
            doc,
            return_document=ReturnDocument.AFTER,
            **session_opt(tx),
        )
        return self.from_doc(res) if res else None

    async def count(self, q: dict[str, Any], tx: Tx | None = None) -> int:
        return await self.col.count_documents(self.filter(q), **session_opt(tx))
