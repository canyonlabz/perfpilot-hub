"""Benchmark reporting uses the host operating system's memory units."""

from pathlib import Path

import pytest


@pytest.mark.parametrize("platform,peak", [
    ("darwin", 128 * 1024 * 1024),
    ("win32", 128 * 1024 * 1024),
    ("linux", 128 * 1024),
])
def test_peak_rss_units(monkeypatch, platform, peak):
    monkeypatch.syspath_prepend(str(Path(__file__).parent))
    from benchmark_reader import peak_rss_mib

    assert peak_rss_mib(platform, peak) == 128
