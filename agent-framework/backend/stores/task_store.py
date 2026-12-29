"""CRUD over the `agent_tasks` table.

Tasks are the per-call records that back the three long-running task
patterns (poll, SSE, webhook). One row per A2A SendMessage or in-process
specialist delegation, lifecycle states `pending -> running -> completed
| failed | cancelled`.

Mirrors the shape and lazy-import philosophy of `session_store.py`. Heavier
helpers (cancel, list-by-session, retention sweeps) are added as later
Features need them.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from . import db

log = logging.getLogger(__name__)

VALID_STATUSES = (
    "pending",
    "running",
    "completed",
    "failed",
    "cancelled",
    # A2A v1 TaskState additions (A2A specification §4.1.3). The DB CHECK
    # constraint in sql/011_extend_agent_tasks_status.sql must allow these.
    "input_required",   # TASK_STATE_INPUT_REQUIRED  (non-terminal, resumable)
    "rejected",         # TASK_STATE_REJECTED        (terminal)
    "auth_required",    # TASK_STATE_AUTH_REQUIRED   (non-terminal, resumable)
)
# Per A2A §4.1.3, INPUT_REQUIRED and AUTH_REQUIRED are "interrupted" rather
# than terminal — the client is expected to resume with a new message on the
# same taskId + contextId (A2A §6.3). Only states listed below are terminal.
TERMINAL_STATUSES = ("completed", "failed", "cancelled", "rejected")


@dataclass
class AgentTask:
    """Materialized view of a row in `agent_tasks`."""

    task_id: UUID
    session_id: UUID
    agent_name: str
    status: str
    payload: dict
    submitted_at: datetime
    updated_at: datetime
    external_session_id: Optional[str] = None
    test_run_id: Optional[str] = None
    thread_id: Optional[str] = None
    result: Optional[dict] = None
    error: Optional[dict] = None
    subscriber_endpoints: list = field(default_factory=list)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    parent_task_id: Optional[UUID] = None


def _coerce_jsonb(value: Any) -> Any:
    """asyncpg returns JSONB as either str (default) or already-decoded dict."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _row_to_task(row: Any) -> AgentTask:
    return AgentTask(
        task_id=row["task_id"],
        session_id=row["session_id"],
        external_session_id=row["external_session_id"],
        agent_name=row["agent_name"],
        status=row["status"],
        test_run_id=row["test_run_id"],
        thread_id=row.get("thread_id"),
        payload=_coerce_jsonb(row["payload"]) or {},
        result=_coerce_jsonb(row["result"]),
        error=_coerce_jsonb(row["error"]),
        subscriber_endpoints=_coerce_jsonb(row["subscriber_endpoints"]) or [],
        submitted_at=row["submitted_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        updated_at=row["updated_at"],
        parent_task_id=row.get("parent_task_id"),
    )


async def create_task(
    *,
    session_id: UUID,
    agent_name: str,
    payload: dict,
    external_session_id: Optional[str] = None,
    test_run_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    subscriber_endpoints: Optional[list[str]] = None,
    parent_task_id: Optional[UUID] = None,
) -> AgentTask:
    """Insert a new `agent_tasks` row in `pending` state and return it."""
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO agent_tasks (
                session_id, external_session_id, agent_name, status,
                test_run_id, thread_id, payload, subscriber_endpoints,
                parent_task_id
            )
            VALUES ($1, $2, $3, 'pending', $4, $5, $6::jsonb, $7::jsonb, $8)
            RETURNING task_id, session_id, external_session_id, agent_name, status,
                      test_run_id, thread_id, payload, result, error,
                      subscriber_endpoints, submitted_at, started_at,
                      completed_at, updated_at, parent_task_id
            """,
            session_id,
            external_session_id,
            agent_name,
            test_run_id,
            thread_id,
            json.dumps(payload or {}),
            json.dumps(subscriber_endpoints or []),
            parent_task_id,
        )
    return _row_to_task(row)


async def get_task(task_id: UUID) -> Optional[AgentTask]:
    """Fetch a task by id. Returns None when the row is absent."""
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT task_id, session_id, external_session_id, agent_name, status,
                   test_run_id, thread_id, payload, result, error,
                   subscriber_endpoints, submitted_at, started_at,
                   completed_at, updated_at, parent_task_id
            FROM agent_tasks
            WHERE task_id = $1
            """,
            task_id,
        )
    return _row_to_task(row) if row is not None else None


async def get_owned_task(task_id: UUID, user_id: Optional[str]) -> Optional[AgentTask]:
    """Public task lookup. Missing identity and foreign tasks are indistinguishable."""
    if not user_id:
        return None
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT t.* FROM agent_tasks t
            JOIN agent_sessions s ON s.session_id = t.session_id
            WHERE t.task_id = $1 AND s.user_id = $2
            """,
            task_id, user_id,
        )
    return _row_to_task(row) if row is not None else None


async def cancel_owned_task(task_id: UUID, user_id: str, reason: str) -> list[AgentTask]:
    """Claim cancellation once, then cancel active specialists in the same session."""
    if not user_id:
        return []
    pool = await db.get_pool()
    async with pool.acquire() as conn, conn.transaction():
        parent = await conn.fetchrow(
            """
            UPDATE agent_tasks t
            SET status = 'cancelled', error = $3::jsonb, completed_at = NOW(), updated_at = NOW()
            FROM agent_sessions s
            WHERE t.task_id = $1 AND t.session_id = s.session_id AND s.user_id = $2
              AND t.status NOT IN ('completed', 'failed', 'cancelled', 'rejected')
            RETURNING t.*
            """,
            task_id, user_id, json.dumps({"reason": reason}),
        )
        if parent is None:
            return []
        children = await conn.fetch(
            """
            UPDATE agent_tasks SET status = 'cancelled', error = $3::jsonb,
                completed_at = NOW(), updated_at = NOW()
            WHERE parent_task_id = $1 AND session_id = $2
              AND status NOT IN ('completed', 'failed', 'cancelled', 'rejected')
            RETURNING *
            """,
            task_id, parent["session_id"], json.dumps({"reason": reason}),
        )
    return [_row_to_task(row) for row in [*children, parent]]


async def mark_running(task_id: UUID) -> bool:
    """Transition `pending -> running` and stamp `started_at = NOW()`."""
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        updated = await conn.execute(
            """
            UPDATE agent_tasks
            SET status = 'running',
                started_at = COALESCE(started_at, NOW()),
                updated_at = NOW()
            WHERE task_id = $1
              AND status = 'pending'
            """,
            task_id,
        )
    return updated.endswith(" 1")


async def mark_completed(task_id: UUID, result: dict) -> bool:
    """Transition any non-terminal task to `completed` with a result body."""
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        updated = await conn.execute(
            """
            UPDATE agent_tasks
            SET status = 'completed',
                result = $2::jsonb,
                completed_at = NOW(),
                updated_at = NOW()
            WHERE task_id = $1
              AND status NOT IN ('completed', 'failed', 'cancelled', 'rejected')
            """,
            task_id,
            json.dumps(result or {}),
        )
    return updated.endswith(" 1")


async def mark_failed(task_id: UUID, error: dict) -> bool:
    """Transition any non-terminal task to `failed` with an error body."""
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        updated = await conn.execute(
            """
            UPDATE agent_tasks
            SET status = 'failed',
                error = $2::jsonb,
                completed_at = NOW(),
                updated_at = NOW()
            WHERE task_id = $1
              AND status NOT IN ('completed', 'failed', 'cancelled', 'rejected')
            """,
            task_id,
            json.dumps(error or {}),
        )
    return updated.endswith(" 1")


async def mark_cancelled(task_id: UUID, reason: Optional[str] = None) -> bool:
    """Transition any non-terminal task to `cancelled`. Returns True if changed."""
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE agent_tasks
            SET status = 'cancelled',
                error = $2::jsonb,
                completed_at = NOW(),
                updated_at = NOW()
            WHERE task_id = $1
              AND status NOT IN ('completed', 'failed', 'cancelled', 'rejected')
            """,
            task_id,
            json.dumps({"reason": reason or "cancelled by client"}),
        )
    return result.endswith(" 1")


async def delete_task(task_id: UUID) -> bool:
    """Delete a task row. Returns True when a row was removed.

    Intended for tests and operator clean-up only.
    """
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        result = await conn.execute("DELETE FROM agent_tasks WHERE task_id = $1", task_id)
    return result.endswith(" 1")


# =============================================================================
# A2A v1 spec-compliant state transitions and field updates
# =============================================================================
# Helpers that support the A2A §4.1.3 TASK_STATE_INPUT_REQUIRED pattern and
# the §6.3 multi-turn interaction (resume) flow, plus `test_run_id`
# updates on an existing row for cases where the authoritative value is
# known only after the task row has been created.


async def set_test_run_id(task_id: UUID, test_run_id: str) -> bool:
    """Set `test_run_id` on an existing task row. Returns True if updated.

    Used in two situations:

    1. Orchestrator-level mint on a script-creation request: the task row
       is created before the resolver assigns a fresh `test_run_id`, so
       the ID is written back once minted.
    2. Specialist writeback: a specialist (e.g. BlazeMeter execution)
       receives the authoritative `test_run_id` from an MCP tool result
       (for example PerfReport MCP returning its own `comparison_id`) and
       persists it back onto the task so downstream turns can pick it up
       via `list_tasks_for_thread`.

    Args:
        task_id: Primary key of the `agent_tasks` row to update.
        test_run_id: Non-empty identifier. Surrounding whitespace is
            stripped. A blank or whitespace-only string is rejected to
            guard against silent "cleared ID" bugs upstream.

    Returns:
        True when exactly one row was updated. False when no row matched
        the given `task_id` (i.e. the task does not exist or was deleted).

    Raises:
        ValueError: `test_run_id` is empty or whitespace-only.
    """
    if not isinstance(test_run_id, str) or not test_run_id.strip():
        raise ValueError("test_run_id must be a non-empty string")
    normalized = test_run_id.strip()

    pool = await db.get_pool()
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE agent_tasks
            SET test_run_id = $2,
                updated_at = NOW()
            WHERE task_id = $1
            """,
            task_id,
            normalized,
        )
    return result.endswith(" 1")


async def mark_input_required(
    task_id: UUID,
    question_text: str,
    reason_code: str,
    reason_data: Optional[dict] = None,
) -> bool:
    """Transition a non-terminal task to `input_required`.

    Implements the A2A §4.1.3 TASK_STATE_INPUT_REQUIRED pattern: the agent
    needs additional input from the client before it can proceed. The
    question text and a machine-readable reason code are persisted on the
    task row so the SSE emitter and subsequent HTTP polls can surface the
    exact prompt back to the client.

    This helper never overwrites a task that has already reached a terminal
    state (`completed`, `failed`, `cancelled`, `rejected`) — a late
    `input_required` request on an already-finished task is a no-op.

    Args:
        task_id: Primary key of the `agent_tasks` row to update.
        question_text: Human-readable prompt sent back to the client as
            the user-visible message body.
        reason_code: Short machine-readable code (e.g. `missing_test_run_id`)
            that clients and the Web UI can switch on to drive UX.
        reason_data: Optional supplementary structured payload — for
            example candidate `test_run_id` values collected from the
            thread history, or form field metadata. Defaults to `{}`.

    Returns:
        True when exactly one non-terminal row transitioned to
        `input_required`. False when no row matched (task missing or
        already terminal).
    """
    body = {
        "input_required": {
            "question_text": question_text,
            "reason_code": reason_code,
            "reason_data": reason_data or {},
        }
    }

    pool = await db.get_pool()
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE agent_tasks
            SET status = 'input_required',
                result = $2::jsonb,
                updated_at = NOW()
            WHERE task_id = $1
              AND status NOT IN ('completed', 'failed', 'cancelled', 'rejected')
            """,
            task_id,
            json.dumps(body),
        )
    return result.endswith(" 1")


async def append_resume_message(task_id: UUID, message_part: dict) -> bool:
    """Append a resume message and transition `input_required` -> `running`.

    Implements the client side of the A2A §6.3 multi-turn interaction: the
    client re-sends a message carrying the same `taskId` + `contextId`
    while the task is in `input_required`, and that follow-up message
    becomes the next turn's input.

    The follow-up message is appended to `payload.resume_messages` as a
    JSONB array so later turns can inspect the full resume history, and
    the stored `result` (containing the previous `input_required` prompt)
    is cleared to prevent the next SSE emit from re-sending stale input.

    This helper only operates on tasks currently in `input_required`; any
    other status (including terminal ones) is a no-op. Callers that want
    to drive a `TaskNotCancelableError` / "wrong state" response can use
    the False return value as the signal.

    Args:
        task_id: Primary key of the `agent_tasks` row to update.
        message_part: One A2A Message-shaped dict to append to
            `payload.resume_messages`. Shape is not validated here; the
            caller (e.g. the v1 route handler) is responsible for
            serializing the inbound message consistently.

    Returns:
        True when exactly one `input_required` row transitioned back to
        `running`. False when the task does not exist or is not currently
        in `input_required`.
    """
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE agent_tasks
            SET payload = jsonb_set(
                    payload,
                    '{resume_messages}',
                    COALESCE(payload->'resume_messages', '[]'::jsonb) || $2::jsonb,
                    true
                ),
                status = 'running',
                result = NULL,
                updated_at = NOW()
            WHERE task_id = $1
              AND status = 'input_required'
            """,
            task_id,
            json.dumps([message_part]),
        )
    return result.endswith(" 1")


# =============================================================================
# Run-oriented helpers (PBI 3.6.6) - group tasks by `test_run_id`
# =============================================================================

@dataclass
class RunSummary:
    """Aggregated view of every task that shares the same `test_run_id`."""

    test_run_id: str
    task_count: int
    completed_count: int
    failed_count: int
    active_count: int
    cancelled_count: int
    started_at: datetime
    last_activity_at: datetime
    agent_names: list[str] = field(default_factory=list)
    # KPI fields extracted from execution-agent extraction results
    test_name: Optional[str] = None
    duration_seconds: Optional[int] = None
    max_virtual_users: Optional[int] = None
    samples_total: Optional[int] = None
    avg_response_time_ms: Optional[float] = None
    p90_response_time_ms: Optional[float] = None
    median_response_time_ms: Optional[float] = None
    avg_throughput: Optional[float] = None
    error_rate: Optional[float] = None
    avg_bandwidth_bytes: Optional[float] = None
    public_url: Optional[str] = None


async def list_runs(
    *,
    limit: int = 50,
    offset: int = 0,
    user_id: Optional[str] = None,
) -> list[RunSummary]:
    """Return distinct `test_run_id` values grouped by activity.

    Used by the AG-UI bridge (PBI 3.6.6) to power the browser's "recent
    runs" list and the "come back tomorrow" UX.

    Args:
        limit: Page size, clamped to [1, 200].
        offset: Page offset, clamped to >= 0.
        user_id: When provided, restrict the result to runs whose tasks
            belong to sessions owned by this `user_id`. Used by F3.7.0b
            owner-filtering so Alice never sees Bob's runs. When None
            (the default) all runs are returned, regardless of owner --
            kept for tests and internal callers; route handlers should
            always supply a `user_id`.
    """
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))

    base_sql = """
        SELECT
            agg.test_run_id,
            agg.task_count,
            agg.completed_count,
            agg.failed_count,
            agg.active_count,
            agg.cancelled_count,
            agg.started_at,
            agg.last_activity_at,
            agg.agent_names,
            kpi.test_name,
            kpi.duration_seconds,
            kpi.max_virtual_users,
            kpi.samples_total,
            kpi.avg_response_time_ms,
            kpi.p90_response_time_ms,
            kpi.median_response_time_ms,
            kpi.avg_throughput,
            kpi.error_rate,
            kpi.avg_bandwidth_bytes,
            kpi.public_url
        FROM (
            SELECT
                t.test_run_id,
                COUNT(*)::INT AS task_count,
                SUM(CASE WHEN t.status = 'completed' THEN 1 ELSE 0 END)::INT AS completed_count,
                SUM(CASE WHEN t.status = 'failed' THEN 1 ELSE 0 END)::INT AS failed_count,
                SUM(CASE WHEN t.status IN ('pending', 'running') THEN 1 ELSE 0 END)::INT AS active_count,
                SUM(CASE WHEN t.status = 'cancelled' THEN 1 ELSE 0 END)::INT AS cancelled_count,
                MIN(t.submitted_at) AS started_at,
                MAX(t.updated_at)   AS last_activity_at,
                ARRAY_AGG(DISTINCT t.agent_name ORDER BY t.agent_name) AS agent_names
            FROM agent_tasks t
            {join_clause}
            WHERE t.test_run_id IS NOT NULL
              {extra_where}
            GROUP BY t.test_run_id
            ORDER BY MAX(t.updated_at) DESC
            LIMIT $1 OFFSET $2
        ) agg
        LEFT JOIN LATERAL (
            SELECT
                e.result->'tool_result'->'kpis'->>'test_name' AS test_name,
                (e.result->'tool_result'->'kpis'->>'duration_seconds')::INT AS duration_seconds,
                (e.result->'tool_result'->'kpis'->>'max_virtual_users')::INT AS max_virtual_users,
                (e.result->'tool_result'->'kpis'->>'samples_total')::INT AS samples_total,
                (e.result->'tool_result'->'kpis'->>'avg_response_time_ms')::FLOAT AS avg_response_time_ms,
                (e.result->'tool_result'->'kpis'->>'p90_response_time_ms')::FLOAT AS p90_response_time_ms,
                (e.result->'tool_result'->'kpis'->>'median_response_time_ms')::FLOAT AS median_response_time_ms,
                (e.result->'tool_result'->'kpis'->>'avg_throughput')::FLOAT AS avg_throughput,
                (e.result->'tool_result'->'kpis'->>'error_rate')::FLOAT AS error_rate,
                (e.result->'tool_result'->'kpis'->>'avg_bandwidth_bytes')::FLOAT AS avg_bandwidth_bytes,
                e.result->'tool_result'->'steps'->'get_public_report'->>'public_url' AS public_url
            FROM agent_tasks e
            WHERE e.test_run_id = agg.test_run_id
              AND e.status = 'completed'
              AND e.result->>'tool' = 'extract_test_run_artifacts'
            ORDER BY e.completed_at DESC
            LIMIT 1
        ) kpi ON TRUE
        ORDER BY agg.last_activity_at DESC
    """

    pool = await db.get_pool()
    async with pool.acquire() as conn:
        if user_id is None:
            sql = base_sql.format(join_clause="", extra_where="")
            rows = await conn.fetch(sql, limit, offset)
        else:
            sql = base_sql.format(
                join_clause="JOIN agent_sessions s ON s.session_id = t.session_id",
                extra_where="AND s.user_id = $3",
            )
            rows = await conn.fetch(sql, limit, offset, user_id)
    return [
        RunSummary(
            test_run_id=row["test_run_id"],
            task_count=row["task_count"],
            completed_count=row["completed_count"],
            failed_count=row["failed_count"],
            active_count=row["active_count"],
            cancelled_count=row["cancelled_count"],
            started_at=row["started_at"],
            last_activity_at=row["last_activity_at"],
            agent_names=list(row["agent_names"] or []),
            test_name=row["test_name"],
            duration_seconds=row["duration_seconds"],
            max_virtual_users=row["max_virtual_users"],
            samples_total=row["samples_total"],
            avg_response_time_ms=row["avg_response_time_ms"],
            p90_response_time_ms=row["p90_response_time_ms"],
            median_response_time_ms=row["median_response_time_ms"],
            avg_throughput=row["avg_throughput"],
            error_rate=row["error_rate"],
            avg_bandwidth_bytes=row["avg_bandwidth_bytes"],
            public_url=row["public_url"],
        )
        for row in rows
    ]


async def list_tasks_for_run(
    test_run_id: str,
    *,
    user_id: Optional[str] = None,
) -> list[AgentTask]:
    """Return every task that carries the given `test_run_id`, oldest first.

    Args:
        test_run_id: The test_run_id to filter on.
        user_id: When provided, also require that each task's session is
            owned by this `user_id`. Used by F3.7.0b owner-filtering on
            `GET /api/runs/{test_run_id}`. When None (the default) no
            owner filter is applied.
    """
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        if user_id is None:
            rows = await conn.fetch(
                """
                SELECT task_id, session_id, external_session_id, agent_name, status,
                       test_run_id, thread_id, payload, result, error,
                       subscriber_endpoints, submitted_at, started_at,
                       completed_at, updated_at, parent_task_id
                FROM agent_tasks
                WHERE test_run_id = $1
                ORDER BY submitted_at ASC
                """,
                test_run_id,
            )
        else:
            rows = await conn.fetch(
                """
                SELECT t.task_id, t.session_id, t.external_session_id, t.agent_name,
                       t.status, t.test_run_id, t.thread_id, t.payload, t.result,
                       t.error, t.subscriber_endpoints, t.submitted_at, t.started_at,
                       t.completed_at, t.updated_at, t.parent_task_id
                FROM agent_tasks t
                JOIN agent_sessions s ON s.session_id = t.session_id
                WHERE t.test_run_id = $1
                  AND s.user_id = $2
                ORDER BY t.submitted_at ASC
                """,
                test_run_id,
                user_id,
            )
    return [_row_to_task(r) for r in rows]


# =============================================================================
# Thread-oriented helpers (BUG-09) - discover tasks by conversation thread
# =============================================================================

async def list_tasks_for_thread(
    thread_id: str,
    *,
    user_id: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> list[AgentTask]:
    """Return tasks originated from a specific thread, newest first.

    Owner-filtered: only tasks in sessions owned by `user_id` are returned.
    Includes tasks regardless of test_run_id (null or populated).

    Args:
        thread_id: The thread (conversation) to scope by.
        user_id: When provided, restrict to tasks whose session is owned by
            this user. Route handlers should always supply a `user_id`.
        limit: Page size, clamped to [1, 200].
        offset: Page offset, clamped to >= 0.
    """
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))

    pool = await db.get_pool()
    async with pool.acquire() as conn:
        if user_id is None:
            rows = await conn.fetch(
                """
                SELECT task_id, session_id, external_session_id, agent_name, status,
                       test_run_id, thread_id, payload, result, error,
                       subscriber_endpoints, submitted_at, started_at,
                       completed_at, updated_at, parent_task_id
                FROM agent_tasks
                WHERE thread_id = $1
                ORDER BY submitted_at DESC
                LIMIT $2 OFFSET $3
                """,
                thread_id,
                limit,
                offset,
            )
        else:
            rows = await conn.fetch(
                """
                SELECT t.task_id, t.session_id, t.external_session_id, t.agent_name,
                       t.status, t.test_run_id, t.thread_id, t.payload, t.result,
                       t.error, t.subscriber_endpoints, t.submitted_at, t.started_at,
                       t.completed_at, t.updated_at, t.parent_task_id
                FROM agent_tasks t
                JOIN agent_sessions s ON s.session_id = t.session_id
                WHERE t.thread_id = $1
                  AND s.user_id = $2
                ORDER BY t.submitted_at DESC
                LIMIT $3 OFFSET $4
                """,
                thread_id,
                user_id,
                limit,
                offset,
            )
    return [_row_to_task(r) for r in rows]
