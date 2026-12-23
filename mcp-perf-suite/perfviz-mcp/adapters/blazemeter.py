"""Read the approved BlazeMeter export without vendor calls or generated files."""

import csv
import io
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Limit access to the reviewed run and display labels until run selection is authorized.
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


class ArtifactError(ValueError):
    """Public error without filesystem paths or raw CSV content."""


@dataclass
class SavedRun:
    total: dict[str, Any]
    requests: list[dict[str, Any]]
    window: str
    points: list[dict[str, Any]]


def _rows(directory: Path, filename: str, limit: int) -> csv.DictReader:
    path = directory / filename
    if path.is_symlink() or path.resolve() != path:
        raise ValueError
    size = path.stat().st_size
    if not path.is_file() or size > limit:
        raise ValueError
    with path.open("rb") as source:
        data = source.read(limit + 1)
    if len(data) != size:
        raise ValueError
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    fields = reader.fieldnames
    if not fields or len(fields) != len(set(fields)):
        raise ValueError
    return reader


def _metrics(row: dict[str, str]) -> dict[str, Any]:
    values: dict[str, Any] = {name: float(row[field]) for name, field in METRICS.items()}
    values["Throughput"] = float(row["avgThroughput"])
    for name, field in (("Min", "minResponseTime"), ("Max", "maxResponseTime")):
        if field in row:
            values[name] = float(row[field])
    if row["labelName"] == "ALL":
        for field in ("duration", "concurrency"):
            if field in row:
                values[field] = float(row[field])
    if any(not math.isfinite(v) or v < 0 for v in values.values()):
        raise ValueError
    samples, errors = int(row["samples"]), int(row["errorsCount"])
    if samples <= 0 or not 0 <= errors <= samples:
        raise ValueError
    return dict(values, Samples=samples, Errors=errors)


def _aggregate(directory: Path):
    records = {}
    for row in _rows(directory, "aggregate_performance_report.csv", 65_536):
        label = row["labelName"]
        if label in records or (label != "ALL" and label not in LABELS):
            raise ValueError
        records[label] = _metrics(row)
    total = records.pop("ALL")
    if records.keys() != LABELS.keys() or any(
        sum(row[key] for row in records.values()) != total[key] for key in ("Samples", "Errors")
    ):
        raise ValueError
    return total, records


def _clock(ms: int, fmt: str) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime(fmt)


def _timeline(directory: Path, records: dict) -> tuple[str, list[dict[str, Any]]]:
    try:
        rows = _rows(directory, "test-results.csv", 1_000_000)
    except FileNotFoundError:
        return "", []

    counts: Counter[str] = Counter()
    failures: Counter[str] = Counter()
    elapsed: dict[int, list[int]] = defaultdict(list)
    errors: Counter[int] = Counter()
    users: Counter[int] = Counter()
    timestamps = []
    for row in rows:
        stamp, duration, threads = (int(row[k]) for k in ("timeStamp", "elapsed", "allThreads"))
        label = row["label"]
        if min(stamp, duration, threads) < 0 or label not in records:
            raise ValueError
        if row["success"] not in ("true", "false"):
            raise ValueError
        failed = int(row["success"] == "false")
        counts[label] += 1
        failures[label] += failed
        timestamps.append(stamp)
        minute = stamp // 60_000
        elapsed[minute].append(duration)
        errors[minute] += failed
        users[minute] = max(users[minute], threads)

    for label, record in records.items():
        if (counts[label], failures[label]) != (record["Samples"], record["Errors"]):
            raise ValueError
    if max(elapsed) - min(elapsed) + 1 != len(elapsed):
        raise ValueError  # Never draw a continuous line across a missing minute.

    points = []
    for minute, times in sorted(elapsed.items()):
        count = len(times)
        # Match the original full-minute rates, including partial edge buckets.
        points.append(dict(
            minute=_clock(minute * 60_000, "%H:%M"), users=users[minute],
            hits=round(count / 60, 2), errors=errors[minute],
            errorRate=round(errors[minute] / 60, 3),
            p90=sorted(times)[math.ceil(0.9 * count) - 1],
            mean=round(sum(times) / count, 2), count=count,
        ))
    window = _clock(min(timestamps), "%d %b %Y · %H:%M:%S") + "–" + _clock(max(timestamps), "%H:%M:%S UTC")
    return window, points


def read_run(root: Path, run_id: str) -> SavedRun:
    """Use reported aggregates for cards and requests, raw samples only for charts."""
    if run_id != RUN:
        raise ArtifactError("Unsupported saved run.")
    section = "aggregate"
    try:
        directory = root.resolve(strict=True) / RUN / "blazemeter"
        total, records = _aggregate(directory)
        section = "timeline"
        window, points = _timeline(directory, records)
        requests = [
            dict(row, Transaction=LABELS[label], ErrorPct=100 * row["Errors"] / row["Samples"])
            for label, row in records.items()
        ]
        return SavedRun(total, requests, window, points)
    except (OSError, OverflowError, RuntimeError, ValueError, TypeError, KeyError, csv.Error):
        raise ArtifactError(f"Saved {section} unavailable or inconsistent.") from None
