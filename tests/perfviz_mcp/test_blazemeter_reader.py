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
    (SAMPLES, "5000,6", "120000,6"),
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
