"""`ag2.history.Storage` adapter over the `agent_stream_events` store.

Bridges AG2 1.3.2 native events to `stream_event_store`. One adapter
instance is bound to a single conversation key — the CopilotKit thread id
for the Web UI, or the A2A context id for A2A — supplied at construction.
All four `ag2.history.Storage` methods operate on that key.

The adapter never keys off ``context.stream.id``. An AG2 stream mints an
ephemeral per-run UUID for its id, which is not stable across turns and is
not the conversation key, so the ``context`` / ``stream_id`` parameters the
protocol passes are accepted for conformance and ignored in favor of the
bound key.

Serialization is JSON only, never pickle. Each event is stored as a short
class name (the ``event_type`` column) plus a JSON body (the ``event``
column) carrying the fully-qualified class name and the serialized fields,
which together are enough to rebuild the event instance on read. The
serialization helpers come from AG2's event serializer; the qualified class
name is stored explicitly because the serializer does not emit it for a
top-level event.

Heavy AG2 imports are deferred into the functions that need them, so this
module can be imported without AG2 present (structural smoke tests, IDE
indexing), consistent with the rest of the stores package.
"""

from __future__ import annotations

import logging
from typing import Any, Iterable

from . import stream_event_store

log = logging.getLogger(__name__)

# JSON body keys. The AG2 serializer does not emit a qualified class name for
# a top-level event, so it is stored explicitly alongside the field payload
# to make a stored row rebuildable into an event instance.
_QUALIFIED_NAME_KEY = "__event__"
_PAYLOAD_KEY = "payload"


def serialize_event(event: Any) -> tuple[str, dict[str, Any]]:
    """Return ``(event_type, body)`` for one AG2 event.

    ``event_type`` is the short class name for the ``event_type`` column.
    ``body`` is the JSON object for the ``event`` column: the fully-qualified
    class name plus the serialized fields.
    """
    from ag2.events._serialization import event_to_dict, qualified_name

    body = {
        _QUALIFIED_NAME_KEY: qualified_name(event),
        _PAYLOAD_KEY: event_to_dict(event),
    }
    return type(event).__name__, body


def deserialize_event(body: Any) -> Any:
    """Rebuild an AG2 event instance from a stored ``event`` body.

    Inverse of :func:`serialize_event`. Raises ``ValueError`` when the body
    is malformed or the class cannot be imported.
    """
    from ag2.events._serialization import deserialize_payload, import_event_class

    if not isinstance(body, dict) or _QUALIFIED_NAME_KEY not in body:
        raise ValueError("stored event body is missing the class-name key")
    qualified = body[_QUALIFIED_NAME_KEY]
    cls = import_event_class(qualified)
    if cls is None:
        raise ValueError(f"cannot import AG2 event class {qualified!r}")
    fields = deserialize_payload(body.get(_PAYLOAD_KEY) or {})
    return cls(**fields)


class DbEventStorage:
    """`ag2.history.Storage` for one conversation, over `stream_event_store`.

    Construct with the conversation key; every method uses it. The protocol
    names its key ``stream_id`` and passes a ``context`` to ``save_event``;
    both are accepted and ignored in favor of the bound key.
    """

    def __init__(self, conversation_key: str) -> None:
        self._key = conversation_key

    async def save_event(self, event: Any, context: Any = None) -> None:
        event_type, body = serialize_event(event)
        await stream_event_store.save_event(
            self._key, event_type=event_type, event=body,
        )

    async def get_history(self, stream_id: Any = None) -> list[Any]:
        rows = await stream_event_store.get_history(self._key)
        return [deserialize_event(row.event) for row in rows]

    async def set_history(
        self,
        stream_id: Any = None,
        events: Iterable[Any] = (),
    ) -> None:
        serialized = [serialize_event(event) for event in events]
        await stream_event_store.set_history(self._key, serialized)

    async def drop_history(self, stream_id: Any = None) -> None:
        await stream_event_store.drop_history(self._key)
