"""Multi-document atomicity (port of apps/server/src/db/transactions.ts).

Every operation that changes two users' relationship, and EVERY Berry ledger movement, runs
inside ``TransactionRunner.run``. On a replica set it is a real snapshot transaction with
majority write concern: transient write conflicts abort and retry (max 3 attempts) and any
exception rolls every write back. Production refuses to start without transactions.

Callers pass ``tx.session`` (or ``**tx.opt``) to every read and write inside the callback.
Side effects that must only happen once the writes are durable (log lines for audit events,
notifications) are registered with ``tx.after_commit(fn)``: they run after a successful commit,
once, and are discarded when the attempt aborts or is retried.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from pymongo.errors import PyMongoError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from ..core.errors import AppError
from ..core.logs import get_logger
from .mongo import Mongo

T = TypeVar("T")
#: Commit retries for an unknown commit result (the commit is idempotent).
TRANSACTION_MAX_ATTEMPTS = 3
#: Whole-transaction retries for write conflicts. Higher than the Express server's 3: hot
#: accounts (one founder funding several agreements at once) conflict legitimately; each retry
#: re-reads and re-checks every condition, so retrying is always safe.
TRANSIENT_MAX_ATTEMPTS = 10

log = get_logger("db")


@dataclass(frozen=True)
class Tx:
    session: Any | None
    _after_commit: list[Callable[[], Any]] = field(
        default_factory=list, compare=False, repr=False
    )

    @property
    def opt(self) -> dict[str, Any]:
        """Keyword arguments for driver calls: ``{'session': s}`` only when transactional."""
        return {"session": self.session} if self.session is not None else {}

    def after_commit(self, fn: Callable[[], Any]) -> None:
        """Runs ``fn`` once this transaction has committed (never for an aborted or retried
        attempt). Without a transaction (``NO_TX``) the writes are already applied: run now."""
        if self.session is None:
            _run_hook(fn)
        else:
            self._after_commit.append(fn)

    def _committed(self) -> None:
        hooks, self._after_commit[:] = list(self._after_commit), []
        for fn in hooks:
            _run_hook(fn)


def _run_hook(fn: Callable[[], Any]) -> None:
    try:
        fn()
    except Exception:  # noqa: BLE001 — a failed side effect never undoes a committed write
        log.warning("after-commit hook failed", exc_info=True)


NO_TX = Tx(session=None)


def session_opt(tx: Tx | None) -> dict[str, Any]:
    return tx.opt if tx is not None else {}


def _has_label(err: BaseException, label: str) -> bool:
    fn = getattr(err, "has_error_label", None)
    return bool(fn and fn(label))


class TransactionRunner:
    def __init__(self, mongo: Mongo, *, atomic: bool):
        self.mongo = mongo
        self.atomic = atomic

    async def run(self, fn: Callable[[Tx], Awaitable[T]]) -> T:
        if not self.atomic:
            return await fn(NO_TX)
        last: BaseException | None = None
        for attempt in range(1, TRANSIENT_MAX_ATTEMPTS + 1):
            async with self.mongo.client.start_session() as session:
                try:
                    await session.start_transaction(
                        read_concern=ReadConcern("snapshot"),
                        write_concern=WriteConcern(w="majority"),
                    )
                    tx = Tx(session=session)  # fresh per attempt: a retry drops old hooks
                    result = await fn(tx)
                    commit_attempt = 1
                    while True:
                        try:
                            await session.commit_transaction()
                            break
                        except PyMongoError as err:
                            if commit_attempt < TRANSACTION_MAX_ATTEMPTS and _has_label(
                                err, "UnknownTransactionCommitResult"
                            ):
                                commit_attempt += 1
                                continue
                            raise
                    tx._committed()
                    return result
                except BaseException as err:
                    last = err
                    if session.in_transaction:
                        try:
                            await session.abort_transaction()
                        except PyMongoError:
                            pass
                    transient = isinstance(err, PyMongoError) and _has_label(
                        err, "TransientTransactionError"
                    )
                    if transient and attempt < TRANSIENT_MAX_ATTEMPTS:
                        log.debug("transaction write conflict; retrying", attempt=attempt)
                        # jittered exponential backoff so contenders stop colliding
                        await asyncio.sleep(random.uniform(0, min(0.2, 0.005 * 2**attempt)))
                        continue
                    if transient:
                        log.warning("transaction kept conflicting; giving up", attempts=attempt)
                        raise AppError(
                            "VERSION_CONFLICT",
                            "This changed at the same time as another request. Try again.",
                        ) from err
                    raise
        assert last is not None
        raise last
