# Analysis inputs

Use this when a step fails for a missing file. The tools read these
files. You do not.

## From the execution-agent

| File | Used by |
|---|---|
| `artifacts/{test_run_id}/blazemeter/aggregate_performance_report.csv` | Preferred performance input. Fallback is `test-results.csv` when the aggregate is missing. |
| `artifacts/{test_run_id}/blazemeter/test-results.csv` | Per-request detail |
| `artifacts/{test_run_id}/blazemeter/jmeter.log` or `jmeter-*.log` | Log grouping. One log per load generator. |

## From the monitoring-agent

| File | Used by |
|---|---|
| `datadog/host_metrics_*.csv` | Host CPU and memory |
| `datadog/k8s_metrics_*.csv` | Kubernetes pod or container CPU and memory |
| `datadog/apm_traces_*.csv` | Service latency |
| `datadog/logs_*.csv` | Error-pattern correlation |
| `datadog/kpi_metrics_*.csv` | Optional application KPI timeseries (garbage collection, heap, server latency, throughput, and other custom KPIs). Present only when those queries were collected. |

Host and Kubernetes CSVs are the infrastructure picture. `kpi_metrics_*.csv` is separate. A full root-cause analysis uses both.

`analyze_environment_metrics` reads the KPI files when they exist and adds per-entity KPI summaries to the infrastructure result. `identify_bottlenecks` uses the same files for its KPI phase: GC pressure, GC heap growth, server latency spikes, and throughput divergence against the client-side degradation. When the files are absent, those steps still run on host or Kubernetes data and skip the KPI phase. Say that the KPI phase did not run. Do not treat a host-only finding as a complete root-cause analysis when the user asked for one and the KPI files were not collected.

## What this agent writes

Under `artifacts/{test_run_id}/analysis/`:

- `performance_analysis.json`
- `infrastructure_analysis.json` (includes a KPI section when KPI files were present)
- `kpi_analysis.json` when KPI files were present
- `correlation_analysis.json`
- `bottleneck_analysis.json` (includes KPI-phase findings when KPI files were present)
- `log_analysis.json` and `log_analysis.csv`

Report a path only when a tool result includes it.

## SLA configuration

Thresholds are applied inside the PerfAnalysis tools from `slas.yaml`.
You do not choose or recompute them. The file has three layers:

1. File-level `default_sla` (global), used when no profile id is given.
2. A profile `default_sla` (application), selected by `sla_id`.
3. `api_overrides` (per API), matched against the JMeter label.

Quote the threshold and the layer source the tool returned. Do not
restate the YAML from memory.
