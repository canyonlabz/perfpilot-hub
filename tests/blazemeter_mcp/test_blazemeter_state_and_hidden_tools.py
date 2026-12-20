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
