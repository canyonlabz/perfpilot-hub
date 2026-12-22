"""Opt-in dashboard contract. Install the dashboard extra to run these tests."""
import json
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from _server_loader import server_modules

pytest.importorskip("prefab_ui")


@pytest.fixture
def dashboard(monkeypatch, tmp_path):
    monkeypatch.setenv("BLAZEMETER_DASHBOARD", "1")
    monkeypatch.setenv("PREFAB_BUNDLED_RENDERER", "1")
    monkeypatch.delenv("PREFAB_RENDERER_URL", raising=False)
    with server_modules("blazemeter-mcp", "blazemeter") as server:
        from dashboard import performance_dashboard as view

        monkeypatch.setattr(view, "load_config", lambda: {"artifacts": {"artifacts_path": tmp_path}})
        path = tmp_path / view.RUN / "blazemeter" / "aggregate_performance_report.csv"
        path.parent.mkdir(parents=True)
        labels = ["TC01_TS01_Login", "TC01_TS02_Homepage", "TC02_TS01_Show Cart",
                  "TC02_TS02_Add Product to Cart", "TC03_TS01_View Product",
                  "TC03_TS02_View Product API"]
        path.write_text(
            "labelName,samples,errorsCount,avgThroughput,avgResponseTime,90line,95line,99line,extra\n"
            "ALL,600,0,6.74,61.463,89,132,514,hidden-marker\n"
            + "".join(f"{label},100,0,1,32,51,{p95},725,hidden-marker\n"
                      for label, p95 in zip(labels, [261, 76, 44, 404, 40, 71])),
            encoding="utf-8",
        )
        yield server.mcp, view, path


@pytest.mark.asyncio
async def test_dashboard_contract(dashboard):
    server, view, path = dashboard
    before = path.read_bytes()
    baseline = Path(__file__).parent / "fixtures" / "catalog_baseline_fastmcp3.json"
    async with Client(server) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        entry = tools.pop("show_test_run_dashboard")
        assert {name: tool.input_schema for name, tool in tools.items()} == json.loads(
            baseline.read_text(encoding="utf-8"))
        uri = entry.meta["ui"]["resourceUri"]
        assert uri.startswith("ui://")
        resource, = await client.read_resource(uri)
        assert resource.mime_type == "text/html;profile=mcp-app"
        assert "<script" in resource.text
        result = await client.call_tool(entry.name, {"run_id": view.RUN})
        assert "600 samples, 0 errors, mean 61.46 ms, P95 132 ms" in result.content[0].text
        assert "$prefab" in result.structured_content
        payload = json.dumps(result.structured_content)
        assert "Add Product to Cart" in payload and "404 ms" in payload
        assert "hidden-marker" not in payload
        assert "Timeline unavailable" in payload
    assert before == path.read_bytes()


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
        view.show_test_run_dashboard("../84264638" if case == "run" else view.RUN)
    assert str(path) not in str(error.value)


def test_minute_rates_and_raw_field_isolation(dashboard, tmp_path):
    _, view, path = dashboard
    raw = path.with_name("test-results.csv")
    raw.write_text(
        "timeStamp,elapsed,allThreads,success,label,Hostname\n"
        "60000,10,3,true,TC01_TS01_Login,private-host\n"
        "59999,20,1,false,TC01_TS01_Login,private-host\n"
        "60900,50,7,true,TC01_TS01_Login,private-host\n"
    )
    window, points = view.read_timeline(tmp_path, {"Samples": 3, "Errors": 1})
    assert window == "01 Jan 1970 · 00:00:59–00:01:00 UTC"
    assert points == [
        dict(minute="00:00", count=1, hits=0.02, errors=1, errorRate=0.017, p90=20, mean=20, users=1),
        dict(minute="00:01", count=2, hits=0.03, errors=0, errorRate=0, p90=50, mean=30, users=7),
    ]
    with pytest.raises(ToolError):
        view.show_test_run_dashboard(view.RUN)  # Counts conflict with the aggregate.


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
    payload = json.dumps(view.show_test_run_dashboard(view.RUN).structured_content)
    assert payload.count('"LineChart"') == 6
    assert "P90 response time" in payload and "Average response time" in payload
    assert "private-host" not in payload and "hidden-marker" not in payload
    assert "89 s" in payload
    assert "bandwidth" not in payload.lower() and "27.32" not in payload
    assert view.read_snapshot(path.parents[2])[0]["avgBytes"] == 27.322


def test_request_stats_rerank_200_labels(dashboard, monkeypatch):
    _, view, _ = dashboard
    from dashboard.transactions import top_requests

    rows = [dict(Transaction=f"API-{i:03}", P90=i, Mean=i, P95=400-i, P99=500,
                 Min=0, Max=600, Samples=3, Errors=0, ErrorPct=0, Throughput=1.25)
            for i in range(200)]
    assert [r["P90"] for r in top_requests(rows, "P90")] == list(range(199, 189, -1))
    assert [r["P90"] for r in top_requests(rows, "P95")] == list(range(10))
    total = dict(Samples=600, Errors=0, Throughput=250, Mean=100, P90=180, P95=390)
    monkeypatch.setattr(view, "read_snapshot", lambda root: (total, rows))
    result = view.show_test_run_dashboard(view.RUN)
    payload = json.dumps(result.structured_content)
    assert "Showing 10 of 200" in payload and "600 samples" in payload
    assert "API-100" not in payload and "API-199" in payload and "API-000" in payload
    assert "Avg hits/s" in payload and "Error %" in payload


@pytest.mark.parametrize("value", ["-10", "NaN", ""])
def test_malformed_elapsed_is_rejected(dashboard, tmp_path, value):
    _, view, path = dashboard
    path.with_name("test-results.csv").write_text(
        f"timeStamp,elapsed,allThreads,success,label\n0,{value},1,true,TC01_TS01_Login\n"
    )
    with pytest.raises(ToolError, match="timeline"):
        view.read_timeline(tmp_path, {"Samples": 1, "Errors": 0})
