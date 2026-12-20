"""JMeter contract drafts for the FastMCP 4.2.10 upgrade (Claude).


"""
import json
from pathlib import Path

import pytest
from fastmcp import Client

from _server_loader import server_modules

S0 = Path(__file__).resolve().parent / "fixtures" / "catalog_baseline_fastmcp3.json"


@pytest.fixture(scope="module")
def jm():
    with server_modules("jmeter-mcp", "jmeter") as mod:
        yield mod


async def test_deprecated_tool_stays_hidden(jm):
    async with Client(jm.mcp) as c:
        names = {t.name for t in await c.list_tools()}
    assert "get_jmeter_run_summary" not in names
    assert len(names) == 19  # Codex baseline catalog count on 3.4.11 images


async def test_catalog_matches_v3_baseline(jm):
    if not S0.exists():
        pytest.skip("catalog baseline fixture not present")
    base = json.loads(S0.read_text())
    async with Client(jm.mcp) as c:
        tools = {t.name: t for t in await c.list_tools()}
    assert set(tools) == set(base)
    for name, t in tools.items():
        got = getattr(t, "input_schema", None) or getattr(t, "inputSchema", None)
        want = base[name]
        assert got == want, f"schema drift: {name}"
