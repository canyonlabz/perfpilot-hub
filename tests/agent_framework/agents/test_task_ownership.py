"""Exercise the Orchestrator's owner-filtered SQL without a PostgreSQL server."""

import json
import sqlite3
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from agents.orchestrator import agent as orch
from agents.orchestrator.tools import wait_for_specialist as wait
from services import subscriptions


@pytest.fixture
def task_db(monkeypatch):
    # SQLite treats PostgreSQL placeholders $1 and $2 as named parameters.
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE agent_sessions (session_id TEXT PRIMARY KEY, user_id TEXT);
        CREATE TABLE agent_tasks (
            task_id TEXT PRIMARY KEY, session_id TEXT, agent_name TEXT,
            status TEXT, test_run_id TEXT, thread_id TEXT, result TEXT, error TEXT,
            submitted_at TEXT, started_at TEXT, completed_at TEXT
        );
        INSERT INTO agent_sessions VALUES ('original', 'owner'), ('other', 'visitor');
    """)
    task_id = str(uuid4())
    db.execute("""
        INSERT INTO agent_tasks (task_id, session_id, agent_name, status, result)
        VALUES (?, 'original', 'execution-agent', 'completed', ?)
    """, (task_id, json.dumps({"reply": "finished"})))

    db.execute("""
        INSERT INTO agent_tasks (task_id, session_id, agent_name, status)
        VALUES (?, 'other', 'execution-agent', 'completed')
    """, (str(uuid4()),))

    async def fetchrow(sql, requested, user_id):
        return db.execute(sql, {"1": str(requested), "2": user_id}).fetchone()

    conn = AsyncMock()
    conn.fetchrow.side_effect = fetchrow
    connect = AsyncMock(return_value=conn)
    monkeypatch.setattr(orch, "_get_standalone_conn", connect)
    monkeypatch.setattr(orch, "_caller_identity", {"session_id": "new-session"})
    monkeypatch.setattr(wait, "_budget", lambda _: (1, 0))
    monkeypatch.setattr(subscriptions, "_in_turn_consumers", set())
    monkeypatch.setattr(subscriptions, "_in_turn_released", set())
    try:
        yield task_id, connect
    finally:
        db.close()


@pytest.mark.parametrize("tool", [orch.check_task_status, wait.wait_for_specialist])
@pytest.mark.parametrize("source", ["web_ui", "a2a"])
@pytest.mark.parametrize("caller", ["owner", "visitor", None])
async def test_only_owner_can_read_across_sessions(task_db, tool, source, caller, monkeypatch):
    task_id, connect = task_db
    # An unrelated live Web UI identity must never authorize an A2A read.
    orch._caller_identity["user_id"] = caller if source == "web_ui" else "owner"
    monkeypatch.setenv("PERFPILOT_AGENT_USER_ID", "owner")
    source_token = orch.agent_request_source_var.set(source)
    user_token = orch.agent_user_id_var.set(caller if source == "a2a" else None)
    try:
        result = json.loads(await tool("execution-agent", task_id))
        if caller == "owner":
            assert result["ok"] is True
            assert result["session_id"] == "original"
            assert result["result"] == {"reply": "finished"}
        else:
            assert result == {
                "ok": False,
                "error": {"type": "NotFound", "message": f"Task {task_id} not found."},
            }
        if caller is None:
            connect.assert_not_awaited()
        else:
            connect.assert_awaited_once()
            connect.return_value.close.assert_awaited_once()
    finally:
        orch.agent_user_id_var.reset(user_token)
        orch.agent_request_source_var.reset(source_token)


async def test_wait_refresh_keeps_original_caller(task_db, monkeypatch):
    task_id, _ = task_db
    orch._caller_identity["user_id"] = "owner"
    callers = []

    async def read(requested, user_id):
        assert str(requested) == task_id
        callers.append(user_id)
        orch._caller_identity["user_id"] = "visitor"
        return {"task_id": requested, "status": "input_required"}

    monkeypatch.setattr(orch, "_standalone_get_task", read)
    result = json.loads(await wait.wait_for_specialist("execution-agent", task_id))
    assert result["status"] == "input_required"
    assert callers == ["owner", "owner"]
