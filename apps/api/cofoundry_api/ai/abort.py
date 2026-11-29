"""A small asyncio port of the web ``AbortController`` / ``AbortSignal`` used by the TS code.

Every infrastructure call that took an ``AbortSignal`` in TypeScript takes an optional
``signal: AbortSignal | None`` here, with the same meaning: when the signal aborts, the pending
operation stops and fails with the signal's ``reason``. ``AbortSignal.timeout(ms)`` and
``AbortSignal.any([...])`` behave like their web counterparts (they need a running event loop).
``race(awaitable, signal)`` runs an awaitable until it finishes or the signal aborts (the
awaitable is then cancelled).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, TypeVar

T = TypeVar("T")


class AbortError(Exception):
    """Default abort reason (``DOMException('AbortError')``)."""

    def __init__(self, message: str = "This operation was aborted") -> None:
        super().__init__(message)


class AbortTimeoutError(AbortError):
    """Reason used by ``AbortSignal.timeout`` (``DOMException('TimeoutError')``)."""

    def __init__(self, message: str = "The operation timed out.") -> None:
        super().__init__(message)


class AbortSignal:
    def __init__(self) -> None:
        self.aborted = False
        self.reason: Any = None
        self._listeners: list[Callable[[Any], None]] = []
        self._event: asyncio.Event | None = None

    # -- web API ----------------------------------------------------------------------------

    def add_listener(self, fn: Callable[[Any], None]) -> None:
        """``addEventListener('abort', fn, {once: true})``; ``fn`` receives the reason."""
        if self.aborted:
            return
        self._listeners.append(fn)

    def remove_listener(self, fn: Callable[[Any], None]) -> None:
        try:
            self._listeners.remove(fn)
        except ValueError:
            pass

    def throw_if_aborted(self) -> None:
        if self.aborted:
            raise _as_exception(self.reason)

    async def wait(self) -> Any:
        """Wait until the signal aborts; returns the reason."""
        if self.aborted:
            return self.reason
        if self._event is None:
            self._event = asyncio.Event()
        await self._event.wait()
        return self.reason

    @staticmethod
    def abort_now(reason: Any = None) -> AbortSignal:
        """``AbortSignal.abort(reason)``."""
        s = AbortSignal()
        s._abort(reason if reason is not None else AbortError())
        return s

    @staticmethod
    def timeout(ms: float) -> AbortSignal:
        """``AbortSignal.timeout(ms)``: aborts with ``AbortTimeoutError`` after ``ms``."""
        s = AbortSignal()
        asyncio.get_running_loop().call_later(max(0.0, ms) / 1000, s._abort, AbortTimeoutError())
        return s

    @staticmethod
    def any(signals: Iterable[AbortSignal | None]) -> AbortSignal:
        """``AbortSignal.any(signals)``: aborts with the reason of the first one that aborts."""
        combined = AbortSignal()
        items = [s for s in signals if s is not None]
        for s in items:
            if s.aborted:
                combined._abort(s.reason)
                return combined
        for s in items:
            s.add_listener(combined._abort)
        return combined

    # -- internals --------------------------------------------------------------------------

    def _abort(self, reason: Any = None) -> None:
        if self.aborted:
            return
        self.aborted = True
        self.reason = reason if reason is not None else AbortError()
        listeners, self._listeners = self._listeners, []
        for fn in listeners:
            try:
                fn(self.reason)
            except Exception:  # noqa: BLE001 - a listener must not break abort()
                pass
        if self._event is not None:
            self._event.set()


class AbortController:
    def __init__(self) -> None:
        self.signal = AbortSignal()

    def abort(self, reason: Any = None) -> None:
        self.signal._abort(reason)


def _as_exception(reason: Any) -> BaseException:
    return reason if isinstance(reason, BaseException) else AbortError(str(reason))


def _consume(task: asyncio.Future) -> None:
    if not task.cancelled():
        task.exception()


async def race(awaitable: Awaitable[T], signal: AbortSignal | None) -> T:
    """Await ``awaitable``; if ``signal`` aborts first, cancel it and raise the abort reason."""
    if signal is None:
        return await awaitable
    if signal.aborted:
        if asyncio.iscoroutine(awaitable):
            awaitable.close()
        raise _as_exception(signal.reason)
    task = asyncio.ensure_future(awaitable)
    waiter = asyncio.ensure_future(signal.wait())
    try:
        done, _ = await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
    except BaseException:
        task.cancel()
        waiter.cancel()
        task.add_done_callback(_consume)
        raise
    if task in done:
        waiter.cancel()
        return task.result()
    task.cancel()
    task.add_done_callback(_consume)
    raise _as_exception(signal.reason)
