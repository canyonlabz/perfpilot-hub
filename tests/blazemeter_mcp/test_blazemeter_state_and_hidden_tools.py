"""BlazeMeter contract drafts for the FastMCP 4.2.10 upgrade (Claude).

Needs the server's
config to load (config.windows.yaml or config.yaml); if import fails, report
the exact error rather than editing config.
"""
import json
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP, Context

from _server_loader import server_modules

S0 = Path(__file__).resolve().parent / "fixtures" / "catalog_baseline_fastmcp3.json"
DEPRECATED = {"download_artifacts_zip", "extract_artifact_zip", "process_extracted_files"}


@pytest.fixture(scope="module")
def bz():
    with server_modules("blazemeter-mcp", "blazemeter") as mod:
        import services.blazemeter_api as api
        yield mod, api


async def test_deprecated_tools_stay_hidden(bz):
    mod, _ = bz
    async with Client(mod.mcp) as c:
        names = {t.name for t in await c.list_tools()}
    assert not (names & DEPRECATED), names & DEPRECATED
    assert "process_session_artifacts" in names
    assert len(names) == 18  # Codex baseline catalog count on 3.4.11 images


async def test_catalog_matches_v3_baseline(bz):
    if not S0.exists():
        pytest.skip("catalog baseline fixture not present")
    mod, _ = bz
    base = json.loads(S0.read_text())
    async with Client(mod.mcp) as c:
        tools = {t.name: t for t in await c.list_tools()}
        assert await c.list_resources() == []
    assert set(tools) == set(base)
    # Reads input_schema; falls back for 3.x. Differences are findings, not auto-fixes.
    for name, t in tools.items():
        got = getattr(t, "input_schema", None) or getattr(t, "inputSchema", None)
        want = base[name]
        assert got == want, f"schema drift: {name}"


class _Resp:
    def __init__(self, payload):
        self._p = payload
    def raise_for_status(self):
        pass
    def json(self):
        return self._p


def _fake_client(payload):
    class _C:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def get(self, *a, **k):
            return _Resp(payload)
    return _C


async def test_state_written_then_read_in_same_request(bz, monkeypatch):
    """Mirrors blazemeter_api.py:449 (set_state) then :646 (get_state)."""
    _, api = bz
    payload = {"result": {"data": [{"filename": "artifacts.zip", "dataUrl": "https://example.invalid/a.zip"}]}}
    monkeypatch.setattr(api.httpx, "AsyncClient", _fake_client(payload))

    async def _hdrs(extra=None):
        return {}
    monkeypatch.setattr(api, "get_headers", _hdrs)
    monkeypatch.setattr(api, "get_ssl_verify_setting", lambda: True)

    probe = FastMCP("probe")

    @probe.tool
    async def probe_same_request(ctx: Context) -> dict:
        await api.get_session_artifacts("s-1", ctx)
        return {"url": await ctx.get_state("artifact_zip_url")}

    async with Client(probe) as c:
        res = await c.call_tool("probe_same_request", {})
    assert res.data["url"] == "https://example.invalid/a.zip"


async def test_state_across_requests_is_recorded(bz, monkeypatch, record_property):
    """Informational: records whether state survives to a second request."""
    probe = FastMCP("probe2")

    @probe.tool
    async def put(ctx: Context) -> str:
        await ctx.set_state("k", "v")
        return "ok"

    @probe.tool
    async def get(ctx: Context) -> dict:
        return {"v": await ctx.get_state("k")}

    async with Client(probe) as c:
        await c.call_tool("put", {})
        res = await c.call_tool("get", {})
    record_property("cross_request_state_value", repr(res.data["v"]))
    print("cross_request_state_value =", repr(res.data["v"]))


def _summary_client(master, summary):
    class _C:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def get(self, url, *a, **k):
            if str(url).endswith("/reports/default/summary"):
                return _Resp({"result": {"summary": [summary]}})
            return _Resp({"result": master})
    return _C


async def test_get_run_results_returns_summary_dict(bz, monkeypatch):
    mod, api = bz
    master = {
        "testId": 98765,
        "name": "My Load Test",
        "projectId": 1,
        "sessionsId": ["r-abc123"],
        "created": 1755803280,
        "ended": 1755805080,
        "maxUsers": 1000,
    }
    summary = {
        "hits": 10,
        "failed": 0,
        "maxUsers": 1000,
        "min": 88,
        "max": 120,
        "avg": 100,
        "tp90": 110,
    }
    monkeypatch.setattr(api.httpx, "AsyncClient", _summary_client(master, summary))
    monkeypatch.setattr(api, "get_headers", _headers)
    monkeypatch.setattr(api, "get_ssl_verify_setting", lambda: True)
    monkeypatch.setattr(api, "write_test_config_json", lambda run_id, fields: "test_config.json")

    async with Client(mod.mcp) as client:
        result = await client.call_tool("get_run_results", {"run_id": "1234567"})
    assert result.structured_content["run_id"] == "1234567"
    assert result.structured_content["sessions_id"] == ["r-abc123"]
    assert result.structured_content["samples_total"] == 10
    tool = next(t for t in await _list_tools(mod) if t.name == "get_run_results")
    schema = getattr(tool, "output_schema", None) or getattr(tool, "outputSchema", None)
    assert schema == {"additionalProperties": True, "type": "object"}


async def test_get_run_results_error_returns_dict(bz, monkeypatch):
    mod, api = bz

    class _Boom:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def get(self, *a, **k):
            raise RuntimeError("simulated fetch failure")

    monkeypatch.setattr(api.httpx, "AsyncClient", _Boom)
    monkeypatch.setattr(api, "get_headers", _headers)
    monkeypatch.setattr(api, "get_ssl_verify_setting", lambda: True)

    async with Client(mod.mcp) as client:
        result = await client.call_tool("get_run_results", {"run_id": "1234567"})
    assert result.structured_content["status"] == "failed"
    assert "Could not fetch summary for run 1234567" in result.structured_content["error"]


async def test_get_shared_folders_accepts_omitted_workspace_id(bz, monkeypatch):
    mod, api = bz
    monkeypatch.setattr(api, "BLAZEMETER_WORKSPACE_ID", None)

    async with Client(mod.mcp) as client:
        result = await client.call_tool("get_shared_folders", {})
    assert json.loads(result.content[0].text) == [{
        "error": "workspace_id not provided and BLAZEMETER_WORKSPACE_ID is not set."
    }]


async def test_upload_test_files_ctx_stays_injected(bz):
    mod, _ = bz
    async with Client(mod.mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        schema = tools["upload_test_files"].input_schema
        result = await client.call_tool(
            "upload_test_files",
            {"test_id": "", "paths": ["/tmp/x"]},
        )
    assert "ctx" not in schema.get("properties", {})
    assert schema.get("required") == ["test_id", "paths"]
    assert result.structured_content["status"] == "error"
    assert result.structured_content["error"] == "test_id is required."


async def test_get_headers_accepts_omitted_extra(bz, monkeypatch):
    _, api = bz

    async def _no_user_fields(_provider):
        return None

    monkeypatch.setattr(api, "BLAZEMETER_API_KEY", "test-key")
    monkeypatch.setattr(api, "BLAZEMETER_API_SECRET", "test-secret")
    monkeypatch.setattr(
        "utils.credential_resolver.resolve_user_fields",
        _no_user_fields,
    )

    headers = await api.get_headers()
    assert "Authorization" in headers
    assert "Content-Type" not in headers

    merged = await api.get_headers({"Content-Type": "application/json"})
    assert merged["Content-Type"] == "application/json"
    assert "Authorization" in merged


async def test_process_extracted_artifact_files_records_paths_and_errors(
    bz, monkeypatch, tmp_path
):
    _, api = bz
    monkeypatch.setattr(api, "artifacts_base", str(tmp_path))
    extracted = tmp_path / "extracted"
    extracted.mkdir()
    kpi = extracted / "kpi.jtl"
    log = extracted / "jmeter.log"
    kpi.write_text("kpi", encoding="utf-8")
    log.write_text("log", encoding="utf-8")

    result = await api.process_extracted_artifact_files(
        "run-1", [str(kpi), str(log)], None
    )
    assert result["errors"] == []
    assert result["csv_path"].endswith("test-results.csv")
    assert result["log_path"].endswith("jmeter.log")
    assert Path(result["csv_path"]).is_file()
    assert Path(result["log_path"]).is_file()

    missing = await api.process_extracted_artifact_files("run-2", [], None)
    assert missing["errors"] == [
        "kpi.jtl (metrics) not found.",
        "jmeter.log not found.",
    ]


async def test_upload_to_shared_folder_accepts_missing_context(bz):
    mod, api = bz
    result = await api.upload_to_shared_folder(
        "folder-1", "/does/not/exist.csv", None
    )
    assert result["status"] == "failed"
    assert "Path not found" in result["error"]

    async with Client(mod.mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
    schema = tools["upload_to_shared_folder"].input_schema
    assert "ctx" not in schema.get("properties", {})
    assert set(schema.get("required", [])) == {"folder_id", "path"}


async def _headers(extra=None):
    return {}


async def _list_tools(mod):
    async with Client(mod.mcp) as client:
        return await client.list_tools()
