"""Read-only PerfViz reader tests. Writes are confined to pytest's temp directory."""

import hashlib
from pathlib import Path

import pytest

SUITE = Path(__file__).resolve().parents[2] / "mcp-perf-suite"
RUN = "84264638"
AGGREGATE = "aggregate_performance_report.csv"
SAMPLES = "test-results.csv"


@pytest.fixture
def reader(monkeypatch):
    monkeypatch.syspath_prepend(str(SUITE / "perfviz-mcp"))
    from adapters import blazemeter

    return blazemeter


@pytest.fixture
def export(tmp_path, reader):
    folder = tmp_path / RUN / "blazemeter"
    folder.mkdir(parents=True)
    labels = ["TC01_TS01_Login", "TC01_TS02_Homepage", "TC02_S01_Show Cart",
              "TC02_TS02_Add Product to Cart", "TC03_TS01_View Product", "TC03_TS02_View Product API"]
    (folder / AGGREGATE).write_text(
        "labelName,samples,errorsCount,avgThroughput,avgResponseTime,90line,95line,99line,extra\n"
        "ALL,6,1,1,42,60,70,80,private-marker\n"
        + "".join(f"{label},1,{int(i == 0)},1,40,50,60,70,private-marker\n"
                  for i, label in enumerate(labels)), encoding="utf-8-sig"
    )
    (folder / SAMPLES).write_text(
        "timeStamp,elapsed,allThreads,success,label,Hostname\n"
        + "".join(f"{i * 1000},{i + 1},3,{'false' if i == 0 else 'true'},{label},private-marker\n"
                  for i, label in enumerate(labels)), encoding="utf-8"
    )
    return folder


def test_published_values_and_raw_field_isolation(tmp_path, export, reader):
    result = reader.read_run(tmp_path, RUN)
    assert result.total["Mean"] == 42
    assert result.requests[0]["ErrorPct"] == 100
    assert "private-marker" not in repr(result)
    assert result.points == [dict(minute="00:00", users=3, hits=0.1, errors=1,
                                  errorRate=0.017, p90=5.5, mean=3.5, count=6)]


def test_missing_samples(tmp_path, export, reader):
    (export / SAMPLES).unlink()
    with pytest.raises(reader.ArtifactError, match="test-results.csv not found"):
        reader.read_run(tmp_path, RUN)


def test_reader_keeps_all_requests_even_for_ties(tmp_path, export, reader):
    labels = [f"TC{i:03}_S01_Custom" for i in reversed(range(200))]
    (export / SAMPLES).write_text(
        "timeStamp,elapsed,allThreads,success,label\n"
        + "".join(f"0,40,1,true,{name}\n" for name in labels), encoding="utf-8"
    )
    (export / AGGREGATE).write_text(
        "labelName,samples,errorsCount,avgThroughput,avgResponseTime,90line,95line,99line\n"
        "ALL,200,0,10,40,50,60,70\n"
        + "".join(f"{name},1,0,1,40,50,60,70\n" for name in labels),
        encoding="utf-8",
    )
    result = reader.read_run(tmp_path, RUN)
    assert [r["Transaction"] for r in result.requests] == sorted(labels)


@pytest.mark.parametrize("test_run_id", ["", "12.3", "１２", " 12", "../84264638", "/84264638", "84264638/blazemeter"])
def test_invalid_id_rejected(tmp_path, reader, test_run_id):
    with pytest.raises(reader.ArtifactError, match="numeric BlazeMeter"):
        reader.read_run(tmp_path, test_run_id)


@pytest.mark.parametrize("filename,old,new", [
    (AGGREGATE, "TC01_TS01_Login", "  "),
    (AGGREGATE, "ALL,6", "ALL,7"),
    (AGGREGATE, "ALL,6", "unknown,6"),
    (AGGREGATE, "ALL,6,1", "ALL,6,7"),
    (AGGREGATE, ",42,", ",NaN,"),
    (AGGREGATE, ",42,", ",-1,"),
    (AGGREGATE, "extra", "samples"),
    (AGGREGATE, "TC01_TS02_Homepage", "TC01_TS01_Login"),
    (SAMPLES, "true", "invalid"),
    (SAMPLES, "allThreads", "missing"),
    (SAMPLES, "5000,6,3,true", "5000,6,3,false"),
    (SAMPLES, "TC01_TS02_Homepage", "TC01_TS01_Login"),
    (SAMPLES, "5000,6", "5000,-1"),
    (SAMPLES, "Hostname", "success"),
])
def test_bad_export(tmp_path, export, reader, filename, old, new):
    path = export / filename
    data = path.read_text(encoding="utf-8")
    assert old in data
    path.write_text(data.replace(old, new), encoding="utf-8")
    with pytest.raises(reader.ArtifactError) as exc:
        reader.read_run(tmp_path, RUN)
    assert str(tmp_path) not in str(exc.value)
    assert "private-marker" not in str(exc.value)


@pytest.mark.parametrize("filename", [AGGREGATE, SAMPLES])
def test_invalid_export_bytes(tmp_path, export, reader, filename):
    path = export / filename
    for content in (b"", b"\\xff", b"x" * 1_000_001):
        path.write_bytes(content)
        with pytest.raises(reader.ArtifactError):
            reader.read_run(tmp_path, RUN)


@pytest.mark.parametrize("filename", [AGGREGATE, SAMPLES])
def test_redirected_file(tmp_path, export, reader, filename):
    path = export / filename
    target = path.rename(tmp_path / filename)
    try:
        path.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"Symlinks unavailable: {exc}")
    with pytest.raises(reader.ArtifactError):
        reader.read_run(tmp_path, RUN)


def test_missing_aggregate(tmp_path, export, reader):
    (export / AGGREGATE).unlink()
    with pytest.raises(reader.ArtifactError, match="aggregate"):
        reader.read_run(tmp_path, RUN)


def test_saved_reference_run(reader):
    root = SUITE / "artifacts"
    folder = root / RUN / "blazemeter"
    files = [folder / name for name in (AGGREGATE, SAMPLES)]
    if not all(path.is_file() and path.resolve() == path for path in files):
        pytest.skip("Reference CSVs unavailable")

    def hashes():
        return [hashlib.sha256(path.read_bytes()).digest() for path in files]

    before = hashes()
    result = reader.read_run(root, RUN)
    assert hashes() == before
    assert result.total["Samples"] == 600 and result.total["Errors"] == 0
    assert result.total["Mean"] == pytest.approx(61.46333333333333)
    assert [result.total[k] for k in ("P90", "P95", "P99")] == [89, 132, 514]
    assert [(p["count"], p["p90"]) for p in result.points] == [(2, 671.6), (470, 93), (128, 70.3)]
    assert len(result.requests) == 6
    for metric, name, value in (("P90", "TC01_TS01_Login", 169), ("P95", "TC02_TS02_Add Product to Cart", 404)):
        top = max(result.requests, key=lambda row: row[metric])
        assert (top["Transaction"], top[metric]) == (name, value)


@pytest.mark.parametrize("batch", [1, 3, 11])
def test_unordered_engine_peaks_and_percentile(tmp_path, export, reader, monkeypatch, batch):
    monkeypatch.setattr(reader, "CHUNK_ROWS", batch)
    path = export / SAMPLES
    header, *lines = path.read_text(encoding="utf-8").splitlines()
    samples = []
    for i, line in enumerate(lines):
        fields = line.split(",")
        fields[0] = str((i % 2) * 60_000 + i)
        fields[2] = str(i + 1)
        fields[-1] = "A" if i < 4 else "B"
        samples.append(",".join(fields))
    path.write_text("\n".join([header, *reversed(samples)]), encoding="utf-8-sig")
    result = reader.read_run(tmp_path, RUN)
    assert [p["users"] for p in result.points] == [8, 10]
    assert [p["errors"] for p in result.points] == [1, 0]
    assert [p["p90"] for p in result.points] == [4.6, 5.6]
    assert result.window == "01 Jan 1970 · 00:00:00–00:01:00 UTC"


def test_large_export_without_hostname(tmp_path, export, reader):
    import pandas as pd

    n = 50_013
    (export / AGGREGATE).write_text(
        "labelName,samples,errorsCount,avgThroughput,avgResponseTime,90line,95line,99line\n"
        + "".join(f"{name},{n},0,1,42,60,70,80\n" for name in ("ALL", "NA")), encoding="utf-8"
    )
    path = export / SAMPLES
    durations = [i % 101 for i in range(n)]
    with path.open("w", encoding="utf-8") as f:
        f.write("label,success,extra,elapsed,timeStamp,allThreads\n")
        for i, ms in enumerate(durations):
            f.write(f"NA,true,unused,{ms},{i},{i % 7}\n")
    assert path.stat().st_size > 1_000_000
    before = hashlib.sha256(path.read_bytes()).digest()
    result = reader.read_run(tmp_path, RUN)
    assert result.requests[0]["Transaction"] == "NA"
    assert result.total["P90"] == 60
    point, = result.points
    assert point["count"] == n and point["users"] == 6
    assert point["p90"] == pytest.approx(pd.Series(durations).quantile(0.9))
    assert hashlib.sha256(path.read_bytes()).digest() == before


def _cache_folder(export):
    return export.parent / "visualizations" / "performance"


def test_cache_reuse_and_same_size_replacement(tmp_path, export, reader, monkeypatch):
    import os

    raw = export / SAMPLES
    initial = raw.stat()
    before = {p: p.read_bytes() for p in export.iterdir()}
    expected = reader.read_run(tmp_path, RUN, cache=True)
    folder = _cache_folder(export)
    assert {p.name for p in folder.iterdir()} == {"timeline.csv", "metadata.json"}
    assert all(b"private-marker" not in p.read_bytes() for p in folder.iterdir())
    with monkeypatch.context() as patch:
        patch.setattr(reader, "_timeline", lambda *_: pytest.fail("unexpected rebuild"))
        assert reader.read_run(tmp_path, RUN, cache=True) == expected
    assert before == {p: p.read_bytes() for p in export.iterdir()}
    replacement = raw.with_suffix(".new")
    replacement.write_bytes(before[raw].replace(b"5000,6,", b"5000,8,"))
    replacement.replace(raw)
    os.utime(raw, ns=(initial.st_atime_ns, initial.st_mtime_ns))
    changed = reader.read_run(tmp_path, RUN, cache=True)
    assert changed.points[0]["p90"] == 6.5
    assert changed.total == expected.total


@pytest.mark.parametrize("name", [SAMPLES, AGGREGATE])
def test_cache_requires_both_inputs(tmp_path, export, reader, name):
    reader.read_run(tmp_path, RUN, cache=True)
    (export / name).unlink()
    with pytest.raises(reader.ArtifactError, match=name):
        reader.read_run(tmp_path, RUN, cache=True)


@pytest.mark.parametrize("name", ["metadata.json", "timeline.csv"])
def test_damaged_cache_rebuilt(tmp_path, export, reader, name):
    expected = reader.read_run(tmp_path, RUN, cache=True)
    file = _cache_folder(export) / name
    original = file.read_bytes()
    file.write_bytes(b"interrupted")
    assert reader.read_run(tmp_path, RUN, cache=True) == expected
    assert file.read_bytes() == original


def test_cache_write_failure(tmp_path, export, reader, monkeypatch):
    from processors import timeline_cache

    def denied(*args):
        raise PermissionError

    expected = reader.read_run(tmp_path, RUN)
    monkeypatch.setattr(timeline_cache.os, "replace", denied)
    assert reader.read_run(tmp_path, RUN, cache=True) == expected
    assert not list(_cache_folder(export).iterdir())


def test_redirected_output_not_written(tmp_path, export, reader):
    other = tmp_path / "234"
    other.mkdir()
    try:
        (export.parent / "visualizations").symlink_to(other, target_is_directory=True)
    except OSError as exc:
        pytest.skip(str(exc))
    assert reader.read_run(tmp_path, RUN, cache=True).points
    assert not list(other.iterdir())


def test_source_changes_during_build(tmp_path, export, reader, monkeypatch):
    original = reader._timeline

    def change(*args):
        result = original(*args)
        (export / AGGREGATE).write_bytes(b"changed")
        return result

    monkeypatch.setattr(reader, "_timeline", change)
    with pytest.raises(reader.ArtifactError):
        reader.read_run(tmp_path, RUN, cache=True)
    assert not _cache_folder(export).exists()


def test_concurrent_requests_are_run_scoped(tmp_path, export, reader, monkeypatch):
    import shutil
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    shutil.copytree(export.parent, tmp_path / "234")
    started, resume = Event(), Event()
    original = reader._timeline

    def pause(directory, records):
        if directory == export:
            started.set()
            assert resume.wait(10)
        return original(directory, records)

    monkeypatch.setattr(reader, "_timeline", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(reader.read_run, tmp_path, RUN, cache=True)
        try:
            assert started.wait(5)
            busy = reader.read_run(tmp_path, RUN, cache=True)
            assert busy.total["Samples"] == 6 and len(busy.requests) == 6
            assert busy.points == [] and busy.window == ""
            other = reader.read_run(tmp_path, "234", cache=True)
        finally:
            resume.set()
        assert pending.result() == other
    assert reader.read_run(tmp_path, RUN, cache=True) == other


def test_interrupted_publication_rejects_mixed_pair(tmp_path, export, reader, monkeypatch):
    from processors import timeline_cache

    first = reader.read_run(tmp_path, RUN, cache=True)
    raw = export / SAMPLES
    before = raw.read_bytes()
    initial = raw.stat()
    raw.write_bytes(before.replace(b"5000,6,", b"5000,8,"))
    import os
    os.utime(raw, ns=(initial.st_atime_ns, initial.st_mtime_ns + 2_000_000_000))
    replace = timeline_cache._replace

    def interrupt(path, data):
        if path.name == "metadata.json":
            raise OSError
        replace(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(timeline_cache, "_replace", interrupt)
        assert reader.read_run(tmp_path, RUN, cache=True) != first
    # Original metadata again matches both inputs, but the CSV belongs to the second run.
    raw.write_bytes(before)
    os.utime(raw, ns=(initial.st_atime_ns, initial.st_mtime_ns))
    assert reader.read_run(tmp_path, RUN, cache=True) == first


def test_cache_version_and_aggregate_invalidate(tmp_path, export, reader, monkeypatch):
    import json
    from processors import timeline_cache

    reader.read_run(tmp_path, RUN, cache=True)
    meta = _cache_folder(export) / "metadata.json"
    next_version = timeline_cache.VERSION + 1
    monkeypatch.setattr(timeline_cache, "VERSION", next_version)
    reader.read_run(tmp_path, RUN, cache=True)
    assert json.loads(meta.read_bytes())["identity"]["version"] == next_version
    aggregate = export / AGGREGATE
    aggregate.write_bytes(aggregate.read_bytes().replace(b"TC01_TS01_Login", b"TC01_TS01_Other"))
    with pytest.raises(reader.ArtifactError, match="timeline"):
        reader.read_run(tmp_path, RUN, cache=True)


def test_overlapping_hits_do_not_read_samples(tmp_path, export, reader, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from processors import timeline_cache

    expected = reader.read_run(tmp_path, RUN, cache=True)
    barrier = Barrier(2, timeout=5)
    load = timeline_cache._load
    original_open = Path.open

    def overlap(*args):
        barrier.wait()
        return load(*args)

    def guard(path, *args, **kwargs):
        if path == export / SAMPLES:
            pytest.fail("A cache hit opened the raw CSV")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guard)
    monkeypatch.setattr(timeline_cache, "_load", overlap)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(reader.read_run, tmp_path, RUN, cache=True) for _ in range(2)]
        assert [job.result() for job in results] == [expected, expected]


@pytest.mark.parametrize("stamp, label", [(120000, "00:01"), (300000, "00:01 (4 min)")])
def test_idle_intervals_round_trip(tmp_path, export, reader, stamp, label):
    raw = export / SAMPLES
    raw.write_bytes(raw.read_bytes().replace(b"5000,6,", f"{stamp},6,".encode()))
    result = reader.read_run(tmp_path, RUN, cache=True)
    assert [p["count"] for p in result.points] == [5, 0, 1]
    assert result.points[1] == dict(minute=label, users=None, hits=0, errors=0,
                                    errorRate=0, p90=None, mean=None, count=0)
    assert reader.read_run(tmp_path, RUN, cache=True) == result


def test_changed_timestamp_invalidates_same_size_input(tmp_path, export, reader):
    import os

    raw = export / SAMPLES
    original = raw.stat()
    reader.read_run(tmp_path, RUN, cache=True)
    raw.write_bytes(raw.read_bytes().replace(b"5000,6,", b"5000,8,"))
    os.utime(raw, ns=(original.st_atime_ns, original.st_mtime_ns + 2_000_000_000))
    assert reader.read_run(tmp_path, RUN, cache=True).points[0]["p90"] == 6.5


def test_windows_junction_output_is_ignored(tmp_path, export, reader):
    winapi = pytest.importorskip("_winapi")
    target = tmp_path / "unrelated"
    target.mkdir()
    junction = export.parent / "visualizations"
    try:
        winapi.CreateJunction(str(target), str(junction))
    except PermissionError:
        pytest.skip("Windows junction creation denied in this environment")
    assert reader.read_run(tmp_path, RUN, cache=True).points
    assert not list(target.iterdir())
