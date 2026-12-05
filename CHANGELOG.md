# 📋 PerfPilot-Hub — Changelog (December 2026)

This document summarizes the enhancements added to PerfPilot-Hub during December 2026.

---

## 📑 Table of Contents

- [💾 1. Durable native AG2 event history](#1-durable-native-ag2-event-history)
- [✨ 2. Files created](#2-files-created)
- [🔧 3. Files modified](#3-files-modified)
- [🖥️ 4. CopilotKit / Web-UI AG-UI 1.0 browser-client upgrade](#4-copilotkit--web-ui-ag-ui-10-browser-client-upgrade)
- [✨ 5. Files created (Web-UI upgrade)](#5-files-created-web-ui-upgrade)
- [🔧 6. Files modified (Web-UI upgrade)](#6-files-modified-web-ui-upgrade)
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

The CopilotKit runtime route was converted from a fixed single-path handler to
an optional catch-all (`app/api/copilotkit/[[...slug]]/route.ts`) that exports
both `GET` and `POST`. In `1.88.0` the runtime endpoint is a single route
mounted at the base path that also answers a runtime-availability probe at
`GET /api/copilotkit/info`; the previous fixed route matched only the exact
base path and exported only `POST`, so that probe fell through to the backend
rewrite and returned 404. The catch-all still matches the base path for the
chat GraphQL `POST` and now also serves `/info`. The cookie/token forwarding
behavior is unchanged.

For local orchestration the frontend now runs as its container image under
Aspire (`AddDockerfile`) instead of a host `npm run dev` process, reaching the
agent backends by their resource DNS names. The frontend image base moved from
`node:22-slim` to `node:25.2.1-slim`.

Verified in the running container: dependency resolution (single
`@ag-ui/client 1.0.2`), chat, thread persistence, and specialist delegation
with real MCP tool calls. Real-time streaming of specialist progress into the
chat is a known, separate backlog item and is **not** addressed here.

---

## ✨ 5. Files created (Web-UI upgrade)

| File | Purpose |
|------|---------|
| `agent-framework/frontend/ui/app/api/copilotkit/[[...slug]]/route.ts` | Optional catch-all CopilotKit runtime route exporting `GET` + `POST`; serves the chat request at the base path and the `/info` availability probe, replacing the fixed single-path route |

---

## 🔧 6. Files modified (Web-UI upgrade)

| File | Changes |
|------|---------|
| `agent-framework/frontend/ui/package.json` | CopilotKit pinned to exact `1.88.0`; removed the top-level `@ag-ui/client` (now transitive `1.0.2`); added `engines` (`node >= 25.2.1`, `npm >= 11.6.2`) |
| `agent-framework/frontend/ui/app/api/copilotkit/route.ts` | Removed; replaced by the catch-all route above |
| `aspire/apphost.cs` | Frontend runs as its container image (`AddDockerfile`) instead of host `npm run dev`; backend URLs resolved by resource DNS name; removed the now-unused JavaScript hosting package directive |
| `docker/agent-frontend/Dockerfile` | Base image `node:22-slim` → `node:25.2.1-slim` |
| `docker/agent-frontend/README.md` | Base-image reference updated to `node:25.2.1-slim` |
| `docs/aspire/aspire-setup-guide.md` | Frontend documented as containerized under Aspire; Node prerequisite note updated |
| `package.json`, `package-lock.json` (repository root) | Removed stray non-application manifest and lockfile left by an earlier attempt |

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

*Last Updated: December 3, 2026*
