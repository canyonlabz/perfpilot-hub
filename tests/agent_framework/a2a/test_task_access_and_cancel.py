"""Exercise the public bindings with real middleware and isolated task workers."""

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

import a2a_server
from a2a_protocol.server.helpers.wait import wait_for_task_settled
from services import task_executor
from stores import session_store, task_store


def make_task():
    now = datetime.now(timezone.utc)
    return task_store.AgentTask(
        task_id=uuid4(), session_id=uuid4(), agent_name="orchestrator",
        status="running", payload={"_a2a_v1_context_id": "private-context"},
        submitted_at=now, updated_at=now,
    )


@pytest.fixture
def api(monkeypatch):
    task = make_task()
    owner = SimpleNamespace(session_id=task.session_id, user_id="alice", external_session_id=None)

    async def create_session(**kwargs):
        return SimpleNamespace(session_id=uuid4(), **kwargs)

    async def lookup(task_id, user_id):
        return task if task_id == task.task_id and user_id == owner.user_id else None

    monkeypatch.setattr(session_store, "get_session", AsyncMock(return_value=owner))
    monkeypatch.setattr(session_store, "touch_session", AsyncMock())
    monkeypatch.setattr(session_store, "create_session", create_session)
    monkeypatch.setattr(task_store, "get_owned_task", AsyncMock(side_effect=lookup))
    monkeypatch.setattr(task_store, "append_resume_message", AsyncMock())
    monkeypatch.setattr(task_executor, "cancel_task", AsyncMock())
    monkeypatch.setattr(task_executor, "subscribe", AsyncMock())
    monkeypatch.setattr(a2a_server, "_require_enabled_agent", AsyncMock())
    return task, httpx.ASGITransport(app=a2a_server.create_app())


@pytest.mark.parametrize("binding", ["rest", "rpc"])
@pytest.mark.parametrize("operation", [
    "GetTask", "CancelTask", "SubscribeToTask", "SendMessage", "SendStreamingMessage",
])
async def test_foreign_session_cannot_access_task(api, binding, operation):
    task, transport = api
    tid = str(task.task_id)
    headers = {"X-PerfPilot-Token": "bob", "X-Session-Id": str(task.session_id)}
    params = {"id": tid}
    if operation.startswith("Send"):
        params = {"message": {
            "taskId": tid, "messageId": str(uuid4()), "contextId": "other",
            "role": "ROLE_USER", "parts": [{"text": "answer"}],
        }}
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers) as client:
        if binding == "rpc":
            response = await client.post("/a2a/v1", json={
                "jsonrpc": "2.0", "id": "1", "method": operation, "params": params,
            })
            assert response.json()["error"]["code"] == -32001
        else:
            verb, path = {
                "GetTask": ("GET", f"/tasks/{tid}"),
                "CancelTask": ("POST", f"/tasks/{tid}:cancel"),
                "SubscribeToTask": ("GET", f"/tasks/{tid}:subscribe"),
                "SendMessage": ("POST", "/message:send"),
                "SendStreamingMessage": ("POST", "/message:stream"),
            }[operation]
            response = await client.request(verb, path, json=params)
            assert response.status_code == 404
    assert "private-context" not in response.text
    task_store.get_owned_task.assert_awaited_once_with(task.task_id, "bob")
    task_store.append_resume_message.assert_not_awaited()
    task_executor.cancel_task.assert_not_awaited()
    task_executor.subscribe.assert_not_awaited()
    session_store.touch_session.assert_not_awaited()


async def test_owner_can_use_new_session(api):
    task, transport = api
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(f"/tasks/{task.task_id}", headers={"X-PerfPilot-Token": "alice"})
    assert response.json()["contextId"] == "private-context"


@pytest.mark.parametrize("binding", ["rest", "rpc"])
async def test_owner_cancels_via_shared_executor(api, binding):
    task, transport = api
    tid = str(task.task_id)
    headers = {"X-PerfPilot-Token": "alice", "X-Session-Id": str(task.session_id)}

    async def cancel(task_id, user_id, *, reason):
        assert (task_id, user_id) == (task.task_id, "alice")
        task.status = "cancelled"

    task_executor.cancel_task.side_effect = cancel
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers) as client:
        if binding == "rpc":
            response = await client.post("/a2a/v1", json={
                "jsonrpc": "2.0", "id": "1", "method": "CancelTask", "params": {"id": tid},
            })
            result = response.json()["result"]
        else:
            response = await client.post(f"/tasks/{tid}:cancel")
            result = response.json()
    assert result["status"]["state"] == "TASK_STATE_CANCELED"
    task_executor.cancel_task.assert_awaited_once()
    session_store.touch_session.assert_awaited_once_with(task.session_id)


async def test_blocking_send_waits_for_parent_after_child_cancel(monkeypatch):
    task = make_task()
    final = replace(task, status="cancelled")
    monkeypatch.setattr(task_store, "get_task", AsyncMock(side_effect=[task, task, final]))
    queue = asyncio.Queue()
    for tid in (uuid4(), task.task_id):
        queue.put_nowait(SimpleNamespace(task_id=str(tid), status="cancelled"))
    assert await asyncio.wait_for(wait_for_task_settled(task.task_id, queue), 2) is final


async def test_cancel_stops_workers_and_emits_child_before_parent(monkeypatch):
    parent = make_task()
    child = replace(parent, task_id=uuid4(), parent_task_id=parent.task_id, agent_name="script-agent")
    rows = {t.task_id: t for t in (parent, child)}
    started = asyncio.Queue()

    async def dispatch(task, common):
        started.put_nowait(task.task_id)
        await asyncio.Event().wait()

    cancelled = [replace(t, status="cancelled", error={"reason": "stop"}) for t in (child, parent)]
    monkeypatch.setattr(task_store, "get_task", AsyncMock(side_effect=rows.get))
    monkeypatch.setattr(task_store, "cancel_owned_task", AsyncMock(side_effect=[cancelled, []]))
    monkeypatch.setattr(task_store, "mark_cancelled", AsyncMock(return_value=False))
    monkeypatch.setattr(task_executor.hitl_gates, "enforce_at_task_start", AsyncMock(return_value=None))
    monkeypatch.setattr(task_executor, "_dispatch_agent", dispatch)
    monkeypatch.setattr(task_executor, "_broadcast", AsyncMock())
    workers = [asyncio.create_task(task_executor.execute_task(tid)) for tid in rows]
    try:
        for _ in workers:
            await asyncio.wait_for(started.get(), 2)
        for _ in range(2):
            await task_executor.cancel_task(parent.task_id, "alice", reason="stop")
        await asyncio.wait_for(asyncio.gather(*workers, return_exceptions=True), 2)
        assert all(w.cancelled() for w in workers)
        assert not rows.keys() & task_executor._active_runs.keys()
        events = [c.args[1] for c in task_executor._broadcast.await_args_list]
        assert [(e.task_id, e.status) for e in events if e.status != "running"] == [
            (str(child.task_id), "cancelled"), (str(parent.task_id), "cancelled"),
        ]
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)


async def test_lost_completion_race_does_not_emit_success(monkeypatch):
    task = make_task()
    monkeypatch.setattr(task_store, "get_task", AsyncMock(return_value=task))
    monkeypatch.setattr(task_store, "mark_completed", AsyncMock(return_value=False))
    monkeypatch.setattr(task_executor.hitl_gates, "enforce_at_task_start", AsyncMock(return_value=None))
    monkeypatch.setattr(task_executor, "_dispatch_agent", AsyncMock(return_value={"ok": True}))
    monkeypatch.setattr(task_executor, "_broadcast", AsyncMock())
    await task_executor.execute_task(task.task_id)
    task_store.mark_completed.assert_awaited_once()
    assert [c.args[1].status for c in task_executor._broadcast.await_args_list] == ["running"]
