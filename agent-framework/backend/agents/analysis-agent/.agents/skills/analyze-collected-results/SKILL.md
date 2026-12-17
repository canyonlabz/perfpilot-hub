---
name: analyze-collected-results
description: >-
  Load when this agent is asked to analyze a finished test run whose
  results have been collected. Datadog data is present only when
  monitoring ran for that run. Present the findings the PerfAnalysis
  tools return. Do not reduce SLA results to one pass/fail for the run.
---

# Analyze collected results

The run has finished and the execution-agent has collected its results.
Datadog data is present when the monitoring-agent ran for this run. Your
job is to turn those artifacts into findings a performance engineer can
act on, using only what the PerfAnalysis tools return.

Use `test_run_id` from your context verbatim.

Inspect the registered `perfanalysis_*` catalog before each call. Do not
guess parameter names.

## 1. Performance findings

Call `perfanalysis_analyze_test_results(test_run_id)`.

Pass `sla_id` only when the request names a profile id. When it is
omitted, the tool applies the file-level default in `slas.yaml`.

The tool compares each API using the configured layers. Those layers
are code, not something you calculate:

1. File-level default (global).
2. Profile default (application), when an `sla_id` is in effect.
3. Per-API pattern override, when a label matches.

Report what the tool returned for each API: the metric, the threshold
it applied, the actual value, and any compliance flag it set. Do not
collapse that list into a single pass/fail for the run. Do not invent
a threshold the tool did not return.

If the results file is missing, say performance analysis did not run
and quote the tool error.

## 2. Infrastructure

Call `perfanalysis_analyze_environment_metrics(test_run_id, environment)`
when `environment` is in your context.

If monitoring was skipped or the tool reports missing Datadog files,
say infrastructure analysis was not run and why. Continue.

When the result includes KPI findings, report them with the
infrastructure findings. KPI files are optional. Read
`references/analysis-inputs.md` for which file that is and what a full
root-cause analysis uses them for. If the user asked for root cause and
the tool result has no KPI section, say the KPI inputs were not part of
this analysis.

## 3. Correlation, logs, bottlenecks

Call these in order, each only when its inputs exist:

1. `perfanalysis_correlate_test_results(test_run_id)` when both
   performance and infrastructure results exist.
2. `perfanalysis_analyze_logs(test_run_id)`.
3. `perfanalysis_identify_bottlenecks(test_run_id)`.

Pass `sla_id` through to correlation and bottlenecks when the request
named one. Pass `baseline_run_id` only when the request names a baseline.

PerfAnalysis is code-based. Do not retry a failed call.

## 4. Return the findings

Use only values the tools returned. If a value is missing, say it is
not available.

1. **Performance**: the per-API findings from step 1. Do not add an
   overall pass/fail.
2. **Infrastructure**: what step 2 returned, or "not run" and why.
3. **Correlation**: what the correlation tool returned, or "not run".
4. **Logs**: the root-cause buckets and counts, or "not run".
5. **Bottlenecks**: the attribution and evidence the tool stated,
   including any KPI-phase findings, or "not run". If KPI inputs were
   absent, say the KPI phase of root-cause analysis did not run.
6. **Gaps**: missing files and which steps they blocked.
7. **Artifacts**: paths the tools reported under
   `artifacts/{test_run_id}/analysis/`.
8. **Next step**: the reporting-agent can draft from these findings.
   Say a report should wait when performance analysis did not run.

## Boundaries

- Do not call BlazeMeter, Datadog, JMeter, or Confluence tools.
- Do not start a test or generate a report.
- Do not open files yourself. The MCP tools read the artifacts.
- Do not invent findings, thresholds, or a run-level pass/fail.

File roles are in `references/analysis-inputs.md`. Read that reference
when a step fails because a file is missing.
