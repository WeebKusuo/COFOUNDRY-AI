"""Draining background tasks never spins (the intermittent full-suite hang).

``EmailSender.drain`` and ``InterviewService.idle`` used to loop
``while self._pending: await asyncio.gather(*self._pending)``. Since Python 3.12 ``gather``
completes eagerly when every task is already done, and awaiting a done future does not yield to
the event loop. The tasks leave ``_pending`` through done callbacks, which only run once the loop
gets control, so a drain called after the tasks finished but before their callbacks ran looped
forever on one CPU (the main thread showed up inside ``asyncio.futures._get_loop``).
"""

from __future__ import annotations

import asyncio

import pytest

from cofoundry_api.core.email import EmailSender

MAX_GATHERS = 50


@pytest.fixture
def bounded_gather(monkeypatch):
    """Fails the test (instead of hanging the run) when a drain keeps calling gather()."""
    real = asyncio.gather
    calls = {"n": 0}

    def gather(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] > MAX_GATHERS:
            raise AssertionError("drain loops without yielding to the event loop")
        return real(*args, **kwargs)

    monkeypatch.setattr(asyncio, "gather", gather)
    return calls


async def finished_but_not_discarded(pending: set) -> asyncio.Task:
    """A tracked task that has completed while its ``pending.discard`` callback is still queued."""

    async def work() -> None:
        return None

    task = asyncio.get_running_loop().create_task(work())
    pending.add(task)
    task.add_done_callback(pending.discard)
    await asyncio.sleep(0)  # the task runs and finishes; its done callbacks are only scheduled
    assert task.done() and task in pending  # the state that used to spin
    return task


async def test_email_drain_returns_when_queued_sends_have_already_finished(
        settings_factory, bounded_gather):
    sender = EmailSender(settings_factory().email)
    task = await finished_but_not_discarded(sender._pending)
    await asyncio.wait_for(sender.drain(), 5)
    assert task.done()
    await asyncio.sleep(0)  # the late discard callback is harmless
    assert not sender._pending


async def test_interview_idle_returns_when_background_work_has_already_finished(
        app_ctx, bounded_gather):
    _, c = app_ctx
    task = await finished_but_not_discarded(c.interviews._pending)
    await asyncio.wait_for(c.interviews.idle(), 5)
    assert task.done()
    await asyncio.sleep(0)
    assert not c.interviews._pending


async def test_drain_still_waits_for_work_started_while_draining(settings_factory, bounded_gather):
    sender = EmailSender(settings_factory().email)
    order: list[str] = []

    async def second() -> None:
        await asyncio.sleep(0)
        order.append("second")

    async def first() -> None:
        await asyncio.sleep(0)
        order.append("first")
        nxt = asyncio.get_running_loop().create_task(second())
        sender._pending.add(nxt)
        nxt.add_done_callback(sender._pending.discard)

    t = asyncio.get_running_loop().create_task(first())
    sender._pending.add(t)
    t.add_done_callback(sender._pending.discard)
    await asyncio.wait_for(sender.drain(), 5)
    assert order == ["first", "second"]
