"""Offline, single-run dashboard. Only the approved aggregate fields leave the server."""

import csv
import math
from pathlib import Path
from typing import Any

from fastmcp.exceptions import ToolError


RUN = "84264638"
METRICS = {"Mean": "avgResponseTime", "P90": "90line", "P95": "95line", "P99": "99line"}
LABELS = {
    "TC01_TS01_Login": "Login",
    "TC01_TS02_Homepage": "Homepage",
    "TC02_TS01_Show Cart": "Show Cart",
    "TC02_TS02_Add Product to Cart": "Add Product to Cart",
    "TC03_TS01_View Product": "View Product",
    "TC03_TS02_View Product API": "View Product API",
}


def read_snapshot(root: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Fail closed on an incomplete, redirected or inconsistent saved export."""
    try:
        base = root.resolve(strict=True)
        path = base / RUN / "blazemeter" / "aggregate_performance_report.csv"
        if path.resolve(strict=True) != path or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError
        records: dict[str, dict[str, Any]] = {}
        with path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            fields = reader.fieldnames or []
            if len(fields) != len(set(fields)):
                raise ValueError
            for record in reader:
                label = record["labelName"]
                if label in records or (label != "ALL" and label not in LABELS):
                    raise ValueError
                values: dict[str, Any] = {key: float(record[field]) for key, field in METRICS.items()}
                values["Throughput"] = float(record["avgThroughput"])
                for key, field in (("Min", "minResponseTime"), ("Max", "maxResponseTime")):
                    if field in record:
                        values[key] = float(record[field])
                if any(not math.isfinite(v) or v < 0 for v in values.values()):
                    raise ValueError
                values["Samples"] = int(record["samples"])
                values["Errors"] = int(record["errorsCount"])
                if not 0 <= values["Errors"] <= values["Samples"] or not values["Samples"]:
                    raise ValueError
                if label == "ALL":
                    for field in ("duration", "concurrency", "avgBytes"):
                        if field in record:
                            value = float(record[field])
                            if not math.isfinite(value) or value < 0:
                                raise ValueError
                            values[field] = value
                records[label] = values
        total = records.pop("ALL")
        if records.keys() != LABELS.keys() or any(
            sum(row[key] for row in records.values()) != total[key] for key in ("Samples", "Errors")
        ):
            raise ValueError
        rows: list[dict[str, Any]] = [
            {"Transaction": LABELS[label], **row,
             "ErrorPct": 100 * row["Errors"] / row["Samples"]}
            for label, row in records.items()
        ]
        return total, rows
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, csv.Error):
        raise ToolError("Saved aggregate unavailable or inconsistent.") from None
