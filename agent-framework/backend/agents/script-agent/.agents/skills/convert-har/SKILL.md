---
name: convert-har
description: >-
  Load before turning an HTTP Archive (HAR) file into a JMeter script.
  Use when the user supplies a .har file or mentions Chrome DevTools,
  Fiddler, mitmproxy, Charles, or a Postman export. Requires the
  framework test_run_id and a har path.
---

# Convert a HAR file

Use `test_run_id` verbatim. If it is missing, or the HAR path is missing,
stop and say which one you need. Do not mint an id or guess a path.

1. Call `jmeter_convert_har_to_capture(test_run_id, har_path)`. Leave
   `step_strategy` at `auto` unless the user named a strategy.
2. Call `jmeter_analyze_network_traffic(test_run_id)`.
3. Call `jmeter_generate_jmeter_script` with the capture path from step 1.
4. Set the smoke profile to 1 thread / 1-second ramp-up / 1 loop so a
   later local smoke runs at minimal load. Call
   `jmeter_analyze_jmeter_script` for the Thread Group node id, then
   `jmeter_edit_jmeter_component` with `set_prop` ops
   `ThreadGroup.num_threads=1`, `ThreadGroup.ramp_time=1`, and
   `LoopController.loops=1`. Leave the JMX at 1/1/1: the BlazeMeter test
   configures its own load at provision and run time and overrides the
   JMX thread group, so this bounds only the local JMeter smoke.

If a tool returns `status: ERROR`, stop and report that error. Do not
retry.

Return the JMX path, the correlation count, and the capture path. If
the request also includes SCM metadata, follow `publish-and-smoke`
next. Do not provision a BlazeMeter test.
