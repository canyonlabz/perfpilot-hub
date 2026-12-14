---
name: compare-test-runs
description: >-
  Load before comparing two or more finished test runs or building a
  comparison report. Use when the request includes a comparison id or a
  list of test_run_ids to put side by side. Does not publish.
---

# Compare test runs

You receive `comparison.test_run_ids` with at least two ids. Do not pass
a single `test_run_id` as if this were one run.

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
2. **Runs** compared.
3. **Report path** and chart paths the tools returned.
4. **Gaps**.
5. **Next step**: the draft is ready for review. Publishing uses
   `revise-performance-report` after the user approves, with this
   `comparison_id` as the run id and `report_type="comparison"`.

## Boundaries

- Do not publish in this skill.
- Do not analyze the runs yourself.
- Do not drop or rewrite any id in the list.
