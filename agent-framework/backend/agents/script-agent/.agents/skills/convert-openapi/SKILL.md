---
name: convert-openapi
description: >-
  Load before turning a Swagger 2 or OpenAPI 3 spec into a JMeter script.
  Use when the user supplies a spec file or mentions Swagger or OpenAPI.
  Requires the framework test_run_id and a spec path.
---

# Convert an OpenAPI spec

Use `test_run_id` verbatim. If it is missing, or the spec path is missing,
stop and say which one you need. Do not mint an id or guess a path.

1. Call `jmeter_convert_swagger_to_capture(test_run_id, spec_path)`.
   Pass `base_url` only when the user or the project context names one.
   Leave `step_strategy` at `tag` unless the user named another.
2. Call `jmeter_analyze_network_traffic(test_run_id)`.
3. Call `jmeter_generate_jmeter_script` with the capture path from step 1.
4. Set the smoke profile to 1 thread / 1-second ramp-up / 1 loop so a
   later local smoke runs at minimal load. Call
   `jmeter_analyze_jmeter_script` for the Thread Group node id, then
   `jmeter_edit_jmeter_component` with `set_prop` ops
   `ThreadGroup.num_threads=1`, `ThreadGroup.ramp_time=1`, and
   `LoopController.loops=1`. If the generated script has no thread group,
   skip this step. Leave the JMX at 1/1/1: the BlazeMeter test configures
   its own load at provision and run time and overrides the JMX thread
   group, so this bounds only the local JMeter smoke.

The generated script is API-level. Add a thread group, a load profile,
or assertions only when the user asked for them, using
`jmeter_add_jmeter_component` with arguments taken from its schema.

If a tool returns an error, stop and report it. Do not retry.

Return the JMX path and the capture path. If the request also includes
SCM metadata, follow `publish-and-smoke` next. Do not provision a
BlazeMeter test.
