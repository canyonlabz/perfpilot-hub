"""Prefab entry point for a saved BlazeMeter snapshot."""
from pathlib import Path
from typing import Any

from fastmcp.exceptions import ToolError
from fastmcp.tools import ToolResult
from prefab_ui.app import PrefabApp
from prefab_ui.components import Card, Column, Grid, Heading, Metric, Tab, Tabs, Text
from prefab_ui.components.charts import ChartSeries, LineChart, PieChart

from utils.config import load_config

from adapters.blazemeter import ArtifactError, read_run
from .transactions import transactions


def overview(total: dict[str, Any], points: list[dict[str, Any]]) -> None:
    samples, errors = total["Samples"], total["Errors"]
    outcomes = [
        {"outcome": "Pass", "rate": (samples - errors) / samples},
        {"outcome": "Fail", "rate": errors / samples},
    ]
    metrics = [
        ("Peak users", total.get("concurrency"), "VU"),
        ("Throughput", total["Throughput"], "hits/s"),
        ("Avg response time", total["Mean"], "ms"),
        ("P90 response", total["P90"], "ms"),
    ]
    with Grid(columns={"default": 1, "sm": 2}, gap=3):
        with Card(css_class="p-3"):
            Heading("Request outcomes", level=3)
            PieChart(
                data=outcomes, dataKey="rate", nameKey="outcome", height=142,
                css_class="request-outcomes", showTooltip=True, animate=False,
                valueFormat="percent:2", showLegend=False,
            )
            with Grid(columns=2, gap=2):
                for outcome in outcomes:
                    rate = outcome["rate"]
                    pct = f"{rate:.2%}"
                    if 0 < rate < 1 and pct in {"100.00%", "0.00%"}:
                        pct = ">99.99%" if rate > 0.5 else "<0.01%"
                    Text(f"{outcome['outcome']} {pct}",
                         css_class=f"request-{outcome['outcome']} text-center text-sm font-semibold")
        with Grid(columns=2, gap=3):
            for label, value, unit in metrics:
                if value is not None:
                    with Card(css_class="p-3"):
                        Metric(label=f"{label} ({unit})", value=f"{round(value, 2):g}")
    if not points:
        return
    with Grid(columns={"default": 1, "lg": 2}, gap=3):
        with Card(css_class="p-4"):
            Heading("Load", level=3)
            LineChart(data=points, xAxis="minute", height=220, showDots=True, animate=False,
                      series=[ChartSeries(dataKey="users", label="Peak VU", color="#7854db"),
                              ChartSeries(dataKey="hits", label="Hits/s", color="#0a947c"),
                              ChartSeries(dataKey="errors", label="Errors/min", color="#dc4545")])
        with Card(css_class="p-4"):
            Heading("P90 response time", level=3)
            LineChart(data=points, xAxis="minute", height=220, showDots=True, animate=False,
                      series=[ChartSeries(dataKey="p90", label="P90 (ms)", color="#d77910")])
    Text("P90 uses linear interpolation within each UTC minute. Rates use 60 seconds even for "
         "partial minutes. Cards use the run aggregate.", css_class="text-sm text-muted-foreground")


def timeline_report(points: list[dict[str, Any]]) -> None:
    Text("All requests · UTC minutes · Rates include partial minutes as full 60-second intervals.")
    with Grid(columns={"default": 1, "lg": 2}, gap=3):
        for key, title, unit, color in (
            ("errorRate", "Failed requests", "Errors/s", "#dc4545"),
            ("mean", "Average response time", "Avg (ms)", "#d77910"),
            ("hits", "Total throughput", "Hits/s", "#0a947c"),
            ("users", "Virtual users", "Peak VU", "#7854db"),
        ):
            with Card(css_class="p-4"):
                Heading(title, level=3)
                LineChart(data=points, xAxis="minute", height=180, showDots=True, animate=False,
                          series=[ChartSeries(dataKey=key, label=unit, color=color)])


def show_test_run_dashboard(test_run_id: str) -> ToolResult:
    """Explore a saved BlazeMeter test run by numeric test_run_id and cache its derived timeline."""
    root = Path(load_config()["artifacts"]["artifacts_path"])
    try:
        run = read_run(root, test_run_id, cache=True)
    except ArtifactError as exc:
        raise ToolError(str(exc)) from None
    total, rows = run.total, run.requests
    window, points = run.window, run.points
    note = ""
    if not points:
        note = "Timeline generation is in progress. Reopen the dashboard shortly."
    elif any(p["count"] == 0 for p in points):
        note = "Idle intervals have no samples. Response times and virtual users are unknown."
    with Column(gap=4) as view:
        Text(f"BLAZEMETER   /   SAVED RUN {test_run_id}", css_class="text-xs font-semibold tracking-wide")
        Heading("Performance test results", level=2)
        duration = f" · {total['duration']:g} s" if "duration" in total else ""
        Text(f"{total['Samples']} samples · {len(rows)} transactions{duration} · P95 {total['P95']:g} ms")
        if window:
            Text(f"Sample window · {window}")
        if note:
            Text(note)
        with Tabs(value="Summary"):
            with Tab("Summary"):
                with Column(gap=4):
                    overview(total, points)
            if points:
                with Tab("Timeline Report"):
                    with Column(gap=4):
                        timeline_report(points)
            with Tab("Request Stats"):
                with Column(gap=4):
                    transactions(rows)
    return ToolResult(
        content=f"Run {test_run_id} · {total['Samples']} samples, {total['Errors']} errors, "
                f"mean {total['Mean']:.2f} ms, P95 {total['P95']:g} ms. P90 {total['P90']:g} ms." + (f" {note}" if note else ""),
        structured_content=PrefabApp(view=view, css=[
            ".request-outcomes{--color-chart-1:#166534;--color-chart-2:#991b1b}",
            ".request-Pass::before,.request-Fail::before{content:'';display:inline-block;"
            "width:.65em;height:.65em;border-radius:50%;margin-right:.4em;background:#166534}"
            ".request-Fail::before{background:#991b1b}",
            ".request-label{white-space:normal;overflow-wrap:anywhere}",
        ]),
    )
