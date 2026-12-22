"""Check the public failure contract over a real in-process FastMCP client."""
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastmcp import Client

from _server_loader import server_modules


@pytest.mark.asyncio
@pytest.mark.parametrize("case,code,retryable", [
    (401, "AUTHENTICATION_FAILED", False),
    (403, "ACCESS_DENIED", False),
    (404, "RUN_NOT_FOUND", False),
    (429, "RATE_LIMITED", True),
    (503, "SERVICE_UNAVAILABLE", True),
    ("credentials", "CREDENTIAL_LOOKUP_FAILED", False),
    ("timeout", "TRANSPORT_ERROR", True),
    ("unexpected", "SUMMARY_FETCH_FAILED", False),
    ("empty_master", "NO_RESULTS", False),
    ("empty_summary", "NO_RESULTS", False),
])
async def test_safe_summary_failure(case, code, retryable, monkeypatch, caplog):
    marker = "synthetic-private-value"
    with server_modules("blazemeter-mcp", "blazemeter") as server:
        from services import blazemeter_api as api

        headers = AsyncMock(return_value={})
        if case == "credentials":
            headers.side_effect = OSError(marker)

        def respond(request):
            if case == "timeout":
                raise httpx.ReadTimeout(marker)
            if case == "unexpected":
                raise RuntimeError(marker)
            if request.url.path.endswith("/summary"):
                if isinstance(case, int):
                    return httpx.Response(case, text=marker)
                data = {"summary": [] if case == "empty_summary" else [{"hits": 2}]}
            else:
                data = {} if case == "empty_master" else {"testId": 1}
            return httpx.Response(200, json={"result": data})

        client_type = httpx.AsyncClient
        write = Mock()
        monkeypatch.setattr(api, "BLAZEMETER_API_BASE", f"https://example.invalid/{marker}")
        monkeypatch.setattr(api, "get_headers", headers)
        monkeypatch.setattr(api, "get_ssl_verify_setting", lambda: True)
        monkeypatch.setattr(api, "write_test_config_json", write)
        monkeypatch.setattr(api.httpx, "AsyncClient", lambda **kwargs: client_type(
            transport=httpx.MockTransport(respond), trust_env=False))
        async with Client(server.mcp) as client:
            result = await client.call_tool("get_run_results", {"run_id": "1234567"})
        failure = result.structured_content
        assert not result.is_error
        assert failure["status"] == "failed" and failure["error_code"] == code
        assert failure["retryable"] is retryable
        assert failure.get("http_status") == (case if isinstance(case, int) else None)
        assert "details" not in failure and "sessions_id" not in failure
        assert marker not in str(failure) and marker not in str(result.content)
        assert marker not in caplog.text
        write.assert_not_called()
