# 📋 PerfPilot-Hub — Changelog (December 2026)

This document summarizes the enhancements added to PerfPilot-Hub during December 2026.

---

## 📑 Table of Contents

- [💾 1. Durable native AG2 event history](#1-durable-native-ag2-event-history)
- [✨ 2. Files created](#2-files-created)
- [🔧 3. Files modified](#3-files-modified)
- [🖥️ 4. CopilotKit / Web-UI AG-UI 1.0 browser-client upgrade](#4-copilotkit--web-ui-ag-ui-10-browser-client-upgrade)
- [🔧 5. Files modified (Web-UI upgrade)](#5-files-modified-web-ui-upgrade)
- [🎯 6. Orchestrator single-voice wait](#6-orchestrator-single-voice-wait)
- [🔧 7. Files modified (streaming chat + single-voice wait)](#7-files-modified-streaming-chat--single-voice-wait)
- [💬 8. Longer specialist completion summaries](#8-longer-specialist-completion-summaries)
- [📋 9. Skill-load log](#9-skill-load-log)
- [🧩 10. Skills for the remaining agents](#10-skills-for-the-remaining-agents)
- [🛠️ 11. Script repair subagent](#11-script-repair-subagent)
- [🧩 12. Agent skills guide](#12-agent-skills-guide)
- [✅ 13. Phase 2 marked complete](#13-phase-2-marked-complete)
- [🔧 14. Skill review fixes](#14-skill-review-fixes)
- [🗂️ 15. Read-only artifact filesystem access](#15-read-only-artifact-filesystem-access)
- [✅ 16. FastMCP v4 upgrade completed](#16-fastmcp-v4-upgrade-completed)
- [📁 17. MCP server layout](#17-mcp-server-layout)
- [18. BlazeMeter run summary errors](#18-blazemeter-run-summary-errors)
- [📚 19. Framework documentation refresh](#19-framework-documentation-refresh)
- [📚 20. Remaining documentation refresh](#20-remaining-documentation-refresh)
- [📚 Previous Changelogs](#previous-changelogs)

---

## 💾 1. Durable native AG2 event history

**Branch:** `upgrade/ag2-1.3.2-agui-1.0.0`

`agent_stream_events` (migration `017`) now receives the native AG2 event
stream. The human chat transcript is unchanged: both surfaces still rebuild
each turn from `conversation_messages`, and nothing replays the stored events
back into a model turn — this change only writes them.

A per-turn persistence observer records each turn's **non-transient** AG2
events (model responses, tool calls, tool results, usage) from both native
ask sites:

- **Web UI** — the CopilotKit `AGUIStream.dispatch`, keyed by the CopilotKit
  thread id.
- **A2A** — the orchestrator and every specialist via `agent.ask`, keyed by
  the client-supplied context id. A stateless A2A request (no context id)
  writes nothing.

The observer does not write during the run. AG2 already retains the turn's
events, so the observer captures the run context and, after the turn
completes, appends the retained non-transient events through an
`ag2.history.Storage` adapter over `agent_stream_events`. Persisting after the
turn keeps database I/O off the AG2 dispatch pipeline. Events are stored as
JSON (never pickled): each row carries the event class name and a payload that
includes the fully-qualified class name, so a row can be rebuilt into an event
instance. Write failures are logged and swallowed; a persistence hiccup never
breaks the turn.

Identity resolution, task ownership, and `conversation_messages` behavior are
unchanged. There is no `user_id` column on this log; a reader must derive
ownership from the parent thread when a read path is added later.

---

## ✨ 2. Files created

| File | Purpose |
|------|---------|
| `agent-framework/backend/stores/stream_event_store.py` | Append-only access to the `agent_stream_events` native-event log |
| `agent-framework/backend/stores/db_event_storage.py` | `ag2.history.Storage` adapter + per-turn persistence observer factory |
| `agent-framework/backend/agui/__init__.py` + `agui/event_history.py` | AG-UI server package; Web-UI event observer bind keyed by CopilotKit thread id |
| `agent-framework/backend/a2a/server/utils/event_history.py` | A2A event observer bind keyed by the client context id |
| `tests/agent_framework/stores/test_stream_event_store.py` | 7 tests for the append-only event store (DB faked) |
| `tests/agent_framework/stores/test_db_event_storage.py` | 13 tests: event serialization round-trip, key-bound adapter, persistence observer |
| `tests/agent_framework/agui/test_event_history.py` + `a2a/test_event_history_bind.py` | Observer-bind tests for both surfaces |

---

## 🔧 3. Files modified

| File | Changes |
|------|---------|
| `agent-framework/backend/agui_server.py` | Durable event-history observer on the CopilotKit dispatch, flushed after the turn |
| `agent-framework/backend/services/task_executor.py` | A2A orchestrator turn attaches the durable event-history observer |
| `agent-framework/backend/services/specialist_agents.py` | Specialists attach the durable event-history observer; `_run_native_agent` flushes it after `agent.ask` |
| `agent-framework/backend/sql/017_create_agent_stream_events.sql` | Corrected the `Storage`-mapping header comment (documentation only; no DDL change, migration not re-run) |

---

## 🖥️ 4. CopilotKit / Web-UI AG-UI 1.0 browser-client upgrade

**Branch:** `upgrade/copilotkit-1.88.0-agui-1.0.2`

The Web UI moved off the pre-1.0 AG-UI browser client onto the AG-UI 1.0
contract. CopilotKit (`@copilotkit/react-core`, `@copilotkit/react-ui`,
`@copilotkit/runtime`) is pinned to exact `1.88.0`, which brings
`@ag-ui/client 1.0.2` transitively as a single resolved copy. The pin is exact
on purpose: `1.89.0` and later move the browser client to `1.0.5`, so pinning
holds the app on the vetted `1.0.2` contract as a starting floor. The top-level
`@ag-ui/client` dependency was removed so the resolved tree carries one client
(avoiding a duplicate `HttpAgent` type and split `zod`). A Node/npm `engines`
floor was added (`node >= 25.2.1`, `npm >= 11.6.2`).

The CopilotKit runtime route (`app/api/copilotkit/route.ts`) is unchanged in
shape: a single static `POST` route that forwards the chat request to the
backend AG-UI mount with cookie forwarding.

A known, benign console/log artifact remains: the `1.88.0` client issues a
`GET /api/copilotkit/info` probe. `/info` is a **v2** runtime endpoint (it
feeds agent capabilities to the v2 `useAgent` hook); this app uses the **v1**
runtime endpoint and the v1 `useCopilotChat` hook, which do not implement or
consume `/info`. The probe therefore does not resolve and does not affect chat,
persistence, or delegation. Serving `/info` for real would require adopting the
v2 runtime endpoint, which is deferred to a separate CopilotKit v2 migration.

For local orchestration the frontend now runs as its container image under
Aspire (`AddDockerfile`) instead of a host `npm run dev` process, reaching the
agent backends by their resource DNS names. The frontend image base moved from
`node:22-slim` to `node:25.2.1-slim`.

Verified in the running container: dependency resolution (single
`@ag-ui/client 1.0.2`), chat, thread persistence, and specialist delegation
with real MCP tool calls. Surfacing specialist results in the chat is addressed
in section 6 (Orchestrator single-voice wait).

---

## 🔧 5. Files modified (Web-UI upgrade)

| File | Changes |
|------|---------|
| `agent-framework/frontend/ui/package.json` | CopilotKit pinned to exact `1.88.0`; removed the top-level `@ag-ui/client` (now transitive `1.0.2`); added `engines` (`node >= 25.2.1`, `npm >= 11.6.2`) |
| `aspire/apphost.cs` | Frontend runs as its container image (`AddDockerfile`) instead of host `npm run dev`; backend URLs resolved by resource DNS name; removed the now-unused JavaScript hosting package directive |
| `docker/agent-frontend/Dockerfile` | Base image `node:22-slim` → `node:25.2.1-slim` |
| `docker/agent-frontend/README.md` | Base-image reference updated to `node:25.2.1-slim` |
| `docs/aspire/aspire-setup-guide.md` | Frontend documented as containerized under Aspire; Node prerequisite note updated |
| `package.json`, `package-lock.json` (repository root) | Removed stray non-application manifest and lockfile left by an earlier attempt |

The CopilotKit runtime route (`app/api/copilotkit/route.ts`) keeps its original
single static `POST` handler; only an inline comment was added noting it must
stay a static route, since the `/api/:path*` rewrite would otherwise intercept
a dynamic route and forward it to the backend.

---

## 🎯 6. Orchestrator single-voice wait

**Branch:** `upgrade/copilotkit-1.88.0-agui-1.0.2`

After delegating, the Orchestrator calls `wait_for_specialist` once and
summarizes the specialist result in its own reply. The completion push is
skipped for that task, so a short delegation produces one assistant summary
on AG-UI and on A2A `SendStreamingMessage`. The wait polls on a standalone
database connection until the task is terminal, interrupted, or the
per-agent budget (default 60 seconds) elapses. On timeout the Orchestrator
says the work is underway and the completion push delivers later.

A2A `SendMessage` still returns after the Orchestrator names the child task
id. The post-turn streaming wait remains only for children the in-turn wait
did not already handle.

---

## 🔧 7. Files modified (streaming chat + single-voice wait)

| File | Changes |
|------|---------|
| `agent-framework/backend/agents/orchestrator/tools/wait_for_specialist.py` | New fifth Orchestrator tool — a bounded in-turn wait for a delegated task |
| `agent-framework/backend/agents/orchestrator/{agent.py, INSTRUCTIONS.md, config.example.yaml}` | Register and use `wait_for_specialist`; delegate → wait → summarize flow; per-agent wait timeout (default 60s) |
| `agent-framework/backend/services/{subscriptions.py, task_executor.py}` | In-turn-consumer registry; skip the completion push when the Orchestrator summarized the result in-turn |
| `agent-framework/frontend/ui/components/chat/chat-panel.tsx` | Specialist results surface inline in the chat; completion-summary reload fallback |
| `agent-framework/frontend/ui/lib/useSpecialistProgress.ts`, `components/chat/specialist-progress.tsx` | Specialist-task SSE subscription; task status retained as hidden DOM comments (no visible chip) |

---

## 💬 8. Longer specialist completion summaries

**Branch:** `feature/agent-skills-subagents-and-enhancements`

The message injected into the conversation when a specialist task
completes now keeps up to 2,500 characters of the specialist reply
(previously 1,000). A post-test summary with KPIs and a report URL was
being cut mid-sentence.

| File | Changes |
|------|---------|
| `agent-framework/backend/services/task_executor.py` | Completion-summary cap raised to 2,500 characters |
| `tests/agent_framework/services/test_completion_summary_enrichment.py` | Truncation test follows the new cap |

---

## 📋 9. Skill-load log

**Branch:** `feature/agent-skills-subagents-and-enhancements`

When an agent calls `load_skill`, the server log now records the agent
name, the skill name, and whether the load succeeded. The skill text is
not logged.

| File | Changes |
|------|---------|
| `agent-framework/backend/core/agent_harness.py` | `skill_loaded` event on `load_skill` |
| `tests/agent_framework/core/test_agent_harness.py` | Success, failure, and other-tool cases |

---

## 🧩 10. Skills for the remaining agents

**Branch:** `feature/agent-skills-subagents-and-enhancements`

Analysis, monitoring, reporting, the orchestrator, and the script-agent
now load procedures on demand the same way the execution-agent loads
`post-test-results`. Each agent's `INSTRUCTIONS.md` keeps identity and
guardrails and names the skill to load. Notifications-agent is unchanged.

| Agent | Skills |
|------|---------|
| analysis-agent | `analyze-collected-results` |
| monitoring-agent | `collect-datadog-metrics` |
| reporting-agent | `generate-performance-report`, `revise-performance-report`, `compare-test-runs` |
| orchestrator | `route-test-pipeline` |
| script-agent | `capture-browser-flow`, `convert-har`, `convert-openapi`, `publish-and-smoke`, `debug-jmeter-script` |

Analysis and monitoring `max_tool_rounds` is 12 so a skill load plus the
procedure still fits.

- **Stage-based routing.** `route-test-pipeline` handles any slice of the
  lifecycle (for example "analyze run X" or "retest and review") as well
  as a full run. It delegates only the requested stages, summarizes each
  result as it completes, and distinguishes interactive sessions (stop
  for report review) from autonomous A2A runs.
- **Results collection goes to the execution-agent in plain language**,
  so it loads `post-test-results` and returns its review. Provision,
  start, and wait still use composite `tool` dispatch; the wait passes a
  600-second timeout.
- **`post-test-results` analyzes both log sources**: the BlazeMeter load
  generators' JMeter logs and any local JMeter run logs, reported
  separately because they cover different runs.
- **Local smoke tests** poll live JMeter status, stop at the first
  failing sampler, and analyze logs with `log_source="jmeter"`.
  `debug-jmeter-script` stays on the script-agent until
  `script-repair-agent` exists.

---

## 🛠️ 11. Script repair subagent

**Branch:** `feature/agent-skills-subagents-and-enhancements`

Script repairs after a failed smoke test now run in a dedicated
`script-repair-agent`, which the script-agent invokes as an AG2 subagent
tool (`Agent.as_tool`, the AG2 1.4-compatible replacement for
`TaskConfig`). The repair runs inside the script-agent's task, so its
result returns to the script-agent's reply. The orchestrator and chat are
not blocked; the script-agent task stays running until the repair ends.

- **New agent folder** `agents/script-repair-agent/` with the four-file
  pattern, `jmeter` and `perfmemory` gateway tools, and a 100-round cap.
  It is not in `KNOWN_AGENTS`, so the orchestrator cannot list or
  delegate to it.
- **Skill moved and renamed:** the script-agent's `debug-jmeter-script`
  is now `repair-jmeter-script` on the repair agent. It includes the
  smoke-to-first-failure loop, PerfMemory session and attempt records,
  and verifies only fixes a clean smoke proved.
- **Script-agent tool** `repair_jmeter_script`, called only when the user
  asks for a fix. The subagent reuses the script-agent's model config,
  so the existing end-of-task close releases it. If the repair agent
  cannot be built, the script-agent runs without the tool.

| File | Change |
|------|--------|
| `agents/script-repair-agent/*` | New agent: factory, prompt, card, config, `repair-jmeter-script` skill |
| `agents/script-agent/agent.py` | Registers the subagent tool |
| `agents/script-agent/INSTRUCTIONS.md` | Repairs section; removed the debug skill |
| `agents/script-agent/.agents/skills/publish-and-smoke/SKILL.md` | Points at the repair tool |
| `agent-framework/backend/README.md` | Agent skills folder and the repair subagent |

---

## 🧩 12. Agent skills guide

**Branch:** `feature/agent-skills-subagents-and-enhancements`

Public guide for the on-demand skills each agent loads.

| File | Changes |
|------|---------|
| `docs/agent-framework/agent-skills.md` | New guide: layout, runtime, and the skill catalog |
| `docs/README.md` | Index link |
| `agent-framework/README.md` | Link under "Where to learn more" |

---

## ✅ 13. Phase 2 marked complete

**Branch:** `feature/agent-skills-subagents-and-enhancements`

The public roadmap now records Phase 2 as shipped: Agent Skills and the
script repair subagent. Multimodality, image generation, decision models,
built-in tools, and voice stay on the longer-term list.

| File | Changes |
|------|---------|
| `ROADMAP.md` | Phase 2 completed; current state and phase summary updated |
| `README.md` | Roadmap summary, shipped checklist, Script Repair Agent |

---

## 🔧 14. Skill review fixes

**Branch:** `feature/agent-skills-subagents-and-enhancements`

A static review of the new per-agent skills against the MCP
implementations surfaced several correctness and safety gaps. These are
skill and instruction edits only; no MCP or agent code changed.

- **Bounded local smoke (1/1/1).** The JMeter runner executes a JMX at
  its configured load with no thread override, so a smoke could run a
  full load locally. The creation skills now set the thread group to
  1 thread / 1-second ramp-up / 1 loop after generating a script, and
  the repair skill sets it before the first smoke. The JMX is left at
  1/1/1 on purpose: BlazeMeter configures the real load at provision and
  run time and overrides the JMX thread group. `publish-and-smoke` also
  bounds the smoke by elapsed time.
- **Push requires an explicit branch.** `github_push_jmx` falls back to
  the repository's default branch (often `main`) when no branch is
  given, so `publish-and-smoke` now requires an explicit feature branch
  and never pushes to `main` or `master`.
- **Repair records, humans verify.** `repair-jmeter-script` no longer
  calls `perfmemory_verify_attempt` after a clean smoke — that flag is
  for human review. It records the fix as `resolved` and closes the
  session. The hard-coded iteration count is gone (the round cap is
  config-driven); the no-progress guard now allows up to seven changes
  on one sampler, and the loop smokes after every retained edit.
- **Comparison report revision.** `revise-performance-report` carries
  `report_type="comparison"` through discovery, section save, and
  assembly, so a comparison revision no longer falls back to single-run
  paths. It also states that the agent has no filesystem-read tool and
  must revise from the discovery result and the user's feedback, not
  from files it cannot open.
- **Confluence publishing.** The publish step now embeds charts into the
  page after attaching them, and allows retrying Confluence read calls
  on transient errors while leaving page create/update non-retried.
- **Report input visibility.** `generate-performance-report` reports a
  missing performance-analysis input in its outcome, and
  `compare-test-runs` reports omitted runs and routes an existing
  `comparison_id` to revision/publishing instead of re-creating it.
- **Routing gates on the result.** `route-test-pipeline` gates each
  transition on the specialist result, not the task status alone (a
  `completed` task can carry an error or a "no usable results" verdict),
  explains how to resume from a child task id, treats Datadog as
  optional, and keeps autonomous publishing behind the reporting-agent's
  human-approval gate.
- **Datadog retries.** `collect-datadog-metrics` and the monitoring
  instructions align on the retry policy: the agent retries transient
  API failures up to three times (5-second spacing) but not
  `datadog_load_environment`, which reads local config.

| File | Change |
|------|--------|
| `agents/script-agent/.agents/skills/convert-har/SKILL.md` | Set 1/1/1 smoke profile after generation |
| `agents/script-agent/.agents/skills/convert-openapi/SKILL.md` | Set 1/1/1 smoke profile after generation |
| `agents/script-agent/.agents/skills/capture-browser-flow/SKILL.md` | Set 1/1/1 smoke profile after generation |
| `agents/script-agent/.agents/skills/publish-and-smoke/SKILL.md` | Explicit push branch; 1/1/1 confirmation; elapsed-time smoke bound |
| `agents/script-repair-agent/.agents/skills/repair-jmeter-script/SKILL.md` | 1/1/1 before smoke; no auto verify; no fixed iteration count; no-progress guard to seven; smoke after each retained edit |
| `agents/script-repair-agent/config.example.yaml` | `max_tool_rounds` 100 → 175 |
| `agents/reporting-agent/.agents/skills/revise-performance-report/SKILL.md` | Comparison `report_type` threading; no-filesystem wording; Confluence read retry; chart-embed on publish |
| `agents/reporting-agent/.agents/skills/generate-performance-report/SKILL.md` | Report missing performance-analysis input |
| `agents/reporting-agent/.agents/skills/compare-test-runs/SKILL.md` | Run-list trigger; omitted runs; route existing `comparison_id` |
| `agents/orchestrator/.agents/skills/route-test-pipeline/SKILL.md` | Gate on result; resume by child task id; Datadog optional; autonomous-publish approval |
| `agents/monitoring-agent/.agents/skills/collect-datadog-metrics/SKILL.md` | Retry API tools 3×, not `load_environment` |
| `agents/monitoring-agent/INSTRUCTIONS.md` | Retry wording aligned; `load_environment` exception |
| `agents/execution-agent/.agents/skills/post-test-results/SKILL.md` | BlazeMeter re-run retry aligned to 3× |
| `docs/agent-framework/agent-skills.md` | Repair round cap described as config-driven |

Two gaps remain for a future change, both requiring MCP or agent code
rather than skills: a bounded-load smoke mode in the JMeter MCP (so a
smoke does not depend on editing the JMX), and a filesystem-read tool
for the reporting-agent so a revision can draw on the draft and source
files.

---

## 🗂️ 15. Read-only artifact filesystem access

**Branch:** `feature/agent-skills-subagents-and-enhancements`

The execution, script, script-repair, analysis, and reporting agents can now
inspect the current run's artifact folder using AG2 1.3.2's `FilesystemToolkit`
in read-only mode: `find_files` to list and `read_file` to read, scoped to
`artifacts/<test_run_id>/`. An agent can confirm which files exist and read one
(for example the reporting-agent reading a draft or analysis file to revise from
real content, or the execution-agent reading a BlazeMeter results CSV to help
debug a run) without a write path and without reaching another run's folder.

- **Read-only and run-scoped.** `services/filesystem_tools.py` builds the
  toolkit with `read_only=True` and `base_path = get_artifacts_base() /
  test_run_id`. The toolkit's path-traversal guard blocks any path that escapes
  the run folder. Calls are traced to `tool_call_traces` like every other tool,
  plus a DEBUG `log_event` at registration (off at the INFO production level).
- **No folder creation, no minting.** Tools attach only when the run folder
  already exists; a missing folder or an absent `test_run_id` is a graceful
  no-op (no tools attached).
- **Per-task wiring.** The specialist runner attaches the tools for
  script/reporting/analysis after the per-task build; script-agent forwards the
  `test_run_id` so the script-repair subagent is scoped to the same run.
- **execution-agent included.** Its intent-based delegation (no `tool` field)
  runs through the same specialist runner, so it gets the tools for debugging a
  BlazeMeter run; its composite start/wait/extract dispatch builds no LLM agent
  and is unaffected. Its "do not inspect the filesystem" rule is narrowed to
  read-only, run-scoped access.
- **Instructions + skill.** Each of the four agents gains a duplicated,
  self-contained `inspect-run-artifacts` skill, and its "do not inspect the
  filesystem" instruction is narrowed to "do not write/mutate", carving out the
  read-only, run-scoped toolkit.
- **Path fix.** `get_artifacts_base()`'s non-Docker branch now resolves to
  `{repo_root}/mcp-perf-suite/artifacts` (it pointed at `{repo_root}/artifacts`,
  a leftover from before `mcp-perf-suite` became a subfolder). The in-container
  `/app/artifacts` path is unchanged.

| File | Change |
|------|--------|
| `agent-framework/backend/services/filesystem_tools.py` | New: `register_run_filesystem_tools` (read-only, run-scoped, NEVER-raise); `FILESYSTEM_READ_AGENTS` includes execution-agent |
| `agent-framework/backend/services/specialist_agents.py` | Attach FS tools for script/reporting/analysis; pass `test_run_id` to the script-agent factory |
| `agent-framework/backend/agents/script-agent/agent.py` | `test_run_id` param; forwarded to the repair subagent |
| `agent-framework/backend/agents/script-repair-agent/agent.py` | `test_run_id` param; attaches FS tools |
| `agent-framework/backend/utils/paths.py` | Local artifacts path fix (`mcp-perf-suite/artifacts`) |
| `agents/{execution,script,script-repair,analysis,reporting}-agent/.agents/skills/inspect-run-artifacts/SKILL.md` | New skill (duplicated per agent, focus-tailored) |
| `agents/{execution,script,script-repair,analysis,reporting}-agent/INSTRUCTIONS.md` | Carve out read-only artifact access |
| `agents/reporting-agent/.agents/skills/revise-performance-report/SKILL.md` | Revise from files read via the toolkit |
| `docs/agent-framework/agent-skills.md` | Documented the read-only artifact capability |
| `tests/agent_framework/services/test_filesystem_tools.py` | New: scoping / skip / read-only unit tests |

---

<a id="16-fastmcp-v4-upgrade-completed"></a>

## ✅ 16. FastMCP v4 upgrade completed

Phase 3 is complete as of December 20, 2026. The MCP suite, gateway, and
agent backend now use **FastMCP 4.2.10**. The rebuilt Aspire services were
validated with **MCP Python SDK 2.4.0**.

- Updated the custom registry to handle v4 tool schemas and error responses.
  All 85 gateway tool names remain available across eight namespaces.
- Added optional `MCP_HTTP_KEEP_ALIVE_SECONDS` support to the gateway,
  JMeter, and BlazeMeter. Existing server defaults apply when it is unset.
- Updated GitHub MCP package metadata to require Python 3.12 or later.
- Added regression coverage for tool discovery, schemas, and hidden tools.
  All 611 tests passed. Smoke checks covered BlazeMeter workspace and project
  discovery, JMeter script inspection, PerfAnalysis on historical results,
  and PerfReport template discovery.

---

<a id="17-mcp-server-layout"></a>

## 📁 17. MCP server layout

The [MCP server layout guide](docs/engineering/mcp-servers/README.md) documents
the single Python entrypoint convention and where to place supporting modules,
feature packages, and tests.

---

<a id="18-blazemeter-run-summary-errors"></a>

## 18. BlazeMeter run summary errors

BlazeMeter run lookups now return a safe error code and message without raw
exception details. The Execution Agent and session lookup helpers distinguish
failed lookups from successful runs with no session IDs. Existing retry behavior
is unchanged.

---

<a id="19-framework-documentation-refresh"></a>

## 📚 19. Framework documentation refresh

**Branch:** `docs/update-framework-docs/`

Current public documentation, READMEs, skills, and Cursor rules now describe
the implemented stack: AG2 `1.3.2`, AG-UI `1.0.0`, CopilotKit `1.88.0`,
FastMCP `4.2.10`, and PerfViz as an optional gateway-mounted MCP. Current
docs no longer present Streamlit as the Web UI; the CopilotKit frontend is
the current browser surface. Historical monthly changelogs were left
unchanged.

- Updated the technology baseline and FastMCP rule to the `4.2.10` pin.
- Replaced remaining FastMCP `3.4.x` README claims with `4.2.10`.
- Documented nine gateway-mounted servers, including optional PerfViz.
- Removed leftover Streamlit references from current docs and rules.
- Added GitHub and PerfViz to the docs index and suite overview.

Installed package versions and MCP `uv.lock` files were not re-measured or
updated in this documentation pass.

---

<a id="20-remaining-documentation-refresh"></a>

## 📚 20. Remaining documentation refresh

**Branch:** `docs/update-framework-docs/`

Follow-up documentation updates after the first framework refresh:

- Corrected the Docker GitHub MCP README to the actual Contents API tools
  and PAT scopes.
- Added `MCP_URL_PERFVIZ` and `PERFVIZ_ENABLED` to the Docker gateway
  environment table.
- Documented PerfViz `visualizations/` output in the artifacts README and
  clarified that artifacts are local files while PerfMemory and agent state
  use PostgreSQL.
- Updated the historical Docker gateway troubleshooting note so its current
  topology matches 15 containers by default.
- Added GitHub and PerfViz to the root overview, pinned versions to the
  agent-framework READMEs, and named FastMCP 4.2.10 in the PerfViz READMEs.

---

## 📚 Previous Changelogs

| Month | Link | Highlights |
|-------|------|------------|
| November 2026 | [CHANGELOG-2026-11.md](docs/changelogs/CHANGELOG-2026-11.md) | AG2 1.3.2 + AG-UI 1.0 upgrade, project catalog schema, caller identity snapshot/restore, execution-agent delegation and MCP dispatch, LLM provider config hygiene |
| October 2026 | [CHANGELOG-2026-10.md](docs/changelogs/CHANGELOG-2026-10.md) | Framework-assigned test_run_id, A2A compliance pass, .NET Aspire orchestration, Web UI visual port, bring-your-own tokens |
| September 2026 | [CHANGELOG-2026-09.md](docs/changelogs/CHANGELOG-2026-09.md) | GitHub MCP, BlazeMeter test provisioning, A2A new-JMX pipeline, documentation refactor, Docker full-stack refactor |
| August 2026 | [CHANGELOG-2026-08.md](docs/changelogs/CHANGELOG-2026-08.md) | Repository restructuring, agent-framework containers, HITL approval flow, user identity, task management UI |
| July 2026 | [CHANGELOG-2026-07.md](docs/changelogs/CHANGELOG-2026-07.md) | Loop engineering, LLM round-trip reduction, context and token tracking, compaction |
| June 2026 | [CHANGELOG-2026-06.md](docs/changelogs/CHANGELOG-2026-06.md) | PerfPilot Agents framework, orchestrator, Execution Agent, Playwright integration, CopilotKit frontend |
| May 2026 | [CHANGELOG-2026-05.md](docs/changelogs/CHANGELOG-2026-05.md) | PerfMemory taxonomy, correlation engine, SharePoint MCP, FastMCP v3 migration, PerfPilot Hub |
| April 2026 | [CHANGELOG-2026-04.md](docs/changelogs/CHANGELOG-2026-04.md) | Skills migration, Cursor subagents, PerfMemory MCP, MS Teams MCP, KPI analysis, JMeter script validator |
| March 2026 | [CHANGELOG-2026-03.md](docs/changelogs/CHANGELOG-2026-03.md) | HITL editing tools, correlation analysis, AI-assisted debugging, artifact path alignment |
| February 2026 | [CHANGELOG-2026-02.md](docs/changelogs/CHANGELOG-2026-02.md) | Swagger/OpenAPI adapter, HAR adapter, centralized SLA config, JMeter log analysis |
| January 2026 | [CHANGELOG-2026-01.md](docs/changelogs/CHANGELOG-2026-01.md) | AI-assisted report revision, Datadog dynamic limits, report enhancements, new charts |

---

*Last Updated: December 27, 2026*
