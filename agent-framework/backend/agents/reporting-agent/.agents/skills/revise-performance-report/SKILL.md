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
failure; PerfReport is code-based. Confluence is API-based: on a transient
HTTP failure (network error, timeout, 5xx, or HTTP 429) you may retry a
Confluence **read or discovery** call up to 3 times, waiting 5 seconds
between tries. Do not auto-retry a page create or update — a retry can
duplicate or clobber a page; report that failure instead.

## 1. Revise

Skip this step when the user approved the current draft and asked only
to publish.

Carry the report type through every call in this step. When the id is a
`comparison_id`, pass `report_type="comparison"` to discovery, to each
`perfreport_prepare_revision_context` call, and to
`perfreport_revise_performance_test_report`. For a single run, leave the
default (`single_run`). Mixing them makes the save and assembly steps
look in the wrong place.

1. Call `perfreport_discover_revision_data(run_id)` (with
   `report_type="comparison"` for a comparison id).
2. Revise each section in the tool's `revisable_sections` that is
   enabled. That list comes from `report_config.yaml`. Do not ask the
   user which sections exist, and do not revise a section the config
   does not enable. Apply their feedback across that configured set.
3. For each enabled section, call
   `perfreport_prepare_revision_context(run_id, section_id, revised_content)`,
   passing `report_type="comparison"` for a comparison id. Use the
   section id from the discovery result.
4. Call `perfreport_revise_performance_test_report(run_id)`, again with
   `report_type="comparison"` for a comparison id.

To revise from real content, load `inspect-run-artifacts` and read the
discovered files within this run's folder — the draft under `reports/` and
the analysis/metric files the discovery result points to. Those read-only
tools are scoped to this run; you cannot reach another run. Base each
section's `revised_content` on those files, the user's feedback, and the
`additional_context` and `revision_guidelines` from discovery. Do not invent
a metric, a bottleneck, or an SLA figure, and do not claim to have read a file
you did not. If the content needed to revise a section faithfully is not
available, say so for that section rather than guessing.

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
- Then embed them: call the Confluence update-page tool so the page's
  `{{CHART_PLACEHOLDER}}` markers are replaced with the attached images.
  Attachment alone leaves the charts as file attachments, not inline in
  the report body. Set `use_revised=True` when publishing a revised
  report, and pass `report_type="comparison"` for a comparison id.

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
