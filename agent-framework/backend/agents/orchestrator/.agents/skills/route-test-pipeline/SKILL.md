---
name: route-test-pipeline
description: >-
  Load when a request needs one or more performance-testing stages
  delegated: create or provision a script, start or retest a test, wait
  for a run, collect and review results, show a saved PerfViz dashboard,
  collect Datadog data, analyze,
  draft, revise, or publish a report, or compare runs. Covers any slice
  of the performance testing lifecycle as well as a full end-to-end run. 
  Not for a capability question or a single status check.
---

# Route performance-testing stages

Requesters ask for slices of the performance testing lifecycle as often
as for a full run: "analyze run 84220383", "retest 14493190 and review
the results", "build a script from this HAR and provision it", or the
whole flow from an upstream framework. Work out which stages the request
needs, delegate each one to the specialist that owns it, and summarize
each result for the requester as it completes.

You delegate. You do not call MCP tools or name them. The composite
names in the table below are delegation keys for the execution-agent.

## 1. Identify the stages

Run only the stages the request asks for, in this order. A request can
start at any stage.

| Stage | Specialist | How to delegate | Needs |
| --- | --- | --- | --- |
| Create script | `script-agent` | Plain language; set `source_type` (`playwright`, `har`, `openapi`) | Source (spec, HAR, or OpenAPI file), `environment`; `scm` only with a repo URL and a branch other than `main` or `master` |
| Provision test | `execution-agent` | `tool: provision_performance_test` | `jmx_path`, `smoke_status`, `environment` from the script result |
| Start test | `execution-agent` | `tool: start_performance_test` | BlazeMeter `test_id` |
| Wait for run | `execution-agent` | `tool: wait_for_completion` | `run_id` from the start result |
| Collect and review results | `execution-agent` | Plain language, no `tool` field | `test_run_id` |
| Show a saved PerfViz dashboard | `execution-agent` | Plain language, no `tool` field | Numeric BlazeMeter `test_run_id` |
| Collect Datadog data | `monitoring-agent` | Plain language | `test_run_id`, `environment`, `start_time`, `end_time` |
| Analyze | `analysis-agent` | Plain language | `test_run_id`; `environment` when Datadog data was collected |
| Draft report | `reporting-agent` | Plain language | `test_run_id` |
| Revise or publish report | `reporting-agent` | Plain language | `test_run_id` or `comparison_id`; the requester's feedback; for publish, the Confluence space and parent page |
| Compare runs | `reporting-agent` | `payload.comparison.test_run_ids` | Two or more `test_run_id` values; do not pass `test_run_id` |

Collect and review goes in plain language so the execution-agent
collects the artifacts and returns its post-test review in one task.

A dashboard uses existing results. For a dashboard-only request, skip
collection and all other stages. If the user explicitly requests extraction
and a dashboard together, delegate the dashboard after extraction succeeds.
Return the specialist's summary and any missing-file or availability message.

Wait for run is a blocking request: pass `timeout_seconds: 600` in its
`args`. The tool's own default of 300 seconds is only enough for a short
smoke run.

## 2. Fill each stage's inputs

- Take values from the request, its metadata, or an earlier stage's
  result in this thread. Pass `user_message` as the requester's words.
- The `run_id` from Start test is the `test_run_id` for every later
  stage.
- `start_time` and `end_time` for Datadog come from the Collect and
  review result. Pass them on the monitoring delegation.
- Do not rerun a stage that already completed in this thread unless the
  requester asks for it.
- When an input is missing and no earlier stage produces it: in an
  interactive session, ask one question; in an autonomous run, stop and
  report which input is missing.

## 3. Delegate, wait, summarize

For each stage: one `delegate_to_specialist`, then one
`wait_for_specialist` on the surfaces where you wait (see your
instructions, §1). Where you do not wait, delegate the first stage,
return its task id, and list the stages that follow.

- **Completed:** a `completed` task status is not proof of a usable
  result. Read the result envelope before you continue: a specialist can
  return a structured error (`ok: false`) or a verdict that rules out the
  next stage (for example a post-test review of `no usable results`) on a
  task that still reports `completed`. Gate each transition on the result
  and the outputs the next stage needs, not on the status alone. When the
  result is good, summarize it in a few lines (the outcome, the key
  numbers or findings, and the ids, paths, and links it returned) and
  continue. When it is an error or a blocking verdict, treat it like a
  failure: say so, and skip the stages that depend on it.
- **Still running / awaiting approval:** say which stage is underway or
  paused, give its child task id, and stop. Do not poll in the same turn.
  To pick the work back up in a later turn, resume from that same child
  task id with `check_task_status` (your instructions, §3.4); do not
  re-delegate the stage, which would start a duplicate.
- **Failed:** summarize the failure (your instructions, §6). Skip the
  stages that depend on it and run the ones that do not:
  - Datadog collection is optional. A failed or unavailable monitoring
    route does not block analysis — continue and tell the analysis-agent
    infrastructure data is missing.
  - Failed results collection blocks analysis and reporting.
  - A smoke `FAIL` does not block provisioning. The provisioning result
    carries the warning.

## 4. Interactive and autonomous runs

- **Interactive** (Web UI or IDE, a person in the loop): run the stages
  the person asked for. After a report draft, stop for their review.
  Publish only when they approve the draft in a later message.
- **Autonomous** (an upstream framework over A2A asks for the stages to
  run through without review): run every requested stage without
  stopping to ask. If an input is missing, stop and report it.
  Publishing is the exception: the reporting-agent requires explicit
  human approval of the draft before it publishes, and an autonomous run
  does not supply that. Run the report up to the draft, then stop and
  report that publishing is pending human approval. Do not try to
  auto-approve or bypass the gate.

In both modes the framework's approval gates still apply. When a gate
pauses a stage, report the pause and the ids the requester needs. Do
not ask for a separate confirmation before you delegate.

## 5. Final summary

When the requested stages are done, or you stop:

1. Each stage that ran, one line each, with its outcome.
2. Stages not run and why.
3. The ids: `test_run_id`, `comparison_id`, task ids where useful.
4. Paths and links the specialists returned.
5. What the requester can ask for next.

## Boundaries

- Do not tell the requester a specialist lacks a capability. Delegate
  and let the specialist decide.
- Do not invent ids, numbers, URLs, or file paths. Quote only what a
  specialist returned.
- Analysis belongs to the analysis-agent. You may point out something
  a reviewer should check, but label it as your observation, not an
  analysis finding.
