"""Read saved BlazeMeter exports without vendor calls."""

import csv
import io
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from processors.time_series import build_timeline
from processors.timeline_cache import cached_timeline, source_state

CHUNK_ROWS = 50_000
METRICS = {"Mean": "avgResponseTime", "P90": "90line", "P95": "95line", "P99": "99line"}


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
        if not label or not label.strip() or not label.isprintable() or label in records:
            raise ValueError
        records[label] = _metrics(row)
    total = records.pop("ALL")
    if not records or any(
        sum(row[key] for row in records.values()) != total[key] for key in ("Samples", "Errors")
    ):
        raise ValueError
    return total, records


def _timeline(directory: Path, records: dict) -> tuple[str, list[dict[str, Any]]]:
    path = directory / "test-results.csv"
    if path.is_symlink() or path.resolve() != path:
        raise ValueError
    before = path.stat()
    if not path.is_file():
        raise ValueError

    required = {"timeStamp", "elapsed", "allThreads", "success", "label"}
    with path.open(encoding="utf-8-sig", newline="") as source:
        # Check the original header before Pandas renames duplicate columns.
        fields = next(csv.reader(source, strict=True), [])
        if len(fields) != len(set(fields)) or not required.issubset(fields):
            raise ValueError
        source.seek(0)
        selected = required | ({"Hostname"} & set(fields))
        # Preserve literal labels such as NA, leading zeros and strict success flags.
        # A callable keeps the same column filter; pandas 2.3.3 stubs reject list[str] usecols.
        with pd.read_csv(source, usecols=lambda column: column in selected, dtype=str, na_filter=False,
                         chunksize=CHUNK_ROWS) as chunks:
            result = build_timeline(chunks, records)
    after = path.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (
        after.st_ino, after.st_size, after.st_mtime_ns
    ):
        raise ValueError
    return result


def read_run(root: Path, test_run_id: str, *, cache: bool = False) -> SavedRun:
    """Use reported aggregates for cards and requests, raw samples only for charts."""
    if not isinstance(test_run_id, str) or not test_run_id.isascii() or not test_run_id.isdecimal():
        raise ArtifactError("Expected a numeric BlazeMeter test_run_id.")
    section = "artifact root"
    try:
        directory = root.resolve(strict=True) / test_run_id / "blazemeter"
        section = "BlazeMeter folder"
        if directory.resolve() != directory:
            raise ValueError
        directory.stat()
        if not directory.is_dir():
            raise ValueError
        section = "aggregate"
        if cache:
            aggregate_state = source_state(directory / "aggregate_performance_report.csv")
        total, records = _aggregate(directory)
        section = "timeline"
        if cache:
            timeline = cached_timeline(
                directory, total, aggregate_state, lambda: _timeline(directory, records)
            )
        else:
            timeline = _timeline(directory, records)
        window, points = timeline if timeline is not None else ("", [])
        requests = [
            dict(row, Transaction=label, ErrorPct=100 * row["Errors"] / row["Samples"])
            for label, row in sorted(records.items())
        ]
        return SavedRun(total, requests, window, points)
    except FileNotFoundError:
        if section == "BlazeMeter folder":
            raise ArtifactError(
                f"No BlazeMeter results folder found for run {test_run_id}. "
                "Pull the BlazeMeter results for this run or start a new test."
            ) from None
        if section == "artifact root":
            raise ArtifactError("Artifact storage not found. Check the PerfViz configuration.") from None
        filename = "aggregate_performance_report.csv" if section == "aggregate" else "test-results.csv"
        raise ArtifactError(f"{filename} not found for run {test_run_id}. Check the BlazeMeter export.") from None
    except (OSError, OverflowError, RuntimeError, ValueError, TypeError, KeyError, csv.Error):
        raise ArtifactError(f"Saved {section} unavailable or inconsistent.") from None
