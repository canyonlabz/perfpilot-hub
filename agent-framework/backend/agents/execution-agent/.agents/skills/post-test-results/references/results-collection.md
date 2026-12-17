# Results collection

How `extract_test_run_artifacts` collects a finished run's results: the steps
it runs in order, what each one produces, and what a failure costs. Use this
reference to interpret a `partial` or `failed` result. The composite tool is
the implementation; do not re-run the steps by hand.

The `test_run_id` equals the BlazeMeter `run_id` minted by
`start_performance_test` (the values are 1:1).

## Steps

### Step 1: Get test run results (CRITICAL)

`blazemeter_get_run_results(run_id=test_run_id)`

Captures `start_time`, `end_time`, and `sessions_id`: the full list of
BlazeMeter session ids, one per load generator. Session ids are opaque
pass-through values; hand them to the MCP unchanged and never show them to
the user. If `start_time` or `end_time` cannot be parsed, that is recorded in
`notes` and the recipe continues.

### Step 2: Get the artifacts base path (CRITICAL)

`blazemeter_get_artifacts_path()`

Records the base directory as `mcp_artifacts_base_path` for diagnostics only.
It is a volume-mount endpoint managed by the BlazeMeter MCP; the agent never
reads or writes it. All downstream MCP tools take `test_run_id` and resolve
paths themselves.

### Step 3: Process load-generator artifacts (CRITICAL)

`blazemeter_process_session_artifacts(run_id=test_run_id, sessions_id=<from Step 1>)`

Downloads, extracts, and processes every load generator's artifacts in one
call:

- One load generator: `test-results.csv` and `jmeter.log`.
- Several load generators: a combined `test-results.csv` and `jmeter-1.log`
  through `jmeter-N.log`.
- Each generator's download is retried up to 3 times inside the MCP.
- Idempotent: on a `partial` or `error` response, the same call can be re-run;
  it skips completed generators and retries only failed ones.

If Step 3 fails, downstream analysis is impossible and the result is `failed`.

### Step 4: Get the public report URL (IMPORTANT)

`blazemeter_get_public_report(run_id=test_run_id)`

Captures `public_url` and `public_token`; the MCP writes
`public_report.json` itself. The reporting-agent uses the URL as the
dashboard link in the Confluence report. On failure the recipe records the
error and continues.

### Step 5: Get the aggregate performance report (IMPORTANT)

`blazemeter_get_aggregate_report(run_id=test_run_id)`

Writes `aggregate_performance_report.csv`. This is the direct input to the
analysis-agent's SLA check (per-transaction P90 against the configured
thresholds) and a primary table in the final report. Without it, analysis
falls back to the raw results CSV, which is slower and less reliable. On
failure the recipe records the error and continues.

### Step 6: Analyze the JMeter log (IMPORTANT)

`jmeter_analyze_jmeter_log(test_run_id=test_run_id, log_source="blazemeter")`

Analyzes every `.log` file for the run, groups errors by type, API, and root
cause, and writes `blazemeter_log_analysis.csv`, `.json`, and `.md` under the
run's `analysis/` folder. Captures `log_analysis_status` (`OK`, `NO_LOGS`,
`ERROR`) and `total_issues`. The analysis-agent uses this output for error
attribution, and the reporting-agent for the "Errors and Failures" section.

### Step 7: Validate

The `validation` block records which files the MCP tools **reported** as
written, derived from the tool responses only. The agent never inspects the
filesystem.

## Result status

| Status | Meaning |
| --- | --- |
| `success` | All six steps succeeded |
| `partial` | Steps 1–3 succeeded, but at least one of Steps 4–6 failed. The core artifact bundle exists; downstream work degrades but still runs |
| `failed` | Step 1, 2, or 3 failed. Later steps are marked `skipped`. The artifact bundle is incomplete and downstream analysis cannot run |

## Retry rules

- **BlazeMeter steps (API-based):** up to 3 retries on transient failures
  (network errors, timeouts, 5xx, HTTP 429), with 5–10 seconds between
  retries. After that, a CRITICAL step fails the recipe and an IMPORTANT step
  is recorded as failed while the recipe continues.
- **`jmeter_analyze_jmeter_log` (code-based):** never retried. A retry will not
  change the outcome. The error is recorded and the recipe continues.
- **`start_performance_test`:** not part of this recipe and never retried; a
  retry could start a duplicate run.
