"""Unit tests for ``agui.event_history`` (the Web-UI observer bind)."""

from __future__ import annotations

from agui.event_history import build_copilotkit_event_observer


def test_returns_none_without_thread_id() -> None:
    assert build_copilotkit_event_observer(None) is None
    assert build_copilotkit_event_observer("") is None


def test_returns_flushable_observer_with_thread_id() -> None:
    obs = build_copilotkit_event_observer("copilotkit-thread-1")
    assert obs is not None
    assert callable(getattr(obs, "flush", None))
