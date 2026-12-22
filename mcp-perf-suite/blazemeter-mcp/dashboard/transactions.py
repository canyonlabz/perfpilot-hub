"""Transaction detail for the saved run."""
from typing import Any, cast

from prefab_ui.components import Column, DataTable, DataTableColumn, ExpandableRow, Tab, Tabs, Text
from prefab_ui.components.charts import BarChart, ChartSeries

from .artifacts import METRICS


LIMIT = 10
CHART_LABELS = {
    "Homepage": "Home", "Add Product to Cart": "Add item", "Show Cart": "Cart",
    "View Product API": "Item API", "View Product": "Item",
}
COLUMNS = {
    "Transaction": "Request", "Samples": "Samples", "Errors": "Errors", "ErrorPct": "Error %",
    "Throughput": "Avg hits/s", "Min": "Min", "Mean": "Avg", "P90": "P90", "P95": "P95",
    "P99": "P99", "Max": "Max",
}


def top_requests(rows: list[dict[str, Any]], metric: str) -> list[dict[str, Any]]:
    """Rank before rounding and break ties by request name."""
    return sorted(rows, key=lambda r: (-r[metric], r["Transaction"]))[:LIMIT]


def transactions(rows: list[dict[str, Any]]) -> None:
    Text(f"Showing {min(len(rows), LIMIT)} of {len(rows)} requests · Rank by response time (ms)")
    with Tabs(value="P90"):
        for metric in METRICS:
            ranked = top_requests(rows, metric)
            with Tab(metric), Column(gap=3):
                Text(f"Highest {metric} · {ranked[0]['Transaction']} · {round(ranked[0][metric], 2):g} ms")
                BarChart(
                    data=[{"name": CHART_LABELS.get(r["Transaction"], r["Transaction"]),
                           "ms": r[metric]} for r in ranked],
                    series=[ChartSeries(dataKey="ms", label=f"{metric} (ms)")],
                    xAxis="name", horizontal=True, height=max(290, 44 * len(ranked)), showLegend=False,
                    showYAxis=True, animate=False,
                )
                table = [
                    {key: round(row[key], 2) if isinstance(row.get(key), float) else row.get(key)
                     for key in COLUMNS}
                    for row in ranked
                ]
                DataTable(rows=cast(list[dict[str, Any] | ExpandableRow], table), columns=[
                    DataTableColumn(key=key, header=title, sortable=True)
                    for key, title in COLUMNS.items()
                ])
