"""Derive chart points from request starts in the single-engine saved run."""
import csv
from math import ceil
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastmcp.exceptions import ToolError

from .artifacts import LABELS, RUN


def clock(ms: int, fmt: str) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime(fmt)


def read_timeline(root: Path, total: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """Use full clock minutes for rates, including partial edge minutes."""
    try:
        base = root.resolve(strict=True)
        path = base / RUN / "blazemeter" / "test-results.csv"
        if path.resolve() != path:
            raise ValueError
        if not path.exists():
            return "", []
        if not path.is_file() or path.stat().st_size > 1_000_000:
            raise ValueError
        buckets: dict[int, Counter[str]] = {}
        latencies: dict[int, list[int]] = {}
        times: list[int] = []
        with path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            fields = reader.fieldnames or []
            if len(fields) != len(set(fields)):
                raise ValueError
            for row in reader:
                timestamp = int(row["timeStamp"])
                elapsed, users = int(row["elapsed"]), int(row["allThreads"])
                if min(timestamp, elapsed, users) < 0 or row["label"] not in LABELS:
                    raise ValueError
                if row["success"] not in ("true", "false"):
                    raise ValueError
                times.append(timestamp)
                minute = timestamp // 60000
                latencies.setdefault(minute, []).append(elapsed)
                bucket = buckets.setdefault(minute, Counter())
                bucket["count"] += 1
                bucket["errors"] += int(row["success"] == "false")
                bucket["elapsed"] += elapsed
                bucket["users"] = max(bucket["users"], users)
        if len(times) != total["Samples"] or sum(b["errors"] for b in buckets.values()) != total["Errors"]:
            raise ValueError
        if max(buckets) - min(buckets) + 1 != len(buckets):
            raise ValueError  # Do not interpolate through missing minutes.
        points = [
            dict(minute=clock(minute * 60000, "%H:%M"), users=b["users"],
                 hits=round(b["count"] / 60, 2), errors=b["errors"],
                 errorRate=round(b["errors"] / 60, 3),
                 p90=sorted(latencies[minute])[ceil(0.9 * b["count"]) - 1],
                 mean=round(b["elapsed"] / b["count"], 2), count=b["count"])
            for minute, b in sorted(buckets.items())
        ]
        window = clock(min(times), "%d %b %Y · %H:%M:%S") + "–" + clock(max(times), "%H:%M:%S UTC")
        return window, points
    except (OSError, OverflowError, RuntimeError, ValueError, KeyError, TypeError, csv.Error):
        raise ToolError("Saved timeline unavailable or inconsistent.") from None
