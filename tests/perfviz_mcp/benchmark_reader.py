"""Opt-in PerfViz reader benchmark. Run directly with Python and psutil installed."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

RUN = "10001"
HEADER = b"timeStamp,elapsed,allThreads,success,label,Hostname,unused\n"
# Rows per minute, number of minutes, bytes per row, distinct elapsed values.
CASES = {
    "below": (4000, 1, 249, 1000),
    "above": (4000, 1, 251, 1000),
    "100MB": (40000, 10, 250, 1000),
    "1GB": (40000, 100, 250, 1000),
    "3GB": (40000, 300, 250, 1000),
    "dense100MB": (40000, 10, 250, 40000),
    "dense1GB": (40000, 100, 250, 40000),
}


def generate(folder, case):
    rows, minutes, width, distinct = CASES[case]
    total = rows * minutes
    if shutil.disk_usage(folder).free < total * width + 1_000_000_000:
        raise RuntimeError("Insufficient scratch space")
    aggregate = folder / "aggregate_performance_report.csv"
    aggregate.write_text(
        "labelName,samples,errorsCount,avgThroughput,avgResponseTime,90line,95line,99line\n"
        + "".join(f"{label},{total},{total // 100},{rows / 60},{(distinct + 1) / 2},"
                  f"{distinct * .9},{distinct * .95},{distinct * .99}\n"
                  for label in ("ALL", "TC01_S01_Login")), encoding="utf-8"
    )
    # Reuse a single minute of fixed-width synthetic records across the run.
    block = bytearray()
    for i in range(rows):
        success = "false" if i % 100 == 0 else "true"
        line = (f"0000000000000,{1 + i % distinct},{1 + i % 4},{success},"
                f"TC01_S01_Login,engine{i % 4},").encode()
        block.extend(line.ljust(width - 1, b"x") + b"\n")
    with (folder / "test-results.csv").open("wb") as output:
        output.write(HEADER)
        for minute in reversed(range(minutes)):
            stamp = 1_800_000_000_000 + minute * 60000
            for i in range(rows):
                block[i * width:i * width + 13] = str(stamp + i).encode()
            output.write(block)


def snapshot(folder):
    result = {}
    for path in folder.iterdir():
        with path.open("rb") as source:
            result[path.name] = hashlib.file_digest(source, "sha256").hexdigest()
    return result


def peak_rss_mib(platform, peak):
    """Windows peak_wset and Darwin ru_maxrss use bytes. Linux uses KiB."""
    return peak / (2**20 if platform in ("win32", "darwin") else 1024)


def measure(root, case, workers, repeat):
    import psutil
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mcp-perf-suite/perfviz-mcp"))
    from adapters.blazemeter import read_run

    rows, minutes, _, distinct = CASES[case]
    process = psutil.Process()
    baseline = process.memory_info().rss
    timings = []

    def read(_):
        start = time.perf_counter()
        run = read_run(root, RUN)
        elapsed = time.perf_counter() - start
        if len(run.points) != minutes or run.total["Samples"] != rows * minutes:
            raise AssertionError("Incorrect bucket or sample count")
        for p in run.points:
            if not (p["count"] == rows and p["users"] == 10 and p["errors"] == rows // 100
                    and p["mean"] == (distinct + 1) / 2 and p["hits"] == round(rows / 60, 2)
                    and p["errorRate"] == round(rows / 100 / 60, 3)
                    and math.isclose(p["p90"], distinct * .9 + .1)):
                raise AssertionError(p)
        return round(elapsed, 3)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for _ in range(repeat):
            timings.append(list(pool.map(read, range(workers))))
    if sys.platform == "win32":
        peak = process.memory_info().peak_wset
    else:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(json.dumps(dict(case=case, workers=workers, seconds=timings,
                          baseline_MiB=round(baseline / 2**20, 1), peak_MiB=round(peak_rss_mib(sys.platform, peak), 1))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES)
    parser.add_argument("--workers", type=int, choices=[1, 2], default=1)
    parser.add_argument("--repeat", type=int, choices=[1, 2], default=2)
    parser.add_argument("--root", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.root:
        measure(args.root, args.case, args.workers, args.repeat)
        return
    with tempfile.TemporaryDirectory(prefix="perfviz-benchmark-") as directory:
        folder = Path(directory) / RUN / "blazemeter"
        folder.mkdir(parents=True)
        generate(folder, args.case)
        original = snapshot(folder)
        subprocess.run([sys.executable, "-B", __file__, *sys.argv[1:], "--root", directory], check=True)
        if snapshot(folder) != original:
            raise AssertionError("Source artifacts changed")


if __name__ == "__main__":
    main()
