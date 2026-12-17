---
name: repair-jmeter-script
description: >-
  Load before repairing an existing JMeter script that failed its smoke
  test: correlation, header, data, and sampler fixes on a JMX that already
  exists. Covers the smoke-to-first-failure loop, a PerfMemory search
  of that failure against past issues, and the result to return.
  Requires the framework test_run_id and the JMX.
---

# Repair a JMeter script

Use `test_run_id` verbatim. If the JMX or the test run id is missing, stop
and say which one you need.

The JMX edit tools save a numbered backup under
`artifacts/{test_run_id}/jmeter/backups/` before each write, so every
change can be rolled back.

JMeter and PerfMemory tools are code-based. Do not call a failed tool
again with the same arguments. A failed smoke is evidence for the next
change, not a reason to repeat the last call.

## 1. Before the first change

1. Call `jmeter_analyze_jmeter_script(test_run_id, jmx_filename)` to read
   the script structure. Its `outline` lists each element as
   `[type] name (id: <node_id>)`. Use those ids as `target_node_id` for
   an edit or `parent_node_id` for an add. Call it again after a change
   when you need a node id; ids can shift.
2. Confirm the smoke profile is 1 thread / 1-second ramp-up / 1 loop. If
   the Thread Group is not 1/1/1, set it with
   `jmeter_edit_jmeter_component` (`ThreadGroup.num_threads=1`,
   `ThreadGroup.ramp_time=1`, `LoopController.loops=1`) before the first
   smoke, so every smoke runs at minimal load. Leave the JMX at 1/1/1:
   BlazeMeter sets the real load later and overrides the JMX thread
   group. This 1/1/1 edit does not count as a repair change.
3. Open a PerfMemory session with `perfmemory_store_debug_session`,
   passing `system_under_test`, `test_run_id`, `script_name`, and
   `environment` when known. Keep the `session_id`.
   `system_under_test` is the application name from the objective or
   context. If neither names it, skip PerfMemory for this repair and
   say so.

## 2. Smoke to the first failure

Run this at the start of every iteration:

1. Call `jmeter_start_jmeter_test(test_run_id, jmx_path)`. Keep `pid` from
   the result. If `status` is `FAILED_TO_START` or `ERROR`, that is the
   failure for this iteration; take the cause from `stderr` or `error`.
2. Poll `jmeter_get_jmeter_run_status(test_run_id, pid)` until `status` is
   `COMPLETE`, `NO_SAMPLES`, or `NO_JTL`, or until errors appear:
   - On the first poll where `metrics.error_count` is above 0, the labels
     in `metrics.per_label` with `errors` above 0 are the first failing
     samplers. Call `jmeter_stop_jmeter_test(test_run_id)` right away.
   - If the run is still `RUNNING` after 20 polls, stop it and treat the
     iteration as failed.
3. Call `jmeter_analyze_jmeter_log(test_run_id, log_source="jmeter")`. It
   returns the issue count by severity (`message`) and the paths of its
   reports.

A clean smoke reached `COMPLETE` with `metrics.total_samples` above 0 and
`metrics.error_count` 0.

## 3. Repair loop

Each iteration smokes, records the previous change, and makes at most one
new change. The framework enforces a hard round cap from this agent's
config (`max_tool_rounds`); when it is reached the loop is force-stopped,
so there is no fixed iteration count to track here.

1. **Smoke to the first failure** (section 2).
2. **Record the previous change.** If the previous iteration made a
   change, record it with `perfmemory_store_debug_attempt`: the
   `session_id`, `iteration_number`, the symptom it addressed,
   `sampler_name`, your `diagnosis`, and an `outcome` of `resolved` when
   this smoke is clean. Otherwise use `failed`, or the more specific
   `environment_issue`, `test_data_issue`, `authentication_issue`, or
   `needs_investigation`.
3. **Stop when clean.**
4. **Search past issues for this failure.** PerfMemory is how you look
   up issues that already happened, and the fix that cleared each one.
   Search only after this iteration's smoke has named the failure. Call
   `perfmemory_find_similar_attempts` with `system_under_test` and a
   `symptom_text` that states the failing sampler, the error text, and
   the response code when you have it. A past fix applies when it is the
   same kind of failure on this application, for example the same login
   sampler missing the same token. Do not copy a fix onto a different
   sampler because a word in the error matched.
   - `apply_known_fix`: apply that match's recorded fix as this
     iteration's one change, and pass its `attempt_id` as
     `matched_attempt_id` when you record the attempt.
   - `review_suggestions`: use a suggestion only when it names this
     sampler and this error. Otherwise treat it as `no_match`.
   - `no_match`: diagnose from the failing sampler, the log summary, and
     the script outline, then make one new change.
5. **Change one thing.** Apply a single fix with
   `jmeter_edit_jmeter_component` or `jmeter_add_jmeter_component`, using
   arguments from that tool's schema.

Also stop when the same sampler fails the same way after seven changes
in a row: that is a no-progress signal, not a hard cap. Do not stop
earlier just because a correlation took several edits to get right.
Never end on an edit a smoke has not validated — run a smoke after every
change you keep, so the last retained edit is proven, or its failure
recorded, before you return.

The log analysis returns counts by severity and report paths. The
per-issue detail is in those report files, which you cannot open. Work
from the failing samplers, the log analysis summary, the start error
when there is one, and the script structure.

## 4. Close out

- **Clean:** the attempt that fixed it was already recorded with an
  `outcome` of `resolved` in the loop. Call
  `perfmemory_close_debug_session` with `final_outcome="resolved"` and
  that attempt's id as `resolution_attempt_id`. Do **not** call
  `perfmemory_verify_attempt`: that flag means a human reviewed and
  confirmed the lesson, and an automated smoke pass is not that review.
  Leave verification to a human.
- **Not clean:** call `perfmemory_close_debug_session` with
  `final_outcome="iteration_limit_reached"`, `"unresolved"`, or the more
  specific outcome that fits.

Record a fix as resolved only when a clean smoke proved it; leave the
human-verified flag for a reviewer.

## 5. Return

1. **Status**: `PASS`, `FAIL`, or `stopped`.
2. **JMX path** of the file you last ran, and whether a smoke validated
   the final retained edit. If the loop was force-stopped right after an
   edit, say that edit is unverified.
3. **Iterations**: the change made in each one and the smoke result, one
   line each.
4. **Last failure**: the failing samplers and the log analysis summary,
   or "none".
5. **PerfMemory**: the `session_id` and final outcome, or "skipped" and
   why.
6. **Next step**: on `PASS`, the script is ready for the execution-agent
   to provision. On failure, what is still wrong.
