"""Local, disposable performance timelines for completed BlazeMeter exports."""

import csv
import hashlib
import io
import json
import logging
import math
import os
from pathlib import Path
import tempfile
from threading import Lock

VERSION = 2
FIELDS = ("minute", "users", "hits", "errors", "errorRate", "p90", "mean", "count")
_guard = Lock()
_active: set[Path] = set()


def source_state(path: Path):
    if path.is_symlink() or path.resolve() != path:
        raise ValueError
    info = path.stat()
    if not path.is_file():
        raise ValueError
    return dict(device=info.st_dev, inode=info.st_ino, size=info.st_size,
                mtime_ns=info.st_mtime_ns, ctime_ns=info.st_ctime_ns)


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _location(run: Path, *, create: bool) -> Path:
    folder = run
    for name in ("visualizations", "performance"):
        folder = folder / name
        if folder.is_symlink() or folder.resolve() != folder:
            raise ValueError
        if create:
            folder.mkdir(exist_ok=True)
    for name in ("timeline.csv", "metadata.json"):
        path = folder / name
        if path.is_symlink() or path.resolve() != path or (path.exists() and not path.is_file()):
            raise ValueError
    return folder


def _load(run, identity, total):
    folder = _location(run, create=False)
    meta_path = folder / "metadata.json"
    if meta_path.stat().st_size > 4096:
        return None
    meta = json.loads(meta_path.read_bytes())
    if not isinstance(meta, dict) or meta.get("identity") != identity:
        return None
    if not isinstance(meta.get("window"), str) or not meta["window"]:
        return None
    path = folder / "timeline.csv"
    # A chart row is short even for long runs. Bound reads of unrelated or damaged files.
    if path.stat().st_size > min(256 * (total["Samples"] + 1), 16 * 1024 * 1024):
        return None
    data = path.read_bytes()
    if _checksum(identity, meta["window"], data) != meta["checksum"]:
        return None
    reader = csv.DictReader(io.StringIO(data.decode("utf-8")), strict=True)
    if reader.fieldnames != list(FIELDS):
        return None
    points = []
    for row in reader:
        point = {"minute": row["minute"]}
        for key in FIELDS[1:]:
            if row["count"] == "0" and key in ("users", "p90", "mean") and row[key] == "":
                point[key] = None
                continue
            value = int(row[key]) if key in ("users", "errors", "count") else float(row[key])
            if value < 0 or not math.isfinite(value):
                return None
            point[key] = value
        points.append(point)
    if any(sum(p[k] for p in points) != total[t] for k, t in (("count", "Samples"), ("errors", "Errors"))):
        return None
    return meta["window"], points


def _checksum(identity, window, data):
    header = json.dumps([identity, window], sort_keys=True).encode("utf-8")
    return hashlib.sha256(header + data).hexdigest()


def _replace(path, data):
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    scratch = Path(temp.name)
    try:
        with temp:
            temp.write(data)
        os.replace(scratch, path)
    finally:
        scratch.unlink(missing_ok=True)


def _save(run, identity, window, points):
    folder = _location(run, create=True)
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(points)
    data = output.getvalue().encode("utf-8")
    meta = dict(identity=identity, window=window, checksum=_checksum(identity, window, data))
    # Commit metadata last. A torn pair is a cache miss on the next read.
    _replace(folder / "timeline.csv", data)
    _replace(folder / "metadata.json", json.dumps(meta, indent=2).encode("utf-8"))


def cached_timeline(directory, total, aggregate_state, build):
    """Return the validated timeline, or None while another worker builds this run."""
    run = directory.parent
    aggregate = directory / "aggregate_performance_report.csv"
    raw = directory / "test-results.csv"
    initial = source_state(raw)
    identity = dict(version=VERSION, test_run_id=run.name, bucket_seconds=60,
                    aggregate_sha256=_digest(aggregate), samples_stat=initial)

    def check_sources():
        if aggregate_state != source_state(aggregate) or initial != source_state(raw):
            raise ValueError

    def lookup():
        try:
            return _load(run, identity, total)
        except (OSError, ValueError, TypeError, KeyError, csv.Error, OverflowError, RuntimeError):
            return None

    # Validated hits can overlap. Only the builder owns the per-run reservation.
    result = lookup()
    check_sources()
    if result is not None:
        return result
    with _guard:
        if run in _active:
            return None
        _active.add(run)
    try:
        # Another builder may have published between lookup and reservation.
        result = lookup()
        if result is not None:
            check_sources()
            return result
        result = build()
        check_sources()
        try:
            _save(run, identity, *result)
        except (OSError, ValueError, RuntimeError):
            logging.getLogger(__name__).warning("Timeline cache unavailable. Serving computed results.")
        return result
    finally:
        with _guard:
            _active.remove(run)
