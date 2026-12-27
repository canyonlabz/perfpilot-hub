"""Transaction detail for the saved run."""
from typing import Any, cast

from prefab_ui.components import Column, DataTable, DataTableColumn, ExpandableRow, Grid, Progress, Tab, Tabs, Text

from adapters.blazemeter import METRICS


LIMIT = 10
COLUMNS = {
    "Transaction": "Request", "Samples": "Samples", "Errors": "Errors", "ErrorPct": "Error %",
    "Throughput": "Avg hits/s", "Min": "Min", "Mean": "Avg", "P90": "P90", "P95": "P95",
    "P99": "P99", "Max": "Max",
}


def top_requests(rows: list[dict[str, Any]], metric: str) -> list[dict[str, Any]]:
    """Rank before rounding and break ties by request name."""
    return sorted(rows, key=lambda r: (-r[metric], r["Transaction"]))[:LIMIT]


def transactions(rows: list[dict[str, Any]]) -> None:
    Text(f"Showing {min(len(rows), LIMIT)} of {len(rows)} requests · Rank by response time (ms)"
         " · Table sorting applies to this selection")
    with Tabs(value="P90"):
        for metric in METRICS:
            ranked = top_requests(rows, metric)
            title = "Avg" if metric == "Mean" else metric
            with Tab(title), Column(gap=3):
                # A fixed-width chart axis clips long test case and step names.
                # Let labels wrap at the left, and share one scale across the ranking.
                maximum = ranked[0][metric] or 1
                for row in ranked:
                    value = f"{round(row[metric], 2):g} ms"
                    with Grid(column_template="minmax(0, 38%) minmax(0, 1fr) max-content",
                              gap=2, align="center"):
                        Text(row["Transaction"], css_class="request-label text-sm")
                        Progress(value=row[metric], max=maximum, variant="info", ariaLabel=f"{row['Transaction']} {value}")
                        Text(value, css_class="text-sm font-medium")
                table = [
                    {key: round(row[key], 2) if isinstance(row.get(key), float) else row.get(key)
                     for key in COLUMNS}
                    for row in ranked
                ]
                DataTable(rows=cast(list[dict[str, Any] | ExpandableRow], table), columns=[
                    DataTableColumn(key=key, header=title, sortable=True)
                    for key, title in COLUMNS.items()
                ])
