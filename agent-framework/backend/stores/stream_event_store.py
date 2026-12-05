"""CRUD over the `agent_stream_events` table.

`agent_stream_events` is the append-only native AG2 event stream: one row
per event, serialized as JSON. It complements `conversation_messages` —
the transcript renders chat, while this table preserves native events
(tool-call batches, usage, event ids) that the transcript cannot rebuild.
See `sql/017_create_agent_stream_events.sql`.

This module is transport- and framework-agnostic on purpose: it does NOT
import AG2, CopilotKit, or A2A. Callers serialize an event to a plain
`event_type` string plus a JSON-serializable `event` object (that is the
job of `stores.db_event_storage`) and pass the conversation key
explicitly. For the Web UI that key is the CopilotKit thread id; for A2A
it is the client-provided context id.

Authorization filters do NOT live here. A future reader MUST verify the
requesting user owns the parent thread before exposing rows — the same
rule `conversation_store` documents. Rows are keyed by thread id and
carry no owner column, so ownership is derived from the parent thread.
This module only appends; nothing reads these rows back into a model
turn yet.

Lazy heavy imports stay consistent with the rest of `stores/`: only stdlib
at module top, and all asyncpg work goes through the shared `stores.db`
pool.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable

from . import db

log = logging.getLogger(__name__)


@dataclass
class StreamEvent:
    """Materialized view of a row in `agent_stream_events`."""

    id: int
    thread_id: str
    event_type: str
    event: Any
    created_at: datetime


def _coerce_jsonb(value: Any) -> Any:
    """asyncpg may return JSONB columns as decoded objects or as raw strings."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _row_to_event(row: Any) -> StreamEvent:
    return StreamEvent(
        id=row["id"],
        thread_id=row["thread_id"],
        event_type=row["event_type"],
        event=_coerce_jsonb(row["event"]),
        created_at=row["created_at"],
    )


async def save_event(
    thread_id: str,
    *,
    event_type: str,
    event: Any,
) -> StreamEvent:
    """Append one native event to `thread_id`'s stream and return the row.

    Args:
        thread_id: Conversation key — the CopilotKit thread id (Web UI) or
            the A2A context id. Stored verbatim; no FK is enforced because a
            stream may be written before a thread row exists, exactly as
            `conversation_messages` works.
        event_type: AG2 event class name (`type(event).__name__`). Stored so
            a row is identifiable without decoding the JSON payload.
        event: JSON-serializable event body. Stored as JSONB. Never a pickle
            payload.
    """
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO agent_stream_events (thread_id, event_type, event)
            VALUES ($1, $2, $3::jsonb)
            RETURNING id, thread_id, event_type, event, created_at
            """,
            thread_id,
            event_type,
            json.dumps(event),
        )
    return _row_to_event(row)


async def get_history(thread_id: str) -> list[StreamEvent]:
    """Return every event for `thread_id` in append order (`ORDER BY id`).

    Returns an empty list when the stream has no rows. Never raises on a
    no-results read.
    """
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, thread_id, event_type, event, created_at
            FROM agent_stream_events
            WHERE thread_id = $1
            ORDER BY id
            """,
            thread_id,
        )
    return [_row_to_event(r) for r in rows]


async def set_history(
    thread_id: str,
    events: Iterable[tuple[str, Any]],
) -> None:
    """Replace the whole stream for `thread_id` in one transaction.

    Deletes the existing rows for `thread_id`, then inserts the replacement
    rows in iteration order so a subsequent `get_history` reads them back in
    the same order. `events` is an iterable of `(event_type, event)` pairs
    already serialized by the caller (same shapes `save_event` accepts).
    """
    rows = list(events)
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "DELETE FROM agent_stream_events WHERE thread_id = $1",
                thread_id,
            )
            for event_type, event in rows:
                await conn.execute(
                    """
                    INSERT INTO agent_stream_events (thread_id, event_type, event)
                    VALUES ($1, $2, $3::jsonb)
                    """,
                    thread_id,
                    event_type,
                    json.dumps(event),
                )


async def drop_history(thread_id: str) -> int:
    """Delete every event for `thread_id`. Returns the number of rows removed."""
    pool = await db.get_pool()
    async with pool.acquire() as conn:
        result = await conn.execute(
            "DELETE FROM agent_stream_events WHERE thread_id = $1",
            thread_id,
        )
    # asyncpg execute result format: "DELETE <n>"
    try:
        return int(result.split()[-1])
    except (IndexError, ValueError):
        return 0
