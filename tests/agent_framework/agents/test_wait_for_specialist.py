"""Scenarios for the Orchestrator's one-shot specialist wait.

The database is stubbed at ``_standalone_get_task``. Rows use the same
result shapes specialists already return: a reporting-agent Confluence
reply, an execution-agent artifact envelope, and a script-agent question.
No model call and no Postgres.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import yaml

from agents.orchestrator.agent import clear_caller_identity, set_request_mode
from agents.orchestrator.tools.wait_for_specialist import wait_for_specialist
from services.subscriptions import (
    _in_turn_consumers,
    _in_turn_released,
    has_in_turn_consumer,
    in_turn_wait_released,
)

_CONFIG = (
    Path(__file__).resolve().parents[3]
    / "agent-framework"
    / "backend"
    / "agents"
    / "orchestrator"
    / "config.example.yaml"
)

_CONFLUENCE_REPLY = (
    "Confluence spaces visible to this account: Engineering, Performance, QA."
)
_RUN_ID = "83856195"


@pytest.fixture(autouse=True)
def _reset_wait_state():
    _in_turn_consumers.clear()
    _in_turn_released.clear()
    clear_caller_identity()
    yield
    _in_turn_consumers.clear()
    _in_turn_released.clear()
    clear_caller_identity()


def _config(**overrides: Any) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "streaming_wait_timeout_seconds_default": 60,
        "streaming_wait_timeout_seconds_per_agent": {},
        "streaming_wait_poll_interval_seconds": 5,
    }
    cfg.update(overrides)
    return cfg


def _row(
    *,
    agent_name: str,
    status: str,
    result: dict | None,
    test_run_id: str | None,
    task_id: Any,
) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "session_id": uuid4(),
        "agent_name": agent_name,
        "status": status,
        "test_run_id": test_run_id,
        "result": result,
        "error": None,
        "submitted_at": "2026-12-07T15:04:00+00:00",
        "started_at": "2026-12-07T15:04:02+00:00",
        "completed_at": (
            "2026-12-07T15:04:20+00:00" if status == "completed" else None
        ),
    }


def _install_reads(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[dict[str, Any] | None],
    cfg: dict[str, Any],
) -> dict[str, Any]:
    script = list(rows)
    seen = {"reads": 0, "sleeps": []}

    async def _get(_task_id: Any, _user_id: str | None) -> dict[str, Any] | None:
        seen["reads"] += 1
        if seen["reads"] > 4:
            raise AssertionError("wait kept polling past the scenario")
        if not script:
            raise AssertionError("wait read past the scripted rows")
        return script.pop(0)

    async def _sleep(seconds: float) -> None:
        seen["sleeps"].append(seconds)

    monkeypatch.setattr(
        "agents.orchestrator.agent._standalone_get_task",
        _get,
    )
    monkeypatch.setattr(
        "utils.config_loader.load_agent_config",
        lambda name: cfg,
    )
    monkeypatch.setattr(
        "agents.orchestrator.tools.wait_for_specialist.asyncio.sleep",
        _sleep,
    )
    return seen


def test_example_config_bounds_the_wait_and_keeps_it_off_polling_tools() -> None:
    cfg = yaml.safe_load(_CONFIG.read_text(encoding="utf-8-sig"))
    assert cfg["streaming_wait_timeout_seconds_default"] == 60
    assert cfg["streaming_wait_poll_interval_seconds"] == 5
    assert cfg["streaming_wait_timeout_seconds_per_agent"] == {}
    assert "wait_for_specialist" not in cfg["polling_tools"]


@pytest.mark.asyncio
async def test_reporting_agent_confluence_reply_stays_with_the_waiter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id = uuid4()
    running = _row(
        agent_name="reporting-agent",
        status="running",
        result=None,
        test_run_id=None,
        task_id=task_id,
    )
    completed = _row(
        agent_name="reporting-agent",
        status="completed",
        result={"agent": "reporting-agent", "reply_text": _CONFLUENCE_REPLY},
        test_run_id=None,
        task_id=task_id,
    )
    seen = _install_reads(monkeypatch, [running, completed], _config())

    body = json.loads(await wait_for_specialist("reporting-agent", str(task_id)))

    assert body["ok"] is True
    assert body["status"] == "completed"
    assert body["agent_name"] == "reporting-agent"
    assert body["result"]["reply_text"] == _CONFLUENCE_REPLY
    assert has_in_turn_consumer(task_id) is True
    assert in_turn_wait_released(task_id) is False
    assert seen["reads"] == 2
    assert seen["sleeps"] == [5.0]


@pytest.mark.asyncio
async def test_execution_agent_artifact_envelope_stays_with_the_waiter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id = uuid4()
    envelope = {
        "agent": "execution-agent",
        "tool": "extract_test_run_artifacts",
        "test_run_id": _RUN_ID,
        "tool_result": {
            "status": "success",
            "sessions_id": ["r-v4-6aeb84f795"],
            "public_url": "https://example.com/report",
            "artifacts_path": "/app/artifacts/83856195/blazemeter/",
        },
    }
    completed = _row(
        agent_name="execution-agent",
        status="completed",
        result=envelope,
        test_run_id=_RUN_ID,
        task_id=task_id,
    )
    _install_reads(monkeypatch, [completed], _config())

    body = json.loads(await wait_for_specialist("execution-agent", str(task_id)))

    assert body["status"] == "completed"
    assert body["test_run_id"] == _RUN_ID
    assert body["result"]["tool_result"]["sessions_id"] == ["r-v4-6aeb84f795"]
    assert body["result"]["tool_result"]["public_url"] == "https://example.com/report"
    assert body["result"]["tool_result"]["artifacts_path"].endswith("/blazemeter/")
    assert has_in_turn_consumer(task_id) is True


@pytest.mark.asyncio
async def test_timeout_releases_a_still_running_execution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id = uuid4()
    running = _row(
        agent_name="execution-agent",
        status="running",
        result={"agent": "execution-agent", "tool": "wait_for_completion"},
        test_run_id=_RUN_ID,
        task_id=task_id,
    )
    seen = _install_reads(
        monkeypatch,
        [running, running],
        _config(streaming_wait_timeout_seconds_default=0),
    )

    body = json.loads(await wait_for_specialist("execution-agent", str(task_id)))

    assert body == {
        "ok": True,
        "status": "still_running",
        "task_id": str(task_id),
        "agent_name": "execution-agent",
    }
    assert has_in_turn_consumer(task_id) is False
    assert in_turn_wait_released(task_id) is True
    assert seen["reads"] == 2
    assert seen["sleeps"] == []


@pytest.mark.asyncio
async def test_timeout_last_read_keeps_a_just_finished_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id = uuid4()
    running = _row(
        agent_name="reporting-agent",
        status="running",
        result=None,
        test_run_id=None,
        task_id=task_id,
    )
    completed = _row(
        agent_name="reporting-agent",
        status="completed",
        result={"agent": "reporting-agent", "reply_text": _CONFLUENCE_REPLY},
        test_run_id=None,
        task_id=task_id,
    )
    _install_reads(
        monkeypatch,
        [running, completed],
        _config(streaming_wait_timeout_seconds_default=0),
    )

    body = json.loads(await wait_for_specialist("reporting-agent", str(task_id)))

    assert body["status"] == "completed"
    assert body["result"]["reply_text"] == _CONFLUENCE_REPLY
    assert has_in_turn_consumer(task_id) is True
    assert in_turn_wait_released(task_id) is False


@pytest.mark.asyncio
async def test_script_agent_input_required_is_returned_and_released(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id = uuid4()
    question = "Which feature branch should I push the JMX to?"
    paused = _row(
        agent_name="script-agent",
        status="input_required",
        result={"agent": "script-agent", "reply_text": question},
        test_run_id="2026-12-07-14-30-00",
        task_id=task_id,
    )
    _install_reads(monkeypatch, [paused, paused], _config())

    body = json.loads(await wait_for_specialist("script-agent", str(task_id)))

    assert body["ok"] is True
    assert body["status"] == "input_required"
    assert body["test_run_id"] == "2026-12-07-14-30-00"
    assert body["result"]["reply_text"] == question
    assert has_in_turn_consumer(task_id) is False
    assert in_turn_wait_released(task_id) is True


@pytest.mark.asyncio
async def test_per_agent_timeout_overrides_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id = uuid4()
    running = _row(
        agent_name="execution-agent",
        status="running",
        result={"agent": "execution-agent", "tool": "start_performance_test"},
        test_run_id=None,
        task_id=task_id,
    )
    seen = _install_reads(
        monkeypatch,
        [running, running],
        _config(streaming_wait_timeout_seconds_per_agent={"execution-agent": 0}),
    )

    body = json.loads(await wait_for_specialist("execution-agent", str(task_id)))

    assert body["status"] == "still_running"
    assert seen["reads"] == 2
    assert seen["sleeps"] == []


@pytest.mark.asyncio
async def test_send_mode_returns_without_polling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id = uuid4()
    seen = _install_reads(monkeypatch, [], _config())
    set_request_mode("send")

    body = json.loads(await wait_for_specialist("reporting-agent", str(task_id)))

    assert body["status"] == "still_running"
    assert body["agent_name"] == "reporting-agent"
    assert seen["reads"] == 0
    assert has_in_turn_consumer(task_id) is False
    assert in_turn_wait_released(task_id) is False
