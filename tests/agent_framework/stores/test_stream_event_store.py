"""Unit tests for ``stores.stream_event_store``. No live SQL.

The shared ``fake_pool`` fixture (``conftest.py``) patches
``stores.db.get_pool`` with an in-memory pool whose single connection
records every executed statement as ``(sql, args)``. These tests assert on
the SQL shape and the bound arguments; no PostgreSQL instance is required.
"""

from __future__ import annotations

from datetime import datetime, timezone

from stores import stream_event_store


def _event_row(**overrides):
    now = datetime.now(timezone.utc)
    base = {
        "id": 1,
        "thread_id": "thread-abc",
        "event_type": "ToolResultEvent",
        "event": {
            "__event__": "ag2.events.tool_events.ToolResultEvent",
            "payload": {"name": "demo", "content": "ok"},
        },
        "created_at": now,
    }
    base.update(overrides)
    return base


async def test_save_event_inserts_one_row(fake_pool) -> None:
    fake_pool.conn.fetchrow_result = _event_row()
    row = await stream_event_store.save_event(
        "thread-abc",
        event_type="ToolResultEvent",
        event={"__event__": "x", "payload": {}},
    )
    assert row.id == 1
    assert row.thread_id == "thread-abc"
    assert row.event_type == "ToolResultEvent"

    sql, args = fake_pool.conn.calls[0]
    assert "INSERT INTO agent_stream_events" in sql
    assert "$3::jsonb" in sql
    assert args[0] == "thread-abc"
    assert args[1] == "ToolResultEvent"
    # event is json.dumps'd for the jsonb bind -> a string, never a dict.
    assert isinstance(args[2], str)
    assert "__event__" in args[2]


async def test_save_event_coerces_jsonb_returned_as_string(fake_pool) -> None:
    # asyncpg may hand JSONB back as a decoded object OR as a raw string.
    fake_pool.conn.fetchrow_result = _event_row(event='{"a": 1}')
    row = await stream_event_store.save_event(
        "t", event_type="X", event={"a": 1},
    )
    assert row.event == {"a": 1}


async def test_get_history_orders_by_id(fake_pool) -> None:
    fake_pool.conn.fetch_result = [
        _event_row(id=1),
        _event_row(id=2, event_type="ModelResponse"),
    ]
    rows = await stream_event_store.get_history("thread-abc")
    assert [r.id for r in rows] == [1, 2]
    assert rows[1].event_type == "ModelResponse"

    sql, args = fake_pool.conn.calls[0]
    assert "WHERE thread_id = $1" in sql
    assert "ORDER BY id" in sql
    assert args == ("thread-abc",)


async def test_get_history_empty_returns_empty_list(fake_pool) -> None:
    fake_pool.conn.fetch_result = []
    rows = await stream_event_store.get_history("no-such-thread")
    assert rows == []


async def test_set_history_deletes_then_inserts_in_order(fake_pool) -> None:
    await stream_event_store.set_history(
        "thread-abc",
        [("ToolResultEvent", {"a": 1}), ("ModelResponse", {"b": 2})],
    )
    sqls = [sql for sql, _ in fake_pool.conn.calls]
    # One DELETE first, then one INSERT per supplied event, in order.
    assert "DELETE FROM agent_stream_events" in sqls[0]
    assert sum("INSERT INTO agent_stream_events" in s for s in sqls) == 2

    insert_calls = [
        (sql, args)
        for sql, args in fake_pool.conn.calls
        if "INSERT INTO agent_stream_events" in sql
    ]
    assert insert_calls[0][1][1] == "ToolResultEvent"
    assert insert_calls[1][1][1] == "ModelResponse"


async def test_drop_history_returns_deleted_count(fake_pool) -> None:
    fake_pool.conn.execute_result = "DELETE 3"
    removed = await stream_event_store.drop_history("thread-abc")
    assert removed == 3

    sql, args = fake_pool.conn.calls[0]
    assert "DELETE FROM agent_stream_events WHERE thread_id = $1" in sql
    assert args == ("thread-abc",)


async def test_drop_history_handles_unparsable_tag(fake_pool) -> None:
    fake_pool.conn.execute_result = "DELETE"
    removed = await stream_event_store.drop_history("thread-abc")
    assert removed == 0
