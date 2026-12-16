---
name: generate-performance-report
description: >-
  Load before creating charts and a Markdown performance report for one
  finished test run. Use when asked to generate, draft, or build a report
  for a test_run_id. Does not revise an existing report and does not
  publish to Confluence.
---

# Generate a performance report

Analysis for this run should already exist. Build the charts and the
first Markdown report. Use `test_run_id` as `run_id`.

Inspect the registered `perfreport_*` catalog before each call. Do not
retry a PerfReport failure.

## 1. Charts

Call `perfreport_list_chart_types` once.

Create the charts the list marks for this kind of report by calling
`perfreport_create_chart(run_id, chart_id)`. Pass `env_name` when the
chart is an infrastructure chart and the request includes an environment.

If a chart fails because its source file is missing, record the gap and
continue with the others. Do not invent a chart.

## 2. Report

Call `perfreport_create_performance_test_report(run_id)`.

Leave `format` as `md` unless the user asked for pdf or docx. Pass
`template` only when the user named one. `perfreport_list_templates` is
how you discover names. Do not guess a template name.

## 3. Return one consolidated result

1. **Report path**: the path the create tool returned, or "not created"
   with the tool error.
2. **Charts**: each `chart_id` that was written and its path. List
   failures separately.
3. **Gaps**: missing analysis or metric files the tools reported. Call
   out missing performance analysis explicitly: the draft is still
   created with that gap documented in the report, so state whether the
   draft was produced and which inputs were absent rather than implying
   a complete report.
4. **Next step**: the draft is ready for review. Do not publish. Say the
   user can request revisions, and that publishing happens only after
   they approve.

## Boundaries

- Do not call Confluence tools from this skill.
- Do not call `revise_performance_test_report`. That is the
  `revise-performance-report` skill, after the user has reviewed a draft.
- Do not analyze the run or pull Datadog data yourself.
- Do not fabricate findings to fill a missing section. The report tool
  records the gap.
