"""Bounded in-turn wait for one delegated specialist task.

The Orchestrator calls this once after ``delegate_to_specialist`` on the
waiting surfaces (AG-UI and A2A ``SendStreamingMessage``). The poll uses a
standalone database connection, the same way ``check_task_status`` does, so
the shared asyncpg pool is never checked out inside the agent tool loop.

On a terminal status the consumer stays registered so the task executor
does not also push a completion message. On timeout or an interrupted
status (``input_required``, ``auth_required``) the consumer is released and
a later completion may be pushed. A2A ``SendMessage`` (``request_mode``
``send``) returns immediately and does not poll.

This module does not use ``from __future__ import annotations``. Tool
registration introspects live annotations, and a string annotation inside
``Annotated`` is treated as a forward reference.
"""

import asyncio
import json
import logging
import time
from typing import Annotated, Any, Optional
from uuid import UUID

from pydantic import Field

from services.subscriptions import (
    has_in_turn_consumer,
    register_in_turn_consumer,
    release_in_turn_consumer,
)
from stores.task_store import TERMINAL_STATUSES
from utils.logging_config import log_event

_LOGGER_NAME = __name__

# Interrupted statuses match the settled set used by blocking SendMessage
# (terminal states plus input_required and auth_required).
_INTERRUPTED_STATUSES = frozenset({"input_required", "auth_required"})

_DEFAULT_TIMEOUT_SECONDS = 60.0
_DEFAULT_POLL_INTERVAL_SECONDS = 5.0


def _log(body: str, attributes: dict[str, Any]) -> None:
    log_event(_LOGGER_NAME, logging.INFO, body, attributes)


def _budget(agent_name: str) -> tuple[float, float]:
    """Return ``(timeout_seconds, poll_interval_seconds)`` for ``agent_name``."""
    from utils.config_loader import load_agent_config

    cfg = load_agent_config("orchestrator") or {}
    timeout = float(cfg.get(
        "streaming_wait_timeout_seconds_default",
        _DEFAULT_TIMEOUT_SECONDS,
    ))
    interval = float(cfg.get(
        "streaming_wait_poll_interval_seconds",
        _DEFAULT_POLL_INTERVAL_SECONDS,
    ))
    per_agent = cfg.get("streaming_wait_timeout_seconds_per_agent") or {}
    if isinstance(per_agent, dict) and agent_name in per_agent:
        timeout = float(per_agent[agent_name])
    if timeout < 0:
        timeout = 0.0
    if interval < 0:
        interval = 0.0
    return timeout, interval


def _request_mode() -> Optional[str]:
    from agents.orchestrator.agent import get_request_mode

    return get_request_mode()


async def _read_task(task_id: UUID, user_id: Optional[str]) -> Optional[dict]:
    from agents.orchestrator.agent import _standalone_get_task

    return await _standalone_get_task(task_id, user_id)


def _is_terminal(status: str) -> bool:
    return status in TERMINAL_STATUSES


def _is_interrupted(status: str) -> bool:
    return status in _INTERRUPTED_STATUSES


def _envelope(row: dict) -> str:
    """Same fields ``check_task_status`` returns, plus ``ok``."""
    from agents.orchestrator.agent import _adopt_test_run_id_from_start_result
    from services.helpers.dashboard_refs import record_waited_dashboards

    record_waited_dashboards(row)
    _adopt_test_run_id_from_start_result(row.get("result"))
    session_id = row.get("session_id")
    return json.dumps({
        "ok": True,
        "task_id": str(row.get("task_id")),
        "session_id": str(session_id) if session_id else None,
        "agent_name": row.get("agent_name"),
        "status": row.get("status"),
        "test_run_id": row.get("test_run_id"),
        "result": row.get("result"),
        "error": row.get("error"),
        "submitted_at": row.get("submitted_at"),
        "started_at": row.get("started_at"),
        "completed_at": row.get("completed_at"),
    })


def _still_running(agent_name: str, task_id: str) -> str:
    return json.dumps({
        "ok": True,
        "status": "still_running",
        "task_id": task_id,
        "agent_name": agent_name,
    })


def _failure(exc: BaseException) -> str:
    return json.dumps({
        "ok": False,
        "error": {"type": type(exc).__name__, "message": str(exc)},
    })


def _not_found(task_id: str) -> str:
    return json.dumps({
        "ok": False,
        "error": {"type": "NotFound", "message": f"Task {task_id} not found."},
    })


async def wait_for_specialist(
    agent_name: Annotated[
        str,
        Field(description="Specialist agent that owns the delegated task."),
    ],
    task_id: Annotated[
        str,
        Field(description="UUID returned by a prior delegate_to_specialist call."),
    ],
) -> str:
    """Block until the specialist task settles or its time budget elapses.

    Returns a JSON string. Terminal tasks return the task envelope and
    stay registered as an in-turn consumer. Interrupted tasks return that
    same envelope shape (status ``input_required`` or ``auth_required``)
    and release the consumer. A timeout returns
    ``{"status": "still_running", ...}`` and releases the consumer.
    ``request_mode`` ``send`` returns ``still_running`` without polling.
    """
    if _request_mode() == "send":
        _log("wait_for_specialist_deferred", {
            "agent.name": agent_name,
            "task.id": task_id,
            "request.mode": "send",
        })
        return _still_running(agent_name, task_id)

    try:
        parsed = UUID(task_id)
    except (TypeError, ValueError, AttributeError) as exc:
        return _failure(exc)

    from agents.orchestrator.agent import _task_caller_user_id

    # Bind the same caller to every poll, including the final refresh.
    user_id = _task_caller_user_id()
    timeout, interval = _budget(agent_name)
    register_in_turn_consumer(parsed)
    _log("wait_for_specialist_started", {
        "agent.name": agent_name,
        "task.id": task_id,
        "wait.timeout_seconds": timeout,
        "wait.poll_interval_seconds": interval,
    })
    started = time.monotonic()
    try:
        while True:
            row = await _read_task(parsed, user_id)
            if row is None:
                _release(agent_name, task_id, "not_found", "not_found")
                return _not_found(task_id)
            status = str(row.get("status") or "")
            if _is_terminal(status):
                return _terminal(agent_name, task_id, row)
            elapsed = time.monotonic() - started
            if _is_interrupted(status) or elapsed >= timeout:
                fresh = await _read_task(parsed, user_id)
                if fresh is not None and _is_terminal(str(fresh.get("status") or "")):
                    return _terminal(agent_name, task_id, fresh)
                if fresh is None:
                    _release(agent_name, task_id, "not_found", "not_found")
                    return _not_found(task_id)
                fresh_status = str(fresh.get("status") or "")
                if _is_interrupted(fresh_status):
                    _release(agent_name, task_id, fresh_status, "interrupted")
                    return _envelope(fresh)
                _release(agent_name, task_id, fresh_status, "timeout")
                return _still_running(agent_name, task_id)
            remaining = timeout - elapsed
            await asyncio.sleep(min(interval, remaining))
    except Exception as exc:
        if has_in_turn_consumer(parsed):
            release_in_turn_consumer(parsed)
        log_event(_LOGGER_NAME, logging.WARNING, "wait_for_specialist_failed", {
            "agent.name": agent_name,
            "task.id": task_id,
            "error.type": type(exc).__name__,
        })
        return _failure(exc)


def _terminal(agent_name: str, task_id: str, row: dict) -> str:
    _log("wait_for_specialist_terminal", {
        "agent.name": agent_name,
        "task.id": task_id,
        "task.status": str(row.get("status") or ""),
    })
    return _envelope(row)


def _release(agent_name: str, task_id: str, status: str, reason: str) -> None:
    try:
        release_in_turn_consumer(UUID(task_id))
    except (TypeError, ValueError, AttributeError):
        return
    _log("wait_for_specialist_released", {
        "agent.name": agent_name,
        "task.id": task_id,
        "task.status": status,
        "wait.reason": reason,
    })
