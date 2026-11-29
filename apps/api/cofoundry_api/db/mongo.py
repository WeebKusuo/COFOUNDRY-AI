"""MongoDB connectivity (port of apps/server/src/db/mongo.ts) on PyMongo's native asyncio API.

One ``AsyncMongoClient`` per process; datetimes come back timezone-aware UTC. Indexes are
created by versioned migrations, never implicitly.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from bson import ObjectId
from bson.codec_options import CodecOptions
from datetime import UTC
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

CAPABILITY_COLLECTION = "_capability_checks"


@dataclass
class Mongo:
    client: AsyncMongoClient
    db: AsyncDatabase

    def __getitem__(self, name: str):
        return self.db[name]


def default_db_name(uri: str) -> str:
    path = urlsplit(uri).path.lstrip("/")
    return path.split("/")[0] or "cofoundry"


def connect_mongo(uri: str, db_name: str | None = None, *, app_name: str = "cofoundry-api",
                  server_selection_timeout_ms: int = 10_000) -> Mongo:
    client: AsyncMongoClient = AsyncMongoClient(
        uri,
        tz_aware=True,
        tzinfo=UTC,
        appname=app_name,
        serverSelectionTimeoutMS=server_selection_timeout_ms,
        uuidRepresentation="standard",
    )
    db = client.get_database(
        db_name or default_db_name(uri), codec_options=CodecOptions(tz_aware=True, tzinfo=UTC)
    )
    return Mongo(client=client, db=db)


async def ping_database(mongo: Mongo) -> dict[str, object]:
    started = time.perf_counter()
    try:
        await mongo.db.command("ping")
        return {"ok": True, "latencyMs": round((time.perf_counter() - started) * 1000)}
    except Exception:  # noqa: BLE001 — readiness never exposes driver errors
        return {"ok": False, "latencyMs": round((time.perf_counter() - started) * 1000)}


async def check_transaction_support(mongo: Mongo) -> tuple[bool, str | None]:
    """Proves multi-document transactions actually run (production refuses to start without)."""
    try:
        col = mongo.db[CAPABILITY_COLLECTION]
        names = await mongo.db.list_collection_names(filter={"name": CAPABILITY_COLLECTION})
        if not names:
            await mongo.db.create_collection(CAPABILITY_COLLECTION)
        async with mongo.client.start_session() as session:
            async with await session.start_transaction():
                marker = {"_id": ObjectId()}
                await col.insert_one(marker, session=session)
                await col.delete_one({"_id": marker["_id"]}, session=session)
        return True, None
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)[:200]
