"""Gateway proxy UI resource URI contract for FastMCP 4.2.10 mounts.

All gateway-mcp imports happen inside scoped loaders so that combined
test runs with agent-framework suites do not leak gateway ``utils`` into
the backend ``utils`` namespace.
"""

from __future__ import annotations

import hashlib
import importlib
import os
import sys
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.tools import Tool

from _gateway_loader import GATEWAY_ROOT, gateway_modules

MOUNT_ENV = (
    "MCP_URL_JMETER",
    "MCP_URL_BLAZEMETER",
    "MCP_URL_DATADOG",
    "MCP_URL_PERFANALYSIS",
    "MCP_URL_PERFREPORT",
    "MCP_URL_CONFLUENCE",
    "MCP_URL_PERFMEMORY",
    "MCP_URL_GITHUB",
    "MCP_URL_PERFVIZ",
    "PERFVIZ_ENABLED",
)


def _load_tool_namespace():
    """Import ``utils.tool_namespace`` from gateway-mcp in isolation."""
    saved_path = list(sys.path)
    saved = {
        key: mod
        for key, mod in sys.modules.items()
        if key == "utils" or key.startswith("utils.")
    }
    for key in saved:
        sys.modules.pop(key, None)
    sys.path.insert(0, str(GATEWAY_ROOT))
    try:
        mod = importlib.import_module("utils.tool_namespace")
        return mod
    finally:
        for key in [key for key in sys.modules if key == "utils" or key.startswith("utils.")]:
            sys.modules.pop(key, None)
        sys.path[:] = saved_path
        sys.modules.update(saved)


def _clear_mount_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in MOUNT_ENV:
        monkeypatch.delenv(name, raising=False)


def _ui_uri(tool) -> str | None:
    meta = tool.meta or {}
    ui = meta.get("ui") if isinstance(meta, dict) else None
    if isinstance(ui, dict):
        uri = ui.get("resourceUri")
        return uri if isinstance(uri, str) else None
    return None


async def _read(client: Client, uri: str):
    contents = await client.read_resource(uri)
    body = contents[0]
    return body.text, getattr(body, "mime_type", None)


# ---------------------------------------------------------------------------
# Unit tests for the namespace helper (CR-02 regression included)
# ---------------------------------------------------------------------------

def test_namespace_resource_uri_matches_fastmcp_rule():
    tn = _load_tool_namespace()
    assert (
        tn.namespace_resource_uri("ui://prefab/renderer/abc/renderer.html", "blazemeter")
        == "ui://blazemeter/prefab/renderer/abc/renderer.html"
    )
    assert tn.namespace_resource_uri("urn:example:config", "blazemeter") == "urn:example:config"


def test_same_name_child_uri_is_still_namespaced():
    """CR-02: a child path starting with the namespace must still be prefixed."""
    tn = _load_tool_namespace()
    assert (
        tn.namespace_resource_uri("ui://blazemeter/view.html", "blazemeter")
        == "ui://blazemeter/blazemeter/view.html"
    )


def test_rewrite_tool_ui_uris_copies_metadata_and_legacy_key():
    tn = _load_tool_namespace()
    original_ui = {"resourceUri": "ui://custom/view.html", "visibility": ["model"]}
    original_meta = {
        "ui": original_ui,
        "ui/resourceUri": "ui://custom/view.html",
        "keep": "yes",
    }
    tool = Tool(name="show_custom", parameters={}, meta=original_meta)
    rewritten = tn.rewrite_tool_ui_uris(tool, "blazemeter")

    assert rewritten is not tool
    assert tool.meta == original_meta
    assert original_ui["resourceUri"] == "ui://custom/view.html"
    assert rewritten.meta["ui"]["resourceUri"] == "ui://blazemeter/custom/view.html"
    assert rewritten.meta["ui"]["visibility"] == ["model"]
    assert rewritten.meta["ui/resourceUri"] == "ui://blazemeter/custom/view.html"
    assert rewritten.meta["keep"] == "yes"


def test_rewrite_leaves_tools_without_ui_unchanged():
    tn = _load_tool_namespace()
    tool = Tool(name="ping", parameters={}, meta={"keep": "yes"})
    assert tn.rewrite_tool_ui_uris(tool, "blazemeter") is tool


# ---------------------------------------------------------------------------
# Real proxy regression (unmodified Gateway reproduces the original failure)
# ---------------------------------------------------------------------------

async def test_unmodified_proxy_advertised_uri_is_unreadable(prefab_child, monkeypatch):
    """Reproduce the FastMCP 4.2.10 proxy failure before the Gateway transform."""
    from fastmcp import FastMCP
    from fastmcp.server import create_proxy

    parent = FastMCP("unmodified-gateway")
    parent.mount(create_proxy(prefab_child.url), namespace="blazemeter")
    async with Client(parent) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        advertised = _ui_uri(tools["blazemeter_show_view"])
        listed = [str(resource.uri) for resource in await client.list_resources()]
        assert advertised.startswith("ui://prefab/renderer/")
        assert advertised not in listed
        assert any(uri.startswith("ui://blazemeter/prefab/renderer/") for uri in listed)
        with pytest.raises(Exception, match="Resource not found"):
            await client.read_resource(advertised)


# ---------------------------------------------------------------------------
# Gateway with transform — full contract
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("namespace", ["blazemeter", "perfviz"])
async def test_gateway_advertised_prefab_uri_is_readable(prefab_child, monkeypatch, namespace):
    _clear_mount_env(monkeypatch)
    monkeypatch.setenv(f"MCP_URL_{namespace.upper()}", prefab_child.url)
    tool_name = f"{namespace}_show_view"
    with gateway_modules() as gateway:
        async with Client(prefab_child.url) as child, Client(gateway.gateway) as client:
            child_tools = {tool.name: tool for tool in await child.list_tools()}
            child_uri = _ui_uri(child_tools["show_view"])
            child_html, child_mime = await _read(child, child_uri)

            tools = {tool.name: tool for tool in await client.list_tools()}
            advertised = _ui_uri(tools[tool_name])
            listed = [str(resource.uri) for resource in await client.list_resources()]
            assert advertised == f"ui://{namespace}/{child_uri.split('://', 1)[1]}"
            assert advertised in listed
            html, mime = await _read(client, advertised)
            assert mime == child_mime == "text/html;profile=mcp-app"
            assert html == child_html
            assert hashlib.sha256(html.encode()).hexdigest() == hashlib.sha256(
                child_html.encode()
            ).hexdigest()

            looked_up = await gateway.gateway.get_tool(tool_name)
            assert _ui_uri(looked_up) == advertised

            again = {tool.name: tool for tool in await client.list_tools()}
            assert _ui_uri(again[tool_name]) == advertised

            child_after = {tool.name: tool for tool in await child.list_tools()}
            assert _ui_uri(child_after["show_view"]) == child_uri


async def test_perfviz_opt_out_preserves_other_mounts(prefab_child, monkeypatch):
    _clear_mount_env(monkeypatch)
    monkeypatch.setenv("PERFVIZ_ENABLED", "false")
    monkeypatch.setenv("MCP_URL_PERFVIZ", prefab_child.url)
    monkeypatch.setenv("MCP_URL_BLAZEMETER", prefab_child.url)
    with gateway_modules() as gateway:
        async with Client(gateway.gateway) as client:
            names = {tool.name for tool in await client.list_tools()}
            assert "blazemeter_show_view" in names
            assert not any(name.startswith("perfviz_") for name in names)
            assert not any(str(r.uri).startswith("ui://perfviz/") for r in await client.list_resources())
        monkeypatch.delenv("MCP_URL_PERFVIZ")
        monkeypatch.setitem(gateway.mcp_urls_cfg, "perfviz", prefab_child.url)
        assert gateway._resolve_url("perfviz", "MCP_URL_PERFVIZ") == ""
        monkeypatch.setenv("PERFVIZ_ENABLED", "true")
        assert gateway._resolve_url("perfviz", "MCP_URL_PERFVIZ") == prefab_child.url
        monkeypatch.setenv("PERFVIZ_ENABLED", "invalid")
        with pytest.raises(ValueError, match="PERFVIZ_ENABLED"):
            gateway._resolve_url("perfviz", "MCP_URL_PERFVIZ")


async def test_gateway_custom_ui_and_ordinary_resource(prefab_child, monkeypatch):
    _clear_mount_env(monkeypatch)
    monkeypatch.setenv("MCP_URL_BLAZEMETER", prefab_child.url)
    with gateway_modules() as gateway:
        async with Client(gateway.gateway) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            advertised = _ui_uri(tools["blazemeter_show_custom"])
            listed = [str(resource.uri) for resource in await client.list_resources()]
            assert advertised == "ui://blazemeter/custom/view.html"
            assert advertised in listed
            html, mime = await _read(client, advertised)
            assert html == "<html>blazemeter</html>"
            assert mime == "text/html;profile=mcp-app"

            ordinary = await client.read_resource("data://blazemeter/plain")
            assert ordinary[0].text == "blazemeter-ordinary"
            with pytest.raises(Exception, match="Resource not found"):
                await client.read_resource("data://plain")
            with pytest.raises(Exception, match="Resource not found"):
                await client.read_resource("ui://custom/view.html")


async def test_two_mounts_with_identical_renderer_hashes(
    prefab_child, second_prefab_child, monkeypatch
):
    _clear_mount_env(monkeypatch)
    monkeypatch.setenv("MCP_URL_BLAZEMETER", prefab_child.url)
    monkeypatch.setenv("MCP_URL_DATADOG", second_prefab_child.url)
    with gateway_modules() as gateway:
        async with Client(prefab_child.url) as child, Client(gateway.gateway) as client:
            child_uri = _ui_uri(
                {tool.name: tool for tool in await child.list_tools()}["show_view"]
            )
            child_html, _ = await _read(child, child_uri)
            tools = {tool.name: tool for tool in await client.list_tools()}
            listed = [str(resource.uri) for resource in await client.list_resources()]
            first = _ui_uri(tools["blazemeter_show_view"])
            second = _ui_uri(tools["datadog_show_view"])
            assert first != second
            assert first == f"ui://blazemeter/{child_uri.split('://', 1)[1]}"
            assert second == f"ui://datadog/{child_uri.split('://', 1)[1]}"
            assert first in listed and second in listed
            first_html, first_mime = await _read(client, first)
            second_html, second_mime = await _read(client, second)
            assert first_html == second_html == child_html
            assert first_mime == second_mime == "text/html;profile=mcp-app"
            with pytest.raises(Exception, match="Resource not found"):
                await client.read_resource(child_uri)


async def test_same_name_child_uri_through_gateway(same_name_child, monkeypatch):
    """CR-02 regression: child URI starting with the mount namespace."""
    _clear_mount_env(monkeypatch)
    monkeypatch.setenv("MCP_URL_BLAZEMETER", same_name_child.url)
    with gateway_modules() as gateway:
        async with Client(same_name_child.url) as child, Client(gateway.gateway) as client:
            child_tools = {tool.name: tool for tool in await child.list_tools()}
            child_uri = _ui_uri(child_tools["show_same_name"])
            assert child_uri == "ui://blazemeter/view.html"

            tools = {tool.name: tool for tool in await client.list_tools()}
            advertised = _ui_uri(tools["blazemeter_show_same_name"])
            listed = [str(resource.uri) for resource in await client.list_resources()]
            assert advertised == "ui://blazemeter/blazemeter/view.html"
            assert advertised in listed
            html, mime = await _read(client, advertised)
            assert html == "<html>same-name</html>"
            assert mime == "text/html;profile=mcp-app"

            looked_up = await gateway.gateway.get_tool("blazemeter_show_same_name")
            assert _ui_uri(looked_up) == advertised

            again = {tool.name: tool for tool in await client.list_tools()}
            assert _ui_uri(again["blazemeter_show_same_name"]) == advertised

            child_after = {tool.name: tool for tool in await child.list_tools()}
            assert _ui_uri(child_after["show_same_name"]) == child_uri


async def test_default_catalog_tools_and_schemas_unchanged(plain_child, monkeypatch):
    _clear_mount_env(monkeypatch)
    monkeypatch.setenv("MCP_URL_JMETER", plain_child.url)
    with gateway_modules() as gateway:
        async with Client(plain_child.url) as child, Client(gateway.gateway) as client:
            child_tools = {tool.name: tool for tool in await child.list_tools()}
            gateway_tools = {tool.name: tool for tool in await client.list_tools()}
            assert set(gateway_tools) == {"jmeter_ping", "jmeter_echo"}
            assert gateway_tools["jmeter_ping"].input_schema == child_tools["ping"].input_schema
            assert gateway_tools["jmeter_echo"].input_schema == child_tools["echo"].input_schema
            assert _ui_uri(gateway_tools["jmeter_ping"]) is None
            listed = [str(resource.uri) for resource in await client.list_resources()]
            assert listed == ["data://jmeter/plain"]
            body = await client.read_resource("data://jmeter/plain")
            assert body[0].text == "jmeter-ordinary"
            echoed = await client.call_tool("jmeter_echo", {"text": "ok"})
            assert echoed.content[0].text == "ok"


async def test_current_opt_in_dashboard_through_gateway(monkeypatch):
    pytest.importorskip("prefab_ui")
    artifacts = (
        Path(__file__).resolve().parents[2]
        / "mcp-perf-suite"
        / "artifacts"
        / "84264638"
        / "blazemeter"
        / "aggregate_performance_report.csv"
    )
    if not artifacts.is_file():
        pytest.skip("saved aggregate CSV is not present")

    # Import from the gateway_mcp conftest by path so combined runs with
    # agent-framework do not resolve to tests/agent_framework/conftest.py.
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location(
        "gateway_mcp_conftest",
        Path(__file__).resolve().parent / "conftest.py",
    )
    _gw_conftest = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_gw_conftest)
    HttpMcpServer = _gw_conftest.HttpMcpServer

    blazemeter_root = Path(__file__).resolve().parents[2] / "mcp-perf-suite" / "blazemeter-mcp"

    isolated = ("services", "utils", "dashboard", "blazemeter")
    saved_cwd = os.getcwd()
    saved_env_dashboard = os.environ.get("BLAZEMETER_DASHBOARD")
    saved_env_bundled = os.environ.get("PREFAB_BUNDLED_RENDERER")
    saved_env_renderer = os.environ.get("PREFAB_RENDERER_URL")
    saved_modules = {
        key: module
        for key, module in sys.modules.items()
        if key.split(".")[0] in isolated
    }
    for key in saved_modules:
        sys.modules.pop(key, None)
    sys.path.insert(0, str(blazemeter_root))
    os.environ["BLAZEMETER_DASHBOARD"] = "1"
    os.environ["PREFAB_BUNDLED_RENDERER"] = "1"
    os.environ.pop("PREFAB_RENDERER_URL", None)
    os.chdir(blazemeter_root)
    child = None
    try:
        blazemeter = importlib.import_module("blazemeter")
        child = HttpMcpServer(blazemeter.mcp, path="/perfpilot-mcp-blazemeter/mcp")
        child.start()
    finally:
        os.chdir(saved_cwd)
        for key in [key for key in sys.modules if key.split(".")[0] in isolated]:
            sys.modules.pop(key, None)
        sys.modules.update(saved_modules)
        if str(blazemeter_root) in sys.path:
            sys.path.remove(str(blazemeter_root))
        # Restore env to avoid leaking into subsequent BlazeMeter baseline tests
        if saved_env_dashboard is None:
            os.environ.pop("BLAZEMETER_DASHBOARD", None)
        else:
            os.environ["BLAZEMETER_DASHBOARD"] = saved_env_dashboard
        if saved_env_bundled is None:
            os.environ.pop("PREFAB_BUNDLED_RENDERER", None)
        else:
            os.environ["PREFAB_BUNDLED_RENDERER"] = saved_env_bundled
        if saved_env_renderer is not None:
            os.environ["PREFAB_RENDERER_URL"] = saved_env_renderer

    assert child is not None, "BlazeMeter child server failed to start"
    try:
        _clear_mount_env(monkeypatch)
        monkeypatch.setenv("MCP_URL_BLAZEMETER", child.url)
        with gateway_modules() as gateway:
            async with Client(child.url) as direct, Client(gateway.gateway) as client:
                direct_tools = {tool.name: tool for tool in await direct.list_tools()}
                assert "show_test_run_dashboard" in direct_tools
                child_uri = _ui_uri(direct_tools["show_test_run_dashboard"])
                child_html, child_mime = await _read(direct, child_uri)

                tools = {tool.name: tool for tool in await client.list_tools()}
                advertised = _ui_uri(tools["blazemeter_show_test_run_dashboard"])
                listed = [str(resource.uri) for resource in await client.list_resources()]
                assert advertised == f"ui://blazemeter/{child_uri.split('://', 1)[1]}"
                assert advertised in listed
                html, mime = await _read(client, advertised)
                assert mime == child_mime == "text/html;profile=mcp-app"
                assert html == child_html
                result = await client.call_tool(
                    "blazemeter_show_test_run_dashboard", {"run_id": "84264638"}
                )
                assert "600 samples, 0 errors, mean 61.46 ms, P95 132 ms" in result.content[0].text
    finally:
        child.stop()
