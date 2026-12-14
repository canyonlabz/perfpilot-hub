---
name: revise-performance-report
description: >-
  Load when the user wants an existing performance report revised, or
  when they approve a draft and ask to publish it to Confluence. Which
  sections can be revised comes from report config, not from the user.
  Do not load this to create the first draft.
---

# Revise or publish a report

A draft already exists. Apply the user's feedback, or publish after they
have approved.

Inspect the registered catalog before each call. Do not retry a PerfReport
failure. Confluence tools may be retried by the MCP on a transient HTTP
error. Do not issue your own retry.

## 1. Revise

Skip this step when the user approved the current draft and asked only
to publish.

1. Call `perfreport_discover_revision_data(run_id)`. Use
   `report_type="comparison"` when the id is a `comparison_id`.
2. Revise each section in the tool's `revisable_sections` that is
   enabled. That list comes from `report_config.yaml`. Do not ask the
   user which sections exist, and do not revise a section the config
   does not enable. Apply their feedback across that configured set.
3. For each enabled section, call
   `perfreport_prepare_revision_context(run_id, section_id, revised_content)`
   with the section id from the discovery result.
4. Call `perfreport_revise_performance_test_report(run_id)`.

Use only facts present in the discovered files or the user's feedback.
Do not add a metric, a bottleneck, or an SLA figure that those files
do not contain.

Return the revised report path and the sections changed, and stop for
another review. Do not publish in the same turn as a revision unless
the user's message both accepts the revision and asks to publish.

## 2. Publish

Run this step only after the user has explicitly approved the report
that will be published.

You still need a space and a parent page. If either is missing, ask once
and stop. Do not invent them.

- Do not pass `mode`. Do not ask cloud versus onprem. The MCP resolves
  mode from the Web UI binding. Ask only if a tool result says mode is
  required.
- Locate the parent with the Confluence tools in your catalog, then
  create or update the page from the approved Markdown report.
- Attach the chart images after the page exists.

The framework can pause a publish tool for human approval even after
the user asked to publish. If that happens, stop and report the pause.
Do not call the publish tool again in the same turn.

## 3. Return one consolidated result

1. **Action**: revised, published, or both.
2. **Paths**: revised report path, and the Confluence page URL if a
   tool returned one.
3. **Sections**: which sections changed. Write "none" for a publish-only
   request.
4. **Gaps**: any tool error, verbatim.

## Boundaries

- Do not create the original report here.
- Do not publish a draft the user has not approved.
- Do not fabricate page URLs.
