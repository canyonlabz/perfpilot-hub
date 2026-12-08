"""A2A-only runtime briefing for the orchestrator LLM.

``INSTRUCTIONS.md`` §1 already describes surfaces. A one-turn system
message restates the A2A voice so the AG-UI Tasks-panel copy in later
sections cannot override it. AG-UI does not call this helper.
"""

from __future__ import annotations

from typing import Any

A2A_SURFACE_BRIEFING = (
    "This request is on the A2A surface. After delegate_to_specialist, "
    "name each child taskId and tell the caller to GetTask or "
    "SubscribeToTask. Prefer SendStreamingMessage for long-running work. "
    "Do not mention the Tasks panel, CopilotKit, or the Web UI."
)

A2A_SEND_BRIEFING = (
    "This request is on the A2A surface (SendMessage). After "
    "delegate_to_specialist, do not call wait_for_specialist. Name each "
    "child taskId and tell the caller to GetTask or SubscribeToTask. "
    "Do not mention the Tasks panel, CopilotKit, or the Web UI."
)

A2A_STREAMING_BRIEFING = (
    "This request is on the A2A streaming surface (SendStreamingMessage). "
    "After delegate_to_specialist, call wait_for_specialist once for that "
    "task_id, then summarize the result in human-readable prose. If the "
    "wait returns status still_running, say the work is underway and name "
    "the child taskId. Do not call check_task_status in this turn. "
    "Do not mention the Tasks panel, CopilotKit, or the Web UI."
)


def a2a_surface_briefing(request_mode: str | None = None) -> str:
    """Return the one-turn A2A voice hint (never persisted).

    Omitting ``request_mode`` keeps the original briefing. ``send`` tells
    the model to return child task ids. ``streaming`` tells it to wait
    once and summarize.
    """
    mode = request_mode.strip().lower() if isinstance(request_mode, str) else ""
    if mode == "streaming":
        return A2A_STREAMING_BRIEFING
    if mode == "send":
        return A2A_SEND_BRIEFING
    return A2A_SURFACE_BRIEFING


def prepend_a2a_surface_briefing(
    messages: list[dict[str, Any]],
    request_mode: str | None = None,
) -> list[dict[str, Any]]:
    """Put the A2A briefing first so this turn cannot ignore §1."""
    return [
        {"role": "system", "content": a2a_surface_briefing(request_mode)},
        *messages,
    ]
