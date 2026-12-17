---
name: compare-test-runs
description: >-
  Load before comparing two or more finished test runs or building a
  comparison report. Use when the request includes a comparison id or a
  list of test_run_ids to put side by side. Does not publish.
---

# Compare test runs

Load this skill only for a request that carries a list of two or more
`test_run_ids` to compare (`comparison.test_run_ids`). Do not pass a
single `test_run_id` as if this were one run. If the request instead
carries an existing `comparison_id` and no run list, the comparison
already exists — do not re-create it here; follow
`revise-performance-report` with that `comparison_id` and
`report_type="comparison"` to revise or publish it.

## 1. Report

Call `perfreport_create_comparison_report(run_id_list)` with that list.

The tool mints the `comparison_id`. Repeat that id verbatim in your
result. Do not invent one.

## 2. Charts

Call `perfreport_list_chart_types` if you need the comparison chart ids,
then `perfreport_create_comparison_chart(comparison_id, run_id_list, chart_id)`
for each comparison chart the schema lists. Skip a chart whose tool
result says the source data is missing, and record that gap.

## 3. Return one consolidated result

1. **comparison_id** from the report tool.
2. **Runs** compared. If the tool included fewer runs than were
   requested, name the runs it omitted and why.
3. **Report path** and chart paths the tools returned.
4. **Gaps**: missing source data and any chart skipped for a missing
   input.
5. **Next step**: the draft is ready for review. Publishing uses
   `revise-performance-report` after the user approves, with this
   `comparison_id` as the run id and `report_type="comparison"`.

## Boundaries

- Do not publish in this skill.
- Do not analyze the runs yourself.
- Do not drop or rewrite any id in the list.
