---
name: debug-jmeter-script
description: >-
  Load when the user asks to debug, fix, or re-test an existing JMeter
  script after a smoke failure. Use for correlation, header, and sampler
  fixes on a JMX that already exists. Requires the framework test_run_id
  and a JMX path.
---

# Debug a JMeter script

This skill moves to `script-repair-agent` when that agent is added. The
script-agent will then start that agent instead of running this loop.
Until then, the script-agent runs it.

Use `test_run_id` verbatim. If the JMX path or the test run id is
missing, stop and say which one you need.

The JMX edit tools save a numbered backup under
`artifacts/{test_run_id}/jmeter/backups/` before each write, so every
change can be rolled back.

JMeter tools are code-based. Do not call a failed tool again with the
same arguments. A failed smoke is evidence for the next change.

## 1. Before the first change

1. Call `jmeter_analyze_jmeter_script(test_run_id, jmx_filename)` to read
   the script structure. Its `outline` lists each element as
   `[type] name (id: <node_id>)`. Use those ids as `target_node_id` for
   an edit or `parent_node_id` for an add. Call it again after a change
   when you need a node id; ids can shift.
2. Open a PerfMemory session with `perfmemory_store_debug_session`,
   passing `system_under_test`, `test_run_id`, `script_name`, and
   `environment` when known. Keep the `session_id`.
   `system_under_test` is the application name from the request or the
   project context. If neither names it, skip PerfMemory for this run
   and say so.

## 2. Loop, at most four iterations

1. **Smoke to the first failure.** Start the script, poll the live
   status, and stop the run on the first poll that reports errors, as in
   `publish-and-smoke` step 3. Note the failing samplers (labels in
   `metrics.per_label` with `errors` above 0). Then call
   `jmeter_analyze_jmeter_log(test_run_id, log_source="jmeter")`.
2. **Record the previous change.** If the previous iteration made a
   change, record it with `perfmemory_store_debug_attempt`: the
   `session_id`, `iteration_number`, the symptom it addressed,
   `sampler_name`, your `diagnosis`, and an `outcome` of `resolved` when
   this smoke is clean. Otherwise use `failed`, or the more specific
   `environment_issue`, `test_data_issue`, `authentication_issue`, or
   `needs_investigation`.
3. **Stop when clean.** A smoke that reached `COMPLETE` with samples and
   no errors ends the loop.
4. **Look for a known fix.** Call `perfmemory_find_similar_attempts` with
   the symptom (failing sampler, error counts, log analysis summary) and
   `system_under_test`. A validated match is the first change to try.
5. **Change one thing.** Apply a single fix with
   `jmeter_edit_jmeter_component` or `jmeter_add_jmeter_component`, using
   arguments from that tool's schema. One change per iteration, so each
   smoke shows what that change did.

Also stop when the same sampler fails the same way after two changes in
a row.

The log analysis returns counts by severity and the paths of its
reports. The per-issue detail is in those report files, which you
cannot open. Work from the failing samplers, the log analysis summary,
and the script structure.

## 3. Close out

- **Clean:** call `perfmemory_verify_attempt` for the attempt that fixed
  it, then `perfmemory_close_debug_session` with
  `final_outcome="resolved"` and that `resolution_attempt_id`.
- **Not clean:** call `perfmemory_close_debug_session` with
  `final_outcome="iteration_limit_reached"`, `"unresolved"`, or the more
  specific outcome that fits.

Verify and store as resolved only a fix that a clean smoke proved.

## 4. Return

1. **Status**: `PASS`, `FAIL`, or `stopped`.
2. **JMX path** of the file you last ran.
3. **Iterations**: the change made in each one and the smoke result, one
   line each.
4. **Last failure**: the failing samplers and the log analysis summary,
   or "none".
5. **PerfMemory**: the `session_id` and final outcome, or "skipped" and
   why.
6. **Next step**: on `PASS`, the script is ready to hand to the
   execution-agent for provisioning. On failure, what is still wrong.
   Do not provision BlazeMeter.
