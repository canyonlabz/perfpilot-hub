---
name: publish-and-smoke
description: >-
  Load after a JMX file exists and the request includes publishing it
  to Git or running a local JMeter smoke test. Use when SCM metadata is
  present, or when the user asks to push or smoke-test a script. Does
  not create the JMX and does not provision BlazeMeter.
---

# Publish and smoke-test a JMX

A JMX already exists from capture or conversion. A smoke test proves the
script runs end to end at minimal load before anyone spends a load test
on it. Use `test_run_id` verbatim.

## 1. Data files

When the delegation lists `dataFiles`, the script expects them under
`artifacts/{test_run_id}/jmeter/data/`. You have no tool that copies
files there. If the smoke fails because a data file is missing, report
that as the cause so the requester can stage the file.

## 2. Git

Skip this step when `scm.url` is absent. Say the script is local only
and there will be no GitHub link.

When `scm.url` is present, call `github_push_jmx` with:

- `local_path`: the JMX path
- `repo_url`: `scm.url`
- `branch` and `path` when the delegation includes them
- `token` only when the delegation includes one

Do not invent a repo URL. Do not push to `main` or `master`. Do not
retry a failed push.

## 3. Smoke

1. Call `jmeter_start_jmeter_test(test_run_id, jmx_path)`. Keep `pid`,
   `jtl_path`, and `log_path` from the result. If `status` is
   `FAILED_TO_START` or `ERROR`, the smoke failed; report `stderr` or
   `error` and go to step 4.
2. Poll `jmeter_get_jmeter_run_status(test_run_id, pid)` until `status`
   is `COMPLETE`, `NO_SAMPLES`, or `NO_JTL`, or until errors appear:
   - On the first poll where `metrics.error_count` is above 0, the
     labels in `metrics.per_label` with `errors` above 0 are the first
     failing samplers. Call `jmeter_stop_jmeter_test(test_run_id)` right
     away. The smoke has done its job once a sampler fails.
   - If the run is still `RUNNING` after 20 polls, stop it and report
     that the smoke run did not finish.
3. Call `jmeter_analyze_jmeter_log(test_run_id, log_source="jmeter")`.
   `"jmeter"` reads this local run's log; the default `"blazemeter"`
   reads BlazeMeter run logs, which is the execution-agent's job. The
   result gives the issue count by severity and the paths of its CSV,
   JSON, and Markdown reports.
4. Set `smoke_status` to `PASS` only when the last status was `COMPLETE`
   with `metrics.total_samples` above 0 and `metrics.error_count` 0.
   Otherwise `FAIL`.

## 4. Return

- `jmx_path` and `smoke_status`.
- On `FAIL`: the first failing samplers with their error counts, total
  samples, and the log analysis summary (`message`).
- `log_path` and the log analysis report paths the tools returned.
- The git fields the push returned (`git_html_url`, `git_commit_sha`,
  `git_branch_created`). Omit them when step 2 was skipped.

Do not call BlazeMeter or `provision_performance_test`. The
execution-agent provisions after you return, including when
`smoke_status` is `FAIL`.

A failed smoke is a result, not a cue to start `debug-jmeter-script`,
unless the user asked you to fix it.
