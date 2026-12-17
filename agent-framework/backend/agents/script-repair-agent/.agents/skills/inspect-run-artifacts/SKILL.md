---
name: inspect-run-artifacts
description: >-
  Load when repairing a JMeter script and you need to see or read its files:
  the .jmx you are fixing, a numbered backup under jmeter/backups/, a CSV data
  file, or the smoke log or JTL, to diagnose the failure. Read-only and scoped
  to this run's artifacts/<test_run_id>/ folder.
---

# Inspect this run's artifacts

Two read-only filesystem tools, scoped to the current run's artifact folder
(`artifacts/<test_run_id>/`). You can list and read files, but not write,
delete, or reach another run's folder.

- `find_files(pattern, path=".")`: list files matching a glob (for example
  `jmeter/*.jmx`, `jmeter/backups/*`, or `jmeter/testdata_csv/*.csv`). `path` is a
  subfolder relative to the run folder.
- `read_file(path, raw=false)`: read one file's text (set `raw=true` only for
  binary content, returned base64-encoded).

## Your focus

You repair an existing JMeter script that failed its smoke test, so everything
you need is under `jmeter/`: the `.jmx` you are fixing; the numbered backups
under `jmeter/backups/`; the CSV test-data files the script imports, typically
under `jmeter/testdata_csv/`; and the JMeter log (`jmeter.log`) and JTL results file
(`*.jtl`, itself a CSV) from the smoke. Use these to read the current script,
compare it against a backup, check a data file, or read the smoke log to
diagnose the failing sampler.

Read only what the repair needs, and only within `jmeter/`.

## Rules

- Paths are relative to this run's folder; a leading `/`, a `..`, or any path
  that escapes it is rejected — do not try it.
- Read-only. Edits to the script, smoke runs, and log analysis still go through
  your JMeter MCP tools, not these.
- These tools never create files. If `find_files` returns nothing or a path is
  missing, report the file as absent rather than inventing it.
- Prefer `find_files` first to confirm a file exists, then `read_file`.
