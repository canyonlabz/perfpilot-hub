"""Unit tests for ``stores.db_event_storage``. No live SQL, no Postgres.

Round-trips real AG2 1.3.2 events through the serializer, and verifies the
adapter delegates to ``stream_event_store`` using its bound conversation
key (never ``context.stream.id``). The store is faked via monkeypatch.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pytest

from ag2.events import ModelResponse, ToolResultEvent

from stores import db_event_storage, stream_event_store


# =============================================================================
# Serialization round-trip of real AG2 events
# =============================================================================


def test_serialize_deserialize_tool_result_event() -> None:
    ev = ToolResultEvent(name="demo", call_id="c1", content="ok")
    event_type, body = db_event_storage.serialize_event(ev)
    assert event_type == "ToolResultEvent"
    assert body["__event__"].endswith("ToolResultEvent")
    assert "payload" in body

    rebuilt = db_event_storage.deserialize_event(body)
    assert type(rebuilt) is ToolResultEvent
    assert rebuilt.name == "demo"
    assert rebuilt.content == "ok"


def test_serialize_deserialize_model_response() -> None:
    ev = ModelResponse(text="hello")
    event_type, body = db_event_storage.serialize_event(ev)
    assert event_type == "ModelResponse"
    assert body["__event__"].endswith("ModelResponse")

    rebuilt = db_event_storage.deserialize_event(body)
    assert type(rebuilt) is ModelResponse
    assert rebuilt.text == "hello"


def test_deserialize_rejects_body_without_class_name() -> None:
    with pytest.raises(ValueError):
        db_event_storage.deserialize_event({"payload": {}})


def test_deserialize_rejects_unimportable_class() -> None:
    with pytest.raises(ValueError):
        db_event_storage.deserialize_event(
            {"__event__": "nope.NotAnEvent", "payload": {}}
        )


# =============================================================================
# Adapter delegates to the store, key-bound
# =============================================================================


@dataclass
class _Saved:
    thread_id: str
    event_type: str
    event: Any


class _FakeStore:
    """Records delegation calls from the adapter. No database."""

    def __init__(self) -> None:
        self.saved: list[_Saved] = []
        self.rows: list[Any] = []
        self.set_calls: list[tuple[str, list]] = []
        self.dropped: list[str] = []

    async def save_event(self, thread_id, *, event_type, event):
        self.saved.append(_Saved(thread_id, event_type, event))
        return None

    async def get_history(self, thread_id):
        return self.rows

    async def set_history(self, thread_id, events):
        self.set_calls.append((thread_id, list(events)))

    async def drop_history(self, thread_id):
        self.dropped.append(thread_id)
        return 0


@pytest.fixture
def fake_store(monkeypatch: pytest.MonkeyPatch) -> _FakeStore:
    store = _FakeStore()
    monkeypatch.setattr(stream_event_store, "save_event", store.save_event)
    monkeypatch.setattr(stream_event_store, "get_history", store.get_history)
    monkeypatch.setattr(stream_event_store, "set_history", store.set_history)
    monkeypatch.setattr(stream_event_store, "drop_history", store.drop_history)
    return store


class _FakeStream:
    id = "ephemeral-run-uuid"


class _FakeContext:
    stream = _FakeStream()


async def test_save_event_uses_bound_key_not_stream_id(fake_store) -> None:
    storage = db_event_storage.DbEventStorage("conv-key-123")
    ev = ToolResultEvent(name="demo", call_id="c1", content="ok")

    # A context whose stream.id is deliberately NOT the conversation key.
    await storage.save_event(ev, _FakeContext())

    assert len(fake_store.saved) == 1
    saved = fake_store.saved[0]
    assert saved.thread_id == "conv-key-123"  # bound key, not stream.id
    assert saved.event_type == "ToolResultEvent"
    assert saved.event["__event__"].endswith("ToolResultEvent")


async def test_get_history_rebuilds_events(fake_store) -> None:
    _, body = db_event_storage.serialize_event(ModelResponse(text="hi"))
    fake_store.rows = [
        stream_event_store.StreamEvent(
            id=1,
            thread_id="k",
            event_type="ModelResponse",
            event=body,
            created_at=datetime.now(timezone.utc),
        )
    ]
    storage = db_event_storage.DbEventStorage("k")
    events = await storage.get_history()
    assert len(events) == 1
    assert type(events[0]) is ModelResponse
    assert events[0].text == "hi"


async def test_set_history_serializes_and_delegates_with_key(fake_store) -> None:
    storage = db_event_storage.DbEventStorage("k")
    await storage.set_history(
        None, [ToolResultEvent(name="a", call_id="1", content="x")]
    )
    assert len(fake_store.set_calls) == 1
    key, rows = fake_store.set_calls[0]
    assert key == "k"
    assert rows[0][0] == "ToolResultEvent"
    assert rows[0][1]["__event__"].endswith("ToolResultEvent")


async def test_drop_history_delegates_with_key(fake_store) -> None:
    storage = db_event_storage.DbEventStorage("k")
    await storage.drop_history()
    assert fake_store.dropped == ["k"]


# =============================================================================
# Persistence observer: capture ctx in process, append retained history on flush
# =============================================================================


class _FakeHistory:
    def __init__(self, events: list) -> None:
        self._events = events

    async def get_events(self):
        return self._events


class _FakeStream:
    def __init__(self, events: list) -> None:
        self.history = _FakeHistory(events)


class _FakeRunCtx:
    """Stands in for the AG2 run Context the observer receives in process."""

    def __init__(self, events: list) -> None:
        self.stream = _FakeStream(events)


class _FakeTransient:
    """A non-AG2 object whose type is marked transient, so flush skips it
    before any serialization is attempted."""

    __transient__ = True


def test_build_persistence_observer_returns_none_for_empty_key() -> None:
    assert db_event_storage.build_persistence_observer(None) is None
    assert db_event_storage.build_persistence_observer("") is None


async def test_observer_flush_appends_nontransient_and_skips_transient(
    fake_store,
) -> None:
    obs = db_event_storage.build_persistence_observer("conv-k")
    assert obs is not None

    events = [
        ToolResultEvent(name="a", call_id="1", content="x"),
        _FakeTransient(),  # skipped before serialization
        ModelResponse(text="hi"),
    ]
    await obs.process([], _FakeRunCtx(events))
    await obs.flush()

    assert [s.thread_id for s in fake_store.saved] == ["conv-k", "conv-k"]
    assert [s.event_type for s in fake_store.saved] == [
        "ToolResultEvent",
        "ModelResponse",
    ]


async def test_observer_flush_is_idempotent(fake_store) -> None:
    obs = db_event_storage.build_persistence_observer("k")
    await obs.process([], _FakeRunCtx([ModelResponse(text="hi")]))
    await obs.flush()
    await obs.flush()  # second flush must not re-append
    assert len(fake_store.saved) == 1


async def test_observer_flush_without_ctx_writes_nothing(fake_store) -> None:
    obs = db_event_storage.build_persistence_observer("k")
    await obs.flush()  # process was never called; no run ctx captured
    assert fake_store.saved == []


async def test_web_ui_and_a2a_keys_do_not_share_rows(fake_store) -> None:
    web = db_event_storage.build_persistence_observer("webui-thread")
    a2a = db_event_storage.build_persistence_observer("a2a-context")
    await web.process([], _FakeRunCtx([ModelResponse(text="w")]))
    await a2a.process([], _FakeRunCtx([ModelResponse(text="a")]))
    await web.flush()
    await a2a.flush()

    web_rows = [s for s in fake_store.saved if s.thread_id == "webui-thread"]
    a2a_rows = [s for s in fake_store.saved if s.thread_id == "a2a-context"]
    assert len(web_rows) == 1
    assert len(a2a_rows) == 1
    assert {s.thread_id for s in fake_store.saved} == {"webui-thread", "a2a-context"}
