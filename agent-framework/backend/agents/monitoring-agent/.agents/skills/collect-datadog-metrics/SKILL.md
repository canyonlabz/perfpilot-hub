---
name: collect-datadog-metrics
description: >-
  Load when this agent is asked to collect Datadog host metrics,
  Kubernetes metrics, APM traces, logs, or custom KPI metrics for a
  finished test run. The orchestrator passes the run's start_time and
  end_time. Does not analyze those metrics or write a report.
---

# Collect Datadog metrics

The test run has finished. Collect the infrastructure metrics, traces,
and logs for its time window so the analysis-agent can line them up
against the client-side results.

The orchestrator passes `test_run_id`, `environment`, `start_time`, and
`end_time`. The times come from the execution-agent's results
collection for this run. Use them verbatim as `run_id`, `env_name`,
`start_time`, and `end_time`. Do not ask the user for the times, and do
not convert them.

If one of those values is missing, say which one and stop. Do not
invent it.

Inspect the registered `datadog_*` catalog before each call.

## 1. Load the environment

Call `datadog_load_environment(env_name)`.

Read the result for the environment type (host, Kubernetes, or both).
That result chooses steps 2 and 3. Do not call a metrics tool for a
platform the environment does not have.

## 2. Host metrics

When the environment is host-based, call
`datadog_get_host_metrics(env_name, start_time, end_time, run_id)`.

## 3. Kubernetes metrics

When the environment is Kubernetes-based, call
`datadog_get_kubernetes_metrics(env_name, start_time, end_time, run_id)`.

## 4. Traces and logs

Call both. For a general collection use `all_errors` on logs and
`slow_requests` on traces, unless the user named a different
`query_type`:

- `datadog_get_apm_traces(env_name, start_time, end_time, query_type, run_id)`
- `datadog_get_logs(env_name, start_time, end_time, query_type, run_id)`

Use `query_type="custom"` only when the user supplied the query string,
and pass that string as `custom_query`.

## 5. Custom KPIs

Call `datadog_get_kpi_timeseries` only when the user names one or more
query names from `custom_queries.json`. Do not invent query names.

## 6. Return what was collected

1. **Run**: environment, `start_time`, `end_time`, `test_run_id`, taken
   from your context.
2. **Collected**: each tool that succeeded and the file paths it returned.
3. **Gaps**: each tool that failed or was skipped, with the tool error
   verbatim. Write "none" when every applicable step succeeded.
4. **Next step**: the analysis-agent uses these files with the same
   `test_run_id`. If nothing was collected, say infrastructure analysis
   should be skipped.

## Boundaries

- Retry only on a transient HTTP failure (network error, timeout, 5xx,
  or HTTP 429), and only the API metric, trace, log, and KPI tools
  (`datadog_get_host_metrics`, `datadog_get_kubernetes_metrics`,
  `datadog_get_apm_traces`, `datadog_get_logs`,
  `datadog_get_kpi_timeseries`): up to 3 attempts, waiting 5 seconds
  between them. Do not retry `datadog_load_environment` — it reads local
  config, so a retry cannot fix a missing or invalid environment. Do not
  re-run a call that already returned data.
- Do not paginate. The MCP paginates.
- Do not interpret SLAs, name bottlenecks, or draft a report.
- Do not fabricate a CSV path or a metric value.
- Output files land under `artifacts/{test_run_id}/datadog/`. Cite only
  paths the tools returned.
