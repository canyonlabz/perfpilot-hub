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
`artifacts/{test_run_id}/jmeter/testdata_csv/`. You have no tool that copies
files there. If the smoke fails because a data file is missing, report
that as the cause so the requester can stage the file.

## 2. Git

Skip this step when `scm.url` is absent. Say the script is local only
and there will be no GitHub link.

A push requires an explicit target branch. Do not call `github_push_jmx`
without a `branch`: when it is omitted the GitHub MCP falls back to the
repository's default branch, which is often `main`. If `scm.url` is
present but no branch is given, ask for a feature branch and skip the
push until you have one. Never push to `main` or `master`.

When `scm.url` and a feature branch are present, call `github_push_jmx`
with:

- `local_path`: the JMX path
- `repo_url`: `scm.url`
- `branch`: the feature branch (required; never `main` or `master`)
- `path` when the delegation includes it
- `token` only when the delegation includes one

Do not invent a repo URL. Do not retry a failed push.

## 3. Smoke

A smoke proves the script runs end to end; it is not a load test.
Confirm the JMX is at its 1 thread / 1-second ramp-up / 1 loop smoke
profile before you start it. Scripts from the conversion and capture
skills are already 1/1/1; if this JMX came from elsewhere, call
`jmeter_analyze_jmeter_script` and, when the Thread Group is not 1/1/1,
set it with `jmeter_edit_jmeter_component` (`ThreadGroup.num_threads=1`,
`ThreadGroup.ramp_time=1`, `LoopController.loops=1`). BlazeMeter sets the
real load later and overrides the JMX thread group.

1. Call `jmeter_start_jmeter_test(test_run_id, jmx_path)`. Keep `pid`,
   `jtl_path`, and `log_path` from the result, and note the start time.
   If `status` is `FAILED_TO_START` or `ERROR`, the smoke failed; report
   `stderr` or `error` and go to step 4.
2. Poll `jmeter_get_jmeter_run_status(test_run_id, pid)` until `status`
   is `COMPLETE`, `NO_SAMPLES`, or `NO_JTL`, or until errors appear:
   - On the first poll where `metrics.error_count` is above 0, the
     labels in `metrics.per_label` with `errors` above 0 are the first
     failing samplers. Call `jmeter_stop_jmeter_test(test_run_id)` right
     away. The smoke has done its job once a sampler fails.
   - Stop the run and report that the smoke did not finish once it has
     been `RUNNING` for more than ~2 minutes of elapsed time or after 20
     polls, whichever comes first.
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

A failed smoke is a result, not a cue to call `repair_jmeter_script`,
unless the user asked you to fix it.
