---
name: inspect-run-artifacts
description: >-
  Load when you need to see which of this run's JMeter script files exist or
  read one: the generated .jmx, a capture or correlation file, a CSV data file,
  or a local smoke log or JTL under jmeter/. Read-only and scoped to this run's
  artifacts/<test_run_id>/ folder.
---

# Inspect this run's artifacts

Two read-only filesystem tools, scoped to the current run's artifact folder
(`artifacts/<test_run_id>/`). You can list and read files, but not write,
delete, or reach another run's folder.

- `find_files(pattern, path=".")`: list files matching a glob (for example
  `jmeter/*.jmx`, `jmeter/testdata_csv/*.csv`, or `jmeter/**/*.json`). `path` is a
  subfolder relative to the run folder.
- `read_file(path, raw=false)`: read one file's text (set `raw=true` only for
  binary content, returned base64-encoded).

## Your focus

You build JMeter scripts, so everything you need is under `jmeter/`: the
generated `.jmx`; capture and correlation files (for example a `*_capture.json`,
`correlation_spec.json`, or `correlation_naming.json`); CSV test-data files the
script imports, typically under `jmeter/testdata_csv/`; and, after a local smoke, the
JMeter log (`jmeter.log`) and the JTL results file (`*.jtl`, itself a CSV). Use
these to confirm a script or supporting file was written, or to read a
correlation spec, a data file, or a smoke log.

Read only what the task needs, and only within `jmeter/`.

## Rules

- Paths are relative to this run's folder; a leading `/`, a `..`, or any path
  that escapes it is rejected — do not try it.
- Read-only. Creating, editing, converting, and smoke-testing scripts still go
  through your JMeter MCP tools, not these.
- These tools never create files. If `find_files` returns nothing or a path is
  missing, report the file as absent rather than inventing it.
- Prefer `find_files` first to confirm a file exists, then `read_file`.
