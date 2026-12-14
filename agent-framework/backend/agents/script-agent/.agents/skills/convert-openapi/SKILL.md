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

The generated script is API-level. Add a thread group, a load profile,
or assertions only when the user asked for them, using
`jmeter_add_jmeter_component` with arguments taken from its schema.

If a tool returns an error, stop and report it. Do not retry.

Return the JMX path and the capture path. If the request also includes
SCM metadata, follow `publish-and-smoke` next. Do not provision a
BlazeMeter test.
