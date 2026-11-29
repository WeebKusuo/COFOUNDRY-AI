"""Audit events inside a transaction reach the log only after the commit (audit L17)."""

from __future__ import annotations

import pytest
from pymongo.errors import PyMongoError

from cofoundry_api.db.transactions import NO_TX
from tests.core.logcapture import capture_logs


def audit_lines(logs, action: str) -> list[dict]:
    return [r for r in logs.records if r.get("event") == f"audit.{action}"]


async def record(c, tx, action: str):
    await c.audit.record(actor_id=None, action=action, target_type="test", target_id="t1",
                         metadata={"amount": 400}, tx=tx)


async def test_a_rolled_back_transaction_logs_no_audit_event(app_ctx):
    _, c = app_ctx

    async def fails(tx):
        await record(c, tx, "test.rolled_back")
        raise RuntimeError("later step failed")

    with capture_logs("cofoundry.audit") as logs:
        with pytest.raises(RuntimeError):
            await c.tx.run(fails)
    assert audit_lines(logs, "test.rolled_back") == []
    assert await c.mongo.db["audit_events"].count_documents({"action": "test.rolled_back"}) == 0


async def test_a_retried_transaction_logs_its_audit_event_once(app_ctx):
    _, c = app_ctx
    attempts = 0

    async def conflicts_once(tx):
        nonlocal attempts
        attempts += 1
        await record(c, tx, "test.committed")
        if attempts == 1:
            err = PyMongoError("WriteConflict")
            err._add_error_label("TransientTransactionError")
            raise err
        return "done"

    with capture_logs("cofoundry.audit") as logs:
        assert await c.tx.run(conflicts_once) == "done"
    assert attempts == 2
    (line,) = audit_lines(logs, "test.committed")
    assert line["meta_amount"] == 400 and line["targetType"] == "test" and line["auditId"]
    assert await c.mongo.db["audit_events"].count_documents({"action": "test.committed"}) == 1


async def test_events_without_a_transaction_are_logged_immediately(app_ctx):
    _, c = app_ctx
    with capture_logs("cofoundry.audit") as logs:
        await record(c, None, "test.direct")
        await record(c, NO_TX, "test.no_tx")
    assert len(audit_lines(logs, "test.direct")) == 1
    assert len(audit_lines(logs, "test.no_tx")) == 1


async def test_a_failing_after_commit_hook_never_undoes_the_commit(app_ctx):
    _, c = app_ctx
    ran: list[str] = []

    async def body(tx):
        tx.after_commit(lambda: (_ for _ in ()).throw(ValueError("hook broke")))
        tx.after_commit(lambda: ran.append("second hook"))
        await record(c, tx, "test.hooks")

    with capture_logs("cofoundry.db", "cofoundry.audit") as logs:
        await c.tx.run(body)
    assert ran == ["second hook"]
    assert len(audit_lines(logs, "test.hooks")) == 1
    assert any(r["msg"] == "after-commit hook failed" for r in logs.records)
    assert await c.mongo.db["audit_events"].count_documents({"action": "test.hooks"}) == 1
