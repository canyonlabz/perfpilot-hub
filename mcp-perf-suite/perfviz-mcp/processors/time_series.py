"""Minute metrics following PerfAnalysis bottleneck_analyzer before filtering."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

import pandas as pd


def _clock(ms: int, fmt: str) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime(fmt)


def _linear_p90(freq: Counter[int], count: int) -> float:
    """Pandas linear quantile at (count - 1) * .9 across all chunks."""
    rank, fraction = divmod((count - 1) * 9, 10)
    lower = None
    seen = 0
    for duration, occurrences in sorted(freq.items()):
        seen += occurrences
        if seen <= rank:
            continue
        if lower is None:
            lower = duration
        if not fraction or seen > rank + 1:
            return (lower * (10 - fraction) + duration * fraction) / 10
    raise ValueError("Incomplete duration histogram")


@dataclass
class _Minute:
    durations: Counter[int] = field(default_factory=Counter)
    peaks: Counter[str] = field(default_factory=Counter)
    errors: int = 0

    def point(self, minute: int) -> dict[str, Any]:
        count = self.durations.total()
        elapsed = sum(ms * n for ms, n in self.durations.items())
        return dict(
            minute=_clock(minute * 60_000, "%H:%M"), users=self.peaks.total(),
            hits=round(count / 60, 2), errors=self.errors,
            errorRate=round(self.errors / 60, 3),
            p90=_linear_p90(self.durations, count),
            mean=round(elapsed / count, 2), count=count,
        )


def build_timeline(chunks: Iterable[pd.DataFrame], records: dict) -> tuple[str, list[dict[str, Any]]]:
    """Merge unordered samples without keeping each timestamp or elapsed value."""
    counts: Counter[str] = Counter()
    failures: Counter[str] = Counter()
    minutes: dict[int, _Minute] = defaultdict(_Minute)
    first = None
    last = 0
    for chunk in chunks:
        if "Hostname" not in chunk:
            chunk["Hostname"] = ""
        columns = ["timeStamp", "elapsed", "allThreads", "success", "label", "Hostname"]
        for ts, ms, vu, success, label, host in chunk[columns].itertuples(index=False, name=None):
            stamp, duration, threads = int(ts), int(ms), int(vu)
            if min(stamp, duration, threads) < 0 or label not in records:
                raise ValueError
            if success not in ("true", "false"):
                raise ValueError
            failed = int(success == "false")
            counts[label] += 1
            failures[label] += failed
            first = stamp if first is None else min(first, stamp)
            last = max(last, stamp)
            bucket = minutes[stamp // 60_000]
            bucket.durations[duration] += 1
            bucket.errors += failed
            bucket.peaks[host] = max(bucket.peaks[host], threads)

    for label, record in records.items():
        if (counts[label], failures[label]) != (record["Samples"], record["Errors"]):
            raise ValueError
    if first is None:
        raise ValueError

    window = _clock(first, "%d %b %Y · %H:%M:%S") + "–" + _clock(last, "%H:%M:%S UTC")
    points = []
    previous = first // 60_000 - 1
    for minute, bucket in sorted(minutes.items()):
        gap = minute - previous - 1
        if gap:
            # One break per idle interval keeps sparse timelines proportional to samples.
            label = _clock((previous + 1) * 60_000, "%H:%M")
            if gap > 1:
                label += f" ({gap} min)"
            points.append(dict(minute=label, users=None, hits=0, errors=0,
                               errorRate=0, p90=None, mean=None, count=0))
        points.append(bucket.point(minute))
        previous = minute
    return window, points
