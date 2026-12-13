---
name: post-test-results
description: >-
  Load before collecting or reviewing a finished performance test run's
  results: before calling extract_test_run_artifacts, or when asked to pull,
  review, or summarize a run's results. This includes the end of a request
  that also started the test and waited for it to finish. Guides confirming
  the run ended, collecting results and artifacts, reviewing run validity,
  KPIs, and JMeter log findings, and returning one consolidated result to the
  orchestrator.
---

# Post-test results

A test run has finished. Collect its results, review them the way a
performance engineer would, and return one consolidated result to the
orchestrator.

The run id you receive is the `test_run_id`. Use it verbatim.

## 1. Confirm the run has finished

If `wait_for_completion` already returned `ENDED` for this run in this
request, the run is confirmed; go to step 2. Otherwise call
`blazemeter_check_test_status(run_id=<test_run_id>)`.

- `ENDED`: continue.
- Any other status: stop. Report the current status and that results cannot
  be collected until the run ends. Do not collect partial results.
- Tool error (for example, the run id does not exist): stop and report the
  error verbatim. Do not continue to collection.

## 2. Collect the results

Call `extract_test_run_artifacts(test_run_id=<test_run_id>)` once. It runs the
full collection (run results, load-generator artifacts, public report,
aggregate report, JMeter log analysis) and returns one result with `status`,
`kpis`, `steps`, `validation`, `sessions_id`, `start_time`, `end_time`,
`artifacts_path`, and `notes`.

- Do not call the individual `blazemeter_*` tools to repeat steps it already
  ran.
- If `status` is `partial` or `failed`, read `references/results-collection.md`
  for what each step means. You may re-run one failed BlazeMeter step once
  (for example `blazemeter_process_session_artifacts` with the `sessions_id`
  from the result). Never re-run `jmeter_analyze_jmeter_log`.

## 3. Review the results

Use only values that appear in tool results. Never estimate, round into a
different meaning, or invent a number. If a value is `null`, say it is not
available.

**Run validity**

- Duration (`kpis.duration_seconds`), max users (`kpis.max_virtual_users`),
  samples (`kpis.samples_total`).
- Zero or missing samples means the run produced no usable data.
- If the request states the planned duration or user count, compare against
  it and call out a shortfall.
- Load generators: the number of entries in `sessions_id`. A
  `steps.process_session_artifacts.status` of `partial` means some
  generators' data is missing.

**KPIs**

- Error rate (`kpis.error_rate`), pass and fail counts.
- Average, median, and P90 response time (`kpis.avg_response_time_ms`,
  `kpis.median_response_time_ms`, `kpis.p90_response_time_ms`).
- Throughput (`kpis.avg_throughput`).
- Call out any non-zero error rate with its value. Do not judge response
  times against SLAs; that is the analysis-agent's job.

**JMeter log findings**

- `steps.analyze_jmeter_log.log_analysis_status` (`OK`, `NO_LOGS`, `ERROR`) and
  `steps.analyze_jmeter_log.total_issues`.
- `NO_LOGS` or `ERROR` means there is no error attribution for this run.

**Collection gaps**

For each step whose status is `failed` or `skipped`, state it and what it
costs downstream:

- `get_public_report`: the report has no link to the BlazeMeter dashboard.
- `get_aggregate_report`: the analysis-agent's SLA check falls back to the raw
  results CSV.
- `analyze_jmeter_log`: no error attribution in analysis or the report.
- `get_run_results`, `get_artifacts_path`, `process_session_artifacts`: no
  usable result set; downstream analysis cannot run.

## 4. Return one consolidated result

Return only these six items, short, in this order:

1. **Verdict**, exactly one of:
   - `clean`: collection `success`, error rate 0, and no log issues.
   - `issues found`: results collected, but there are errors, log issues, or
     the collection was `partial`.
   - `no usable results`: collection `failed`, or zero samples.
2. **Key numbers**: test name, duration, max users, samples, error rate,
   average, median, and P90 response time, throughput.
3. **Log findings**: log analysis status and issue count.
4. **Collection gaps**: failed or skipped steps and their downstream impact.
   Write "none" when there are none.
5. **Links**: the public report URL (`steps.get_public_report.public_url`) and
   the artifacts path (`artifacts_path`). Write "not available" for a missing
   one.
6. **Next step**: hand off to the analysis-agent for SLA validation and
   bottleneck analysis, with the `test_run_id`, `start_time`, and `end_time`.
   When the verdict is `no usable results`, say analysis cannot run and why.

## Boundaries

- Do not call `start_performance_test` or `provision_performance_test`.
- Do not state SLA pass or fail, bottlenecks, or root causes beyond what the
  log analysis returned.
- You only see tool results. Do not claim to have opened or read files.
- If anything fails, report the tool's error. Never fill the gap with numbers
  or results.
