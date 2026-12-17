---
name: inspect-run-artifacts
description: >-
  Load when generating or revising a report and you need to read the draft
  under reports/, the analysis findings under analysis/, the aggregate results
  table, or a chart. Read-only and scoped to this run's
  artifacts/<test_run_id>/ folder. Not for JMeter scripts or raw logs.
---

# Inspect this run's artifacts

Two read-only filesystem tools, scoped to the current run's artifact folder
(`artifacts/<test_run_id>/`). You can list and read files, but not write,
delete, or reach another run's folder.

- `find_files(pattern, path=".")`: list files matching a glob (for example
  `reports/*.md`, `analysis/*.json`, or `charts/*.png`). `path` is a subfolder
  relative to the run folder.
- `read_file(path, raw=false)`: read one file's text (set `raw=true` only for
  binary content, returned base64-encoded).

## Your focus

You present results handed off from the analysis-agent, so the files relevant
to you are the analysis findings under `analysis/` (the JSON you render), the
BlazeMeter aggregate table and dashboard link
(`blazemeter/aggregate_performance_report.csv`, `blazemeter/public_report.json`),
the charts under `charts/`, and the report drafts under `reports/`. Use these to
read a draft you are revising, or the findings and tables behind it, so a
revision reflects real content.

Stay in your lane: you do not inspect JMeter scripts (`jmeter/`) or raw logs —
you report on the analysis results, not the raw inputs behind them.

## Rules

- Paths are relative to this run's folder; a leading `/`, a `..`, or any path
  that escapes it is rejected — do not try it.
- Read-only. Report assembly, chart generation, revision, and publishing still
  go through your PerfReport and Confluence MCP tools, not these.
- These tools never create files. If `find_files` returns nothing or a path is
  missing, report the file as absent rather than inventing it.
- Prefer `find_files` first to confirm a file exists, then `read_file`. Read
  only what the report needs.
