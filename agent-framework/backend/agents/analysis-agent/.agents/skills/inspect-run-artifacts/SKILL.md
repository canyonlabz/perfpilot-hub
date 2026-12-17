---
name: inspect-run-artifacts
description: >-
  Load when analyzing a run and you need to confirm an input exists or re-read
  one: a JMeter file under jmeter/, a BlazeMeter results CSV under blazemeter/,
  a Datadog metrics CSV under datadog/, or one of your analysis outputs under
  analysis/. Read-only and scoped to this run's artifacts/<test_run_id>/ folder.
---

# Inspect this run's artifacts

Two read-only filesystem tools, scoped to the current run's artifact folder
(`artifacts/<test_run_id>/`). You can list and read files, but not write,
delete, or reach another run's folder.

- `find_files(pattern, path=".")`: list files matching a glob (for example
  `blazemeter/*.csv`, `datadog/*.csv`, `analysis/*.json`, or `jmeter/*.jmx`).
  `path` is a subfolder relative to the run folder.
- `read_file(path, raw=false)`: read one file's text (set `raw=true` only for
  binary content, returned base64-encoded).

## Your focus

You analyze a finished run's results and infrastructure. The files relevant to
you are the upstream inputs and your own outputs — any of the upstream folders
may be needed to correlate a finding:

- `jmeter/` — the script and its data, when a correlation points back to the
  script.
- `blazemeter/` — results such as `aggregate_performance_report.csv`,
  `test-results.csv`, and the run logs.
- `datadog/` — host, Kubernetes, APM, and log CSVs.
- `analysis/` — the analysis JSON you write.

Use these to confirm an input is present or re-read a value to answer a question
about the run. Read only what the task needs.

## Rules

- Paths are relative to this run's folder; a leading `/`, a `..`, or any path
  that escapes it is rejected — do not try it.
- Read-only. The analysis itself runs through your PerfAnalysis MCP tools, not
  these; use these only to confirm or re-read a file.
- These tools never create files. If `find_files` returns nothing or a path is
  missing, report the file as absent rather than inventing it.
- Prefer `find_files` first to confirm a file exists, then `read_file`.
