"""Unit tests for ``a2a_protocol.server.event_history`` (the A2A observer bind)."""

from __future__ import annotations

from a2a_protocol.server.utils.event_history import build_a2a_event_observer


def test_returns_none_for_stateless_request() -> None:
    # No resolved context id in the payload -> stateless -> no observer.
    assert build_a2a_event_observer(None) is None
    assert build_a2a_event_observer({}) is None
    assert build_a2a_event_observer({"_perfpilot_thread": {}}) is None


def test_returns_flushable_observer_with_context_id() -> None:
    payload = {"_perfpilot_thread": {"thread_id": "a2a-ctx-123"}}
    obs = build_a2a_event_observer(payload)
    assert obs is not None
    assert callable(getattr(obs, "flush", None))
