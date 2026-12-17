---
name: inspect-run-artifacts
description: >-
  Load when debugging a finished BlazeMeter run and you need to see which
  result files exist or read one: a results or aggregate CSV, the public
  report JSON, a JMeter log, or a session artifact under blazemeter/, or the
  BlazeMeter log analysis under analysis/. Read-only and scoped to this run's
  artifacts/<test_run_id>/ folder.
---

# Inspect this run's artifacts

Two read-only filesystem tools, scoped to the current run's artifact folder
(`artifacts/<test_run_id>/`). You can list and read files, but not write,
delete, or reach another run's folder.

- `find_files(pattern, path=".")`: list files matching a glob (for example
  `blazemeter/*.csv`, `blazemeter/**/*.log`, or `analysis/*.json`). `path` is a
  subfolder relative to the run folder.
- `read_file(path, raw=false)`: read one file's text (set `raw=true` only for
  binary content, returned base64-encoded).

## Your focus

You start tests and extract their artifacts, so the files relevant to you are
what a BlazeMeter run produced and what you wrote during extraction:

- `blazemeter/` — results such as `test-results.csv`,
  `aggregate_performance_report.csv`, `public_report.json`, the run logs
  (`jmeter.log`), and the per-generator session artifacts under
  `blazemeter/sessions/`.
- `analysis/` — the BlazeMeter log analysis you wrote
  (`blazemeter_log_analysis.csv` / `.json` / `.md`).

Use these to confirm an artifact was produced, or to read a value when helping
debug a run (for example a CSV's columns or a log line).

## Rules

- Paths are relative to this run's folder; a leading `/`, a `..`, or any path
  that escapes it is rejected — do not try it.
- Read-only. Starting, waiting, extracting, and log analysis still go through
  your BlazeMeter and JMeter MCP tools, not these.
- These tools never create files. If `find_files` returns nothing or a path is
  missing, report the file as absent rather than inventing it.
- Prefer `find_files` first to confirm a file exists, then `read_file`.
