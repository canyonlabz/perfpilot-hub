"""Bind the durable event-history observer to an A2A conversation.

A2A keys its event stream by the client-supplied context id (the internal
thread id). This utility derives that id from the task payload and turns it
into the shared persistence observer so an A2A orchestrator turn records its
non-transient native events to `agent_stream_events`. A stateless request
with no context id yields no observer. It imports no CopilotKit code.

A later official A2A SDK integration can call this same seam with the SDK's
context id; the store and table do not move.
"""

from __future__ import annotations

from typing import Any, Optional

from stores.db_event_storage import build_persistence_observer


def build_a2a_event_observer(payload: Any) -> Optional[Any]:
    """Return a persistence observer bound to the A2A context id.

    The context id is read from the task payload with the same helper the
    orchestrator ingress uses. Returns ``None`` for a stateless request that
    carries no context id.
    """
    from a2a_protocol.server.helpers.payload import extract_thread_id_from_payload

    context_id = extract_thread_id_from_payload(payload)
    return build_persistence_observer(context_id)
