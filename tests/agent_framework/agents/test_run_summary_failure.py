"""A failed run lookup must stop before session extraction."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from test_execution_agent_gateway_registration import _load_execution_agent_module


FAILURE = {
    "status": "failed", "error": "BlazeMeter denied access (HTTP 403).",
    "http_status": 403, "error_code": "ACCESS_DENIED", "retryable": False,
    "details": "private-marker",
}


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [FAILURE, {"result": FAILURE}, {"error": FAILURE["error"]}])
async def test_extraction_preserves_summary_failure(payload):
    agent = _load_execution_agent_module()
    call = AsyncMock(return_value=SimpleNamespace(data=payload))
    result = await agent._extract_test_run_artifacts_with_client(
        "1234567", None, SimpleNamespace(call_tool=call), _retry_delay_seconds=0)
    call.assert_awaited_once_with("blazemeter_get_run_results", {"run_id": "1234567"})
    step = result["steps"]["get_run_results"]
    assert step["status"] == "failed" and step["error"] == FAILURE["error"]
    assert "private-marker" not in json.dumps(result)
    assert "succeeded but returned no" not in str(result)


@pytest.mark.asyncio
async def test_lookup_failure_distinct_from_missing_sessions(monkeypatch):
    from services import mcp_client
    from services.helpers import mcp_passthrough as pt

    client = MagicMock()
    client.__aenter__.return_value = client
    client.call_tool = AsyncMock(return_value=SimpleNamespace(data=FAILURE))
    monkeypatch.setattr(mcp_client, "MCPClient", lambda config: client)
    monkeypatch.setattr(mcp_client, "build_client_config", lambda namespaces: None)
    args = {"run_id": "1234567"}
    result = await pt.passthrough_process_session_artifacts(args)
    client.call_tool.assert_awaited_once_with("blazemeter_get_run_results", args)
    assert not result["ok"] and result["attempts"] == 1
    assert result["error"]["type"] == "SummaryLookupFailed"
    upstream = result["error"]["upstream"]
    assert upstream["message"] == FAILURE["error"] and upstream["http_status"] == 403
    assert "private-marker" not in json.dumps(result)
    specialist = await pt.call_mcp_tool_passthrough_for_specialist(
        "blazemeter_get_run_results", args, ["blazemeter"])
    assert not specialist["ok"] and specialist["error"] == upstream
    client.call_tool.return_value = SimpleNamespace(data={"sessions_id": []})
    missing = await pt.passthrough_process_session_artifacts(args)
    assert missing["error"]["type"] == "MissingSessionsId"
    assert "upstream" not in missing["error"]


def test_status_only_and_valid_success():
    from services.helpers.mcp_passthrough import run_summary_failure

    assert run_summary_failure({"status": "failed"})["message"]
    assert run_summary_failure({"sessions_id": ["one"], "error_count": 7}) is None
