---
name: capture-browser-flow
description: >-
  Load before generating a JMeter script from a live browser flow or a
  test spec. Use when the user mentions Playwright, browser automation,
  a test spec, or recording a user journey. Requires the framework
  test_run_id.
---

# Capture a browser flow

Use `test_run_id` verbatim. If it is missing, stop and say so. Do not
mint one.

Inspect the registered `jmeter_*` and `browser_*` catalogs before each
call. Do not retry a failed JMeter tool. A browser action may be retried
once after a fresh snapshot.

## 1. Spec

If the delegation includes `test_spec_file`, use that path and skip
`jmeter_get_test_specs`.

Otherwise call `jmeter_archive_playwright_traces`, then
`jmeter_get_test_specs`, then `jmeter_get_browser_steps` with the spec
path. Prefer the absolute path when one is returned.

## 2. Browser

Do not narrate between steps. Call the tools.

1. `browser_start_tracing` before any page action.
2. For each spec step: snapshot only when you need an element ref you do
   not already have. Then `browser_navigate`, `browser_click`,
   `browser_type`, `browser_fill_form` (several fields at once),
   `browser_select_option`, or `browser_handle_dialog` as the step
   requires. Use the ref from the snapshot. Do not guess a selector.
3. On a failed action, snapshot once and retry that action once. Then
   report it and continue.
4. Between steps, `browser_wait_for` with `time=5`. Do not wait after
   the last step.
5. `browser_stop_tracing`. Leave the browser open.

## 3. Script

1. `jmeter_capture_network_traffic` with the spec path.
2. `jmeter_analyze_network_traffic`.
3. `jmeter_generate_jmeter_script` with the capture path the previous
   tools returned.
4. Set the smoke profile to 1 thread / 1-second ramp-up / 1 loop so a
   later local smoke runs at minimal load. Call
   `jmeter_analyze_jmeter_script` for the Thread Group node id, then
   `jmeter_edit_jmeter_component` with `set_prop` ops
   `ThreadGroup.num_threads=1`, `ThreadGroup.ramp_time=1`, and
   `LoopController.loops=1`. Leave the JMX at 1/1/1: the BlazeMeter test
   configures its own load and overrides the JMX thread group, so this
   bounds only the local JMeter smoke.

## 4. Return

Report the JMX path, the correlation count, and the artifact paths the
tools returned under `artifacts/{test_run_id}/jmeter/`. Do not invent a
URL. If this request also includes SCM metadata, stop after this return
and follow `publish-and-smoke`. Do not provision a BlazeMeter test.
