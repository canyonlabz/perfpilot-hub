"""Completion push skips a task the Orchestrator is waiting on.

Uses a reporting-agent Confluence reply, the shape that previously
showed up twice (model summary plus pushed assistant message). The
database and the conversation store are stubbed.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import pytest

from services import task_executor
from services.subscriptions import (
    _in_turn_consumers,
    _in_turn_released,
    has_in_turn_consumer,
    register_in_turn_consumer,
)
from stores import task_store

_CONFLUENCE_REPLY = (
    "Confluence spaces visible to this account: Engineering, Performance, QA."
)


@pytest.fixture(autouse=True)
def _reset_registry():
    _in_turn_consumers.clear()
    _in_turn_released.clear()
    yield
    _in_turn_consumers.clear()
    _in_turn_released.clear()


def _reporting_task() -> task_store.AgentTask:
    now = datetime.now(timezone.utc)
    return task_store.AgentTask(
        task_id=uuid4(),
        session_id=uuid4(),
        agent_name="reporting-agent",
        status="pending",
        payload={"user_message": "What Confluence spaces are available?"},
        submitted_at=now,
        updated_at=now,
        thread_id="thread-confluence-spaces",
    )


def _confluence_result() -> dict[str, Any]:
    return {
        "agent": "reporting-agent",
        "reply_text": _CONFLUENCE_REPLY,
    }


async def _run(monkeypatch: pytest.MonkeyPatch, task: task_store.AgentTask) -> list[dict]:
    saved: list[dict] = []

    async def _get(_task_id: Any) -> task_store.AgentTask:
        return task

    async def _mark_running(_task_id: Any) -> bool:
        task.status = "running"
        return True

    async def _mark_completed(_task_id: Any, result: dict) -> bool:
        task.status = "completed"
        task.result = result
        return True

    async def _dispatch(_task: Any, _common: Any) -> dict:
        return _confluence_result()

    async def _hitl(_task: Any, *, on_progress: Any = None) -> None:
        return None

    async def _mark_failed(_task_id: Any, _error: dict) -> bool:
        raise AssertionError("execute_task marked the reporting task failed")

    async def _append(thread_id: str, *, agent_name: str, role: str, content: Any) -> None:
        saved.append({
            "thread_id": thread_id,
            "agent_name": agent_name,
            "role": role,
            "content": content,
        })

    async def _touch(_thread_id: str) -> None:
        return None

    monkeypatch.setattr(task_store, "get_task", _get)
    monkeypatch.setattr(task_store, "mark_running", _mark_running)
    monkeypatch.setattr(task_store, "mark_completed", _mark_completed)
    monkeypatch.setattr(task_executor, "_dispatch_agent", _dispatch)
    monkeypatch.setattr(
        "services.hitl_gates.enforce_at_task_start",
        _hitl,
    )
    monkeypatch.setattr("stores.conversation_store.append_message", _append)
    monkeypatch.setattr("stores.thread_store.touch_thread", _touch)
    await task_executor.execute_task(task.task_id)
    return saved


@pytest.mark.asyncio
async def test_in_turn_consumer_skips_the_confluence_completion_push(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = _reporting_task()
    register_in_turn_consumer(task.task_id)

    saved = await _run(monkeypatch, task)

    assert saved == []
    assert task.status == "completed"
    assert task.result["reply_text"] == _CONFLUENCE_REPLY
    assert has_in_turn_consumer(task.task_id) is False


@pytest.mark.asyncio
async def test_completion_push_includes_the_confluence_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = _reporting_task()

    saved = await _run(monkeypatch, task)

    assert len(saved) == 1
    assert saved[0]["thread_id"] == "thread-confluence-spaces"
    assert saved[0]["role"] == "assistant"
    text = saved[0]["content"]["text"]
    assert "reporting-agent" in text
    assert _CONFLUENCE_REPLY in text
    assert saved[0]["content"]["source"] == "task_executor_callback"
    assert "dashboards" not in saved[0]["content"]


@pytest.mark.asyncio
async def test_background_dashboard_is_attached_to_completion(monkeypatch):
    from unittest.mock import AsyncMock
    from stores import conversation_store, thread_store

    task = _reporting_task()
    task.agent_name = "execution-agent"
    task.status = "completed"
    task.result = {
        "reply_text": "600 samples",
        "dashboard_refs": [{"kind": "performance", "test_run_id": "123"}],
    }
    append = AsyncMock()
    monkeypatch.setattr(conversation_store, "append_message", append)
    monkeypatch.setattr(thread_store, "touch_thread", AsyncMock())
    await task_executor._inject_completion_message(task)
    content = append.await_args.kwargs["content"]
    assert "600 samples" in content["text"]
    assert content["dashboards"] == [{"task_id": str(task.task_id), "index": 0}]
