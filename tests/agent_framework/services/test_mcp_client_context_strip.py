"""Regression: the agent framework's injected run context must never reach the MCP gateway.

AG2 1.3.x injects its run context -- an object that holds the live, non-JSON-
serializable event stream -- into every tool invocation under a reserved
keyword. The generic ``**kwargs`` gateway-MCP wrappers in
``services.mcp_tool_registry`` forward their kwargs straight to the gateway, so
that reserved key must be dropped before dispatch. Otherwise the MCP request
serialization fails with ``Unable to serialize unknown type: MemoryStream`` and
every gateway tool call dies after the retry budget.

The strip happens at the single chokepoint every dispatch path shares:
``services.mcp_client.prepare_mcp_call`` via ``_strip_injected_run_context``.
"""

from __future__ import annotations

import json

from services import mcp_client


def _ctx_key() -> str:
    """The reserved keyword the agent framework injects the run context under."""
    from ag2.utils import CONTEXT_OPTION_NAME

    return CONTEXT_OPTION_NAME


class _FakeStream:
    """Stand-in for ``ag2.stream.MemoryStream``: not JSON-serializable."""


def test_strip_injected_run_context_removes_reserved_key():
    key = _ctx_key()
    out = mcp_client._strip_injected_run_context(
        {"workspace_id": "2069166", key: _FakeStream()}
    )
    assert key not in out
    assert out == {"workspace_id": "2069166"}
    # The surviving args are safe to serialize onto the MCP wire.
    json.dumps(out)


def test_strip_injected_run_context_handles_non_dict():
    assert mcp_client._strip_injected_run_context(None) == {}
    assert mcp_client._strip_injected_run_context("not-a-dict") == {}


def test_strip_injected_run_context_is_noop_without_reserved_key():
    args = {"workspace_id": "2069166", "limit": 50}
    assert mcp_client._strip_injected_run_context(args) == args


async def test_prepare_mcp_call_a2a_strips_injected_context(monkeypatch):
    # A2A surface (default): prepare_mcp_call passes args through, minus the
    # injected run context, so a non-serializable stream never reaches dispatch.
    monkeypatch.setattr(mcp_client, "_is_web_ui", lambda: False)
    key = _ctx_key()

    out = await mcp_client.prepare_mcp_call(
        "blazemeter_get_workspaces",
        {"account_id": "1995133", key: _FakeStream()},
    )

    assert key not in out
    assert out == {"account_id": "1995133"}
    json.dumps(out)
