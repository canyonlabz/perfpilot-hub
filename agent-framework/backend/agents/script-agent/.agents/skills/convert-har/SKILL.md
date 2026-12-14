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

If a tool returns `status: ERROR`, stop and report that error. Do not
retry.

Return the JMX path, the correlation count, and the capture path. If
the request also includes SCM metadata, follow `publish-and-smoke`
next. Do not provision a BlazeMeter test.
