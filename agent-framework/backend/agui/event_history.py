"""Bind the durable event-history observer to a Web-UI conversation.

The Web UI keys its event stream by the CopilotKit thread id. This module
turns that thread id into the shared persistence observer so a CopilotKit
dispatch records its non-transient native events to `agent_stream_events`.
It imports no A2A code.
"""

from __future__ import annotations

from typing import Any, Optional

from stores.db_event_storage import build_persistence_observer


def build_copilotkit_event_observer(thread_id: Optional[str]) -> Optional[Any]:
    """Return a persistence observer bound to the CopilotKit thread id.

    Returns ``None`` when there is no thread id to key rows by.
    """
    return build_persistence_observer(thread_id)
