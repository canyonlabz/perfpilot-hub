"""PerfViz MCP dashboard contract against synthetic BlazeMeter exports."""
import importlib
import json
import sys
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

TEST_RUN_ID = "900123"


@pytest.fixture
def dashboard(monkeypatch, tmp_path):
    root = Path(__file__).resolve().parents[2] / "mcp-perf-suite" / "perfviz-mcp"
    monkeypatch.syspath_prepend(str(root))
    monkeypatch.setenv("PREFAB_BUNDLED_RENDERER", "1")
    monkeypatch.delenv("PREFAB_RENDERER_URL", raising=False)
    isolated = ("utils", "perfviz", "adapters", "dashboards")
    for key in list(sys.modules):
        if key.split(".")[0] in isolated:
            monkeypatch.delitem(sys.modules, key)
    try:
        server = importlib.import_module("perfviz")
        from dashboards.performance import performance_dashboard as view

        monkeypatch.setattr(view, "load_config", lambda: {"artifacts": {"artifacts_path": tmp_path}})
        path = tmp_path / TEST_RUN_ID / "blazemeter" / "aggregate_performance_report.csv"
        path.parent.mkdir(parents=True)
        labels = ["TC01_S01_Login", "TC01_TS02_Homepage", "TC02_TS01_Show Cart",
                  "TC02_TS02_Add Product to Cart", "TC03_TS01_View Product",
                  "TC03_TS02_View Product API"]
        path.write_text(
            "labelName,samples,errorsCount,avgThroughput,avgResponseTime,90line,95line,99line,extra\n"
            "ALL,600,0,6.74,61.463,89,132,514,hidden-marker\n"
            + "".join(f"{label},100,0,1,32,51,{p95},725,hidden-marker\n"
                      for label, p95 in zip(labels, [261, 76, 44, 404, 40, 71])),
            encoding="utf-8",
        )
        path.with_name("test-results.csv").write_text(
            "timeStamp,elapsed,allThreads,success,label\n"
            + "".join(f"0,30,7,true,{label}\n" * 100 for label in labels)
        )
        yield server.mcp, view, path
    finally:
        for key in list(sys.modules):
            if key.split(".")[0] in isolated:
                sys.modules.pop(key)


@pytest.mark.asyncio
async def test_dashboard_contract(dashboard):
    server, view, path = dashboard
    before = path.read_bytes()
    async with Client(server) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        entry = tools.pop("show_test_run_dashboard")
        assert not tools
        assert entry.input_schema["required"] == ["test_run_id"]
        uri = entry.meta["ui"]["resourceUri"]
        assert uri.startswith("ui://")
        resource, = await client.read_resource(uri)
        assert resource.mime_type == "text/html;profile=mcp-app"
        assert "<script" in resource.text
        result = await client.call_tool(entry.name, {"test_run_id": TEST_RUN_ID})
        assert "600 samples, 0 errors, mean 61.46 ms, P95 132 ms" in result.content[0].text
        assert "$prefab" in result.structured_content
        payload = json.dumps(result.structured_content)
        assert "TC01_S01_Login" in payload and "TC02_TS02_Add Product to Cart" in payload and "404 ms" in payload
        assert "hidden-marker" not in payload
        assert "P90 response time" in payload
        assert "Requests by minute" not in payload
        assert "Avg response time (ms)" in payload
        assert "Pass 100.00%" in payload and "Fail 0.00%" in payload
        assert payload.count('"type": "PieChart"') == 1
        assert "request-label" in payload and '"type": "Progress"' in payload
    assert before == path.read_bytes()


def test_request_outcome_rates_use_sample_counts(dashboard):
    _, view, _ = dashboard
    from prefab_ui.components import Column

    with Column() as summary:
        view.overview({"Samples": 200, "Errors": 1, "Throughput": 1, "Mean": 3, "P90": 4}, [])
    pie = summary.children[0].children[0].children[1]
    assert pie.data == [{"outcome": "Pass", "rate": 0.995}, {"outcome": "Fail", "rate": 0.005}]
    assert pie.show_tooltip and pie.value_format == "percent:2"


@pytest.mark.parametrize("case", ["missing", "duplicate", "nonfinite", "counts", "columns", "run"])
def test_reject_invalid_snapshot(dashboard, case):
    _, view, path = dashboard
    data = path.read_text(encoding="utf-8")
    if case == "missing":
        path.unlink()
    elif case == "duplicate":
        path.write_text(data + data.splitlines()[1] + "\n")
    elif case == "nonfinite":
        path.write_text(data.replace("61.463", "NaN"))
    elif case == "counts":
        path.write_text(data.replace("600", "601"))
    elif case == "columns":
        path.write_text(data.replace("95line", "unknown"))
    with pytest.raises(ToolError) as error:
        view.show_test_run_dashboard("../84264638" if case == "run" else TEST_RUN_ID)
    assert str(path) not in str(error.value)


def test_complete_dashboard(dashboard):
    _, view, path = dashboard
    data = path.read_text().replace("extra\n", "extra,duration,concurrency,avgBytes\n")
    path.write_text(data.replace("hidden-marker", "hidden-marker,89,7,27.322"))
    labels = [line.split(",")[0] for line in data.splitlines()[2:]]
    raw = path.with_name("test-results.csv")
    raw.write_text(
        "timeStamp,elapsed,allThreads,success,label,Hostname\n"
        + "".join(f"{59000+i*150},30,7,true,{labels[i % 6]},private-host\n" for i in range(600))
    )
    payload = json.dumps(view.show_test_run_dashboard(TEST_RUN_ID).structured_content)
    assert payload.count('"LineChart"') == 6
    assert "P90 response time" in payload and "Average response time" in payload
    assert "private-host" not in payload and "hidden-marker" not in payload
    assert "89 s" in payload
    assert "bandwidth" not in payload.lower() and "27.32" not in payload


def test_request_stats_rerank_200_labels(dashboard):
    _, view, path = dashboard
    from dashboards.performance.transactions import top_requests

    path.write_text(
        "labelName,samples,errorsCount,avgThroughput,avgResponseTime,90line,95line,99line,minResponseTime,maxResponseTime\n"
        "ALL,200,0,10,10,120,350,500,0,600\n"
        + "".join(f"TC{i:03}_S01_Login,1,0,1,10,{i},{400-i},500,0,600\n" for i in range(200)),
        encoding="utf-8",
    )
    path.with_name("test-results.csv").write_text(
        "timeStamp,elapsed,allThreads,success,label\n"
        + "".join(f"0,10,1,true,TC{i:03}_S01_Login\n" for i in range(200))
    )
    rows = view.read_run(path.parents[2], TEST_RUN_ID).requests
    assert [r["P90"] for r in top_requests(rows, "P90")] == list(range(199, 189, -1))
    assert [r["P90"] for r in top_requests(rows, "P95")] == list(range(10))
    assert [r["P90"] for r in top_requests(rows, "P99")] == list(range(10))
    payload = json.dumps(view.show_test_run_dashboard(TEST_RUN_ID).structured_content)
    assert "TC199_S01_Login" in payload and "TC000_S01_Login" in payload
    assert "TC100_S01_Login" not in payload
    assert "Showing 10 of 200" in payload
    assert "Avg hits/s" in payload and "Error %" in payload


@pytest.mark.parametrize("value", ["-10", "NaN", ""])
def test_malformed_elapsed_is_rejected(dashboard, tmp_path, value):
    _, view, path = dashboard
    path.with_name("test-results.csv").write_text(
        f"timeStamp,elapsed,allThreads,success,label\n0,{value},1,true,TC01_S01_Login\n"
    )
    with pytest.raises(ToolError, match="timeline"):
        view.show_test_run_dashboard(TEST_RUN_ID)


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["folder", "aggregate_performance_report.csv", "test-results.csv"])
async def test_missing_results_stop_before_rendering(dashboard, missing):
    server, _, path = dashboard
    if missing == "folder":
        path.parent.rename(path.parent.with_name("away"))
    else:
        path.with_name(missing).unlink()
    async with Client(server) as client:
        result = await client.call_tool("show_test_run_dashboard", {"test_run_id": TEST_RUN_ID},
                                        raise_on_error=False)
    assert result.is_error and not result.structured_content
    message = result.content[0].text
    assert TEST_RUN_ID in message and str(path.parent) not in message
    if missing == "folder":
        assert "Pull the BlazeMeter results" in message and "start a new test" in message
        assert not path.parent.exists()
    else:
        assert f"{missing} not found" in message


def test_busy_dashboard_keeps_aggregate_and_fallback(dashboard, monkeypatch):
    _, view, path = dashboard
    from processors import timeline_cache

    monkeypatch.setattr(timeline_cache, "_active", {path.parent.parent.resolve()})
    result = view.show_test_run_dashboard(TEST_RUN_ID)
    payload = json.dumps(result.structured_content)
    assert "Request Stats" in payload and "TC01_S01_Login" in payload
    assert "Timeline Report" not in payload and "LineChart" not in payload
    assert "in progress" in payload and "in progress" in result.content[0].text
    assert "600 samples" in result.content[0].text


def test_idle_gap_widget(dashboard):
    _, view, path = dashboard
    raw = path.with_name("test-results.csv")
    raw.write_text(raw.read_text().replace("0,30,7,true", "120000,30,7,true", 1))
    result = view.show_test_run_dashboard(TEST_RUN_ID)
    payload = json.dumps(result.structured_content)
    assert "Idle intervals" in result.content[0].text
    assert "00:01" in payload and "Timeline Report" in payload and "Request Stats" in payload
    assert '"p90": null' in payload
