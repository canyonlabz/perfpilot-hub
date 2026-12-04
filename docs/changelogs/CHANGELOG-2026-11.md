# 📋 PerfPilot-Hub — Changelog (November 2026)

This document summarizes the enhancements added to PerfPilot-Hub during November 2026.

---

## 📑 Table of Contents

- [🗂️ 0. Project catalog schema](#0-project-catalog-schema)
- [🔧 1. Caller identity snapshot/restore](#1-caller-identity-snapshotrestore)
- [🛠️ 2. Execution-agent delegation and MCP dispatch](#2-execution-agent-delegation-and-mcp-dispatch)
- [📊 3. Structured task results injection](#3-structured-task-results-injection)
- [🔌 4. Execution-agent gateway MCP tool registration](#4-execution-agent-gateway-mcp-tool-registration)
- [📝 5. Specialist agent instructions accuracy](#5-specialist-agent-instructions-accuracy)
- [🤖 8. AG2 1.3.2 and AG-UI 1.0](#8-ag2-132-and-ag-ui-10)
- [🔑 9. LLM provider config hygiene](#9-llm-provider-config-hygiene)
- [🐛 10. AG2 1.3.2 tool run-context leak into MCP calls](#10-ag2-132-tool-run-context-leak-into-mcp-calls)
- [🐛 11. AG-UI history replay of concatenated tool arguments](#11-ag-ui-history-replay-of-concatenated-tool-arguments)
- [✨ 6. Files created](#6-files-created)
- [🔧 7. Files modified](#7-files-modified)
- [📚 Previous Changelogs](#previous-changelogs)

---

## 🗂️ 0. Project catalog schema

**Branch:** `feature/backend-environments-yaml-schema-update`

`environments.example.yaml` is now project-centric. Each project can
declare `load_testing`, `project_management`, and `documentation`
blocks with a `provider`, plus environments and an optional certificate
profile. The file holds topology only.

`services/resolvers/project_catalog.py` loads that file (or the example
fallback) and builds one context dict for A2A metadata and the Web UI
active project. Delegation stamps the dict onto specialist payloads.
The previous flat `services/env_resolver.py` is removed.

---

## 🔧 1. Caller identity snapshot/restore

**Branch:** `fix/agent-delegation-and-caller-identity`

The module-level `_caller_identity` dict in `agents/orchestrator/agent.py`
carries per-request identity (user_id, thread_id, session_id, etc.) across
AG2's thread isolation boundary. When the Web UI's inline-drain mechanism
starts a delegated specialist task in the same turn, the child task's
`_clear_web_ui_caller()` wiped the dict — killing subsequent delegations
in the same orchestrator turn.

**Fix:** replaced wipe-on-exit with snapshot/restore semantics.

- Added `snapshot_caller_identity()` — returns a shallow copy of the
  current `_caller_identity` dict before entering a child context.
- Added `restore_caller_identity(snapshot)` — restores the dict from a
  prior snapshot on exit instead of wiping all fields.
- Renamed `_clear_web_ui_caller()` to `_restore_caller_snapshot(snapshot)`
  in `specialist_agents.py` — restores the snapshot instead of clearing.
- Rewrote `_restore_web_ui_caller()` to return
  `tuple[bool, dict | None]` — captures the snapshot and skips restore
  when a live `session_id` is already present (inline-drain scenario).
- Both call sites updated: `_run_execution_agent` finally block and
  `_run_mcp_specialist_agent` finally block.

---

## 🛠️ 2. Execution-agent delegation and MCP dispatch

**Branch:** `fix/agent-delegation-and-caller-identity`

Three related sub-fixes address the execution-agent's MCP tool handling:

### 2a. Prompt corrections

The orchestrator's INSTRUCTIONS.md §9.6 listed 14 MCP tool names with
incomplete parameter schemas. The orchestrator has no access to MCP tools
and cannot validate arguments — that is the specialist's job via FastMCP
v3.x docstring-derived schemas.

- **Orchestrator INSTRUCTIONS.md:** Removed the MCP pass-through table
  (§9.6). Replaced with intent-based delegation guidance. Added §11
  item 3: "Do not name MCP tools or set MCP tool arguments when
  delegating to the execution-agent." Updated §2 table row.
- **Execution-agent INSTRUCTIONS.md:** Added §5.1 documenting
  intent-based payloads (no `tool` field). Three-point guidance:
  inspect FastMCP catalog, prefer composites, use individual
  `blazemeter_*` tools only for specific operations.

### 2b. Dispatcher rewrite

The MCP pass-through branch in `_run_execution_agent` bypassed the
execution-agent's LLM, forwarding args verbatim via
`call_mcp_tool_passthrough`. The orchestrator (with no MCP schemas)
became the only reasoning agent — schema mismatches caused Pydantic
validation errors that wasted retry budget.

- Replaced the MCP pass-through block with routing to
  `_run_mcp_specialist_agent()` — the execution-agent's LLM now
  validates args against live FastMCP schemas.
- Three-way routing: **composite tools** (direct Python dispatch),
  **intent-based** (no `tool` field → LLM dispatch),
  **MCP tool names** (`blazemeter_*`/`jmeter_*` → LLM dispatch).
- Removed unused `call_mcp_tool_passthrough` and
  `passthrough_process_session_artifacts` imports.

### 2c. Retry policy fix

`call_mcp_tool_passthrough` retried all exceptions 3 times including
deterministic Pydantic validation errors, wasting 10+ seconds per bad
call.

- Added `_is_validation_error(exc)` helper — detects `validation error`,
  `unexpected_keyword_argument`, `missing_argument`, and
  `missing required argument` markers (case-insensitive).
- Both `call_mcp_tool_passthrough` and
  `call_mcp_tool_passthrough_for_specialist` now short-circuit on
  validation errors: return immediately on attempt 1 with
  `error.type = "ValidationError"`. Transient errors still retry.

---

## 📊 3. Structured task results injection

**Branch:** `fix/agent-delegation-and-caller-identity`

Two gaps prevented structured data from prior tasks being available in
subsequent conversation turns:

1. `_build_completion_summary` only extracted `reply_text` / `summary` /
   `message` — execution-agent pass-through results (which carry data in
   `tool_result` but no `reply_text`) produced a bare "completed
   successfully" message.
2. `agui_server.py` only injected `known_test_run_ids` — structured
   fields like `sessions_id`, artifact paths, and public URLs were lost
   between turns.

**Fix:**

- **New helper:** `services/helpers/task_result_fields.py` — whitelisted
  key-field extractor. Maps 10 tool names to their safe-to-surface
  fields. Unknown tools get fallback extraction (`status`, `ok`).
  Normalizes `sessionsId` → `sessions_id`. Excludes `None` values and
  non-dict inputs.
- **Completion summary enrichment** (`task_executor.py`): when no
  `reply_text`/`summary`/`message` is present and the result contains a
  `tool_result` dict, extracts whitelisted key fields and formats them
  as JSON in the conversation thread.
- **Known-task-results injection** (`agui_server.py`): added
  `MAX_TASK_RESULTS_INJECTION = 20` module-level constant. After the
  existing secrets hint injection, queries terminal tasks for the
  thread, extracts key fields, and injects a
  `SystemMessage(id="webui-known-task-results")` so the orchestrator
  LLM sees prior outcomes on subsequent turns.

---

## 🔌 4. Execution-agent gateway MCP tool registration

**Branch:** `fix/specialist-agent-instructions`

The execution-agent's `build_execution_agent()` factory only registered the
4 composite agent tools (`start_performance_test`, `wait_for_completion`,
`extract_test_run_artifacts`, `provision_performance_test`) on the agent's
LLM catalog. It never called `register_mcp_tools_on_agent()` to register
the full `blazemeter_*` and `jmeter_*` MCP tool catalog from the gateway.
When the orchestrator delegated intent-based requests (e.g., "list
BlazeMeter workspaces"), the execution-agent's LLM had no matching tool
and honestly replied `OutOfScope`.

**Pre-existing defect.** Not caused by the BUG-011 fixes — the gap
predates both the delegation fix branch and the OSS port.

**Fix:** Mirrored the script-agent's `_register_gateway_tools()` pattern.

- Added `GATEWAY_MCP_NAMESPACES = ["blazemeter", "jmeter"]` module
  constant in `agents/execution-agent/agent.py`.
- Added `_register_gateway_tools(agent) -> int` helper that calls
  `services.mcp_tool_registry.register_mcp_tools_on_agent()` with the
  namespace allowlist. Handles both the `asyncio.run` path and the
  `ThreadPoolExecutor` path (for Web UI where an event loop is already
  running).
- `build_execution_agent()` now calls `_register_gateway_tools(agent)`
  after `_register_tools(agent)` and logs the registered count.
- Smoke-test verified: 37 gateway MCP tools registered, execution-agent
  LLM selected `blazemeter_get_workspaces` from its live catalog and
  returned workspace data successfully.

---

## 📝 5. Specialist agent instructions accuracy

**Branch:** `fix/specialist-agent-instructions`

Audited all 7 specialist agent INSTRUCTIONS.md files. The execution-agent's
instructions were too restrictive — §3 titled "The four agent tools
available to you" caused the LLM to believe it only had 4 tools,
overshadowing the intent-based delegation added in §5.1.

- **Execution-agent INSTRUCTIONS.md:**
  - Added §2 "MCP tools — runtime discovery" subsection describing the
    `blazemeter_*` and `jmeter_*` namespaces in general capability
    terms (not hardcoded tool names).
  - Added §2 "How to use your tools" three-point guidance matching
    the pattern used by all other specialists.
  - Renamed §3 from "The four agent tools available to you" to "Your
    four composite agent tools" — clarifies these are pipeline wrappers,
    not the exhaustive tool set.
  - Reworded §5.1 point 3 from restrictive ("Only call individual...")
    to permissive ("Individual `blazemeter_*` MCP tools are fully
    available...").
- **Orchestrator INSTRUCTIONS.md:**
  - §5 Step 2: Expanded execution-agent routing to include BlazeMeter
    resource discovery and management operations.
- **Execution-agent config.example.yaml:**
  - Updated §2 comment to list all 18 non-deprecated `blazemeter_*`
    tools organized into four categories (Discovery, Execution,
    Provisioning, Shared folder management).
- **Other specialists (reporting, script, analysis, monitoring,
  notifications):** Audited — no issues found.

---

## 🤖 8. AG2 1.3.2 and AG-UI 1.0

**Branch:** `upgrade/ag2-1.3.2-agui-1.0.0`

Agent turns now run on AG2 1.3.2 and AG-UI 1.0. Specialists and the
orchestrator are native `ag2.Agent` instances. Each factory loads its own
`INSTRUCTIONS.md` through `load_agent_definition()` and builds the agent
with `create_agent` and the shared harness. The harness supplies the round
cap, repeat throttle, context budget, and per-tool approval gate.

`/copilotkit` imports `AGUIStream` from `ag2.ag_ui` and builds a fresh
orchestrator for each request, then closes it when the response finishes.
Earlier thread rows are still loaded from `conversation_messages`. Durable
native event history is not part of this change.

The Classic multi-turn tool loop (`services/helpers/tool_loop.py`) and the
`autogen` package import are removed. Delegation tools use
`Annotated[T, Field(description=...)]` so the installed tool decorator can
read their parameter descriptions.

`agent-framework/backend/requirements.txt` and `pyproject.toml` pin
`ag2[ag-ui,openai,anthropic,ollama]==1.3.2` and `ag-ui-protocol==1.0.0`.
`docker/agent-backend/requirements.txt` mirrors those pins
(`ag2[ag-ui,openai,anthropic,ollama]==1.3.2`, `ag-ui-protocol==1.0.0`,
`openai>=3.45.0,<4`).

---

## 🔑 9. LLM provider config hygiene

**Branch:** `upgrade/ag2-1.3.2-agui-1.0.0`

Follow-on cleanup to the AG2/AG-UI upgrade (§8), tightening how the agent LLM
model and provider credentials are configured. Two breaking changes are flagged
below.

### 9a. Single generic `llm_model` key (BREAKING)

The four provider-specific model keys (`openai_model`, `azure_deployment`,
`ollama_model`, `anthropic_model`) are replaced by one generic `llm_model` in
the agent `llm_provider` YAML block (for `azure_openai` this is the deployment
name). Resolution is centralized in `services/llm_provider.py`:
`_resolve_llm_model()` picks `llm_model` → the provider-scoped env var
(`OPENAI_MODEL` / `AZURE_OPENAI_DEPLOYMENT` / `OLLAMA_MODEL` / `ANTHROPIC_MODEL`,
used only as a fallback) → the per-provider default in a new `DEFAULT_MODELS`
map. The per-vendor adapters now read only `llm_model`.

- **Breaking:** a legacy provider-specific model key now raises `ValueError`
  naming `llm_model` — this also turns the old silent "wrong key for the
  provider" mismatch into a loud failure. Operators update their config YAML.
- All committed example YAMLs (`config/agents.example.yaml` and the 7
  `agents/*/config.example.yaml`) use `llm_model`, with a new commented
  Anthropic example added to the global file.
- `test_llm_provider_config.py` migrated to `llm_model` and extended with
  hard-cut, env-fallback, precedence, and per-provider default coverage.

### 9b. Example/doc accuracy nits

- Corrected stale loader-path references (`utils/llm_provider.py` →
  `services/llm_provider.py`; `utils/base_agent.py` → `core/base_agent.py`) in
  `core/base_agent.py` and several `config.example.yaml` headers.
- `config/agents.example.yaml` provider list now includes `anthropic`.
- Fixed the orchestrator `config.example.yaml` example that paired
  `provider: openai` with an unparseable `azure_deployment:gpt-5-mini`.

### 9c. Docker Anthropic chat configuration

- `docker/agent-backend/.env.example` + README and the full-stack
  `docker/.env.example` now document the Anthropic chat provider
  (`ANTHROPIC_API_KEY` / `ANTHROPIC_MODEL` / `ANTHROPIC_BASE_URL` /
  `ANTHROPIC_MAX_TOKENS`) and list `anthropic` in the provider options. The
  `*_MODEL` / `*_DEPLOYMENT` env vars are documented as fallbacks for the YAML
  `llm_model`; the API keys are the per-provider secrets shared across enabled
  providers.

### 9d. Azure embedding env var renamed (BREAKING)

PerfMemory's Azure embedding deployment env var is renamed from
`AZURE_OPENAI_DEPLOYMENT` to `AZURE_OPENAI_EMBEDDING_MODEL`, matching the
`OPENAI_EMBEDDING_MODEL` / `OLLAMA_EMBEDDING_MODEL` convention and removing its
collision with the agent chat deployment (`AZURE_OPENAI_DEPLOYMENT`) in the
shared `docker/.env.example`.

- **Breaking (Azure embeddings only):** `perfmemory-mcp/utils/config.py` reads
  only the new var; operators using `EMBEDDING_PROVIDER=azure_openai` update
  their env. OpenAI (the default) and Ollama embedding setups are unaffected.

### 9e. Anthropic max-output default set to 16384

`DEFAULT_ANTHROPIC_MAX_TOKENS` and the `ANTHROPIC_MAX_TOKENS` examples are set to
`16384` (up from the original `4096`). `max_tokens` is a per-request **output
cap**, not the model's output ceiling: the Anthropic Python SDK rejects a
non-streaming request whose `max_tokens` exceeds its non-streaming safety limit
(~21,333 tokens) with "Streaming is required for operations that may take longer
than 10 minutes." An interim default of `128000` (the model's output ceiling)
tripped that guard and broke every non-streaming Anthropic call — the Web-UI
Orchestrator and any Anthropic-configured specialist. `16384` stays safely under
the limit while remaining ample for chat/agent replies; operators needing larger
outputs must use streaming.

### 9f. Aspire AppHost Anthropic chat wiring

The file-based AppHost (`aspire/apphost.cs`) previously injected only
`OPENAI_API_KEY` into the `perfpilot-a2a` / `perfpilot-agui` backends, so an
Aspire-run stack could not use the Anthropic chat provider the rest of this
branch added. The AppHost now carries an **optional** `anthropic-api-key`
parameter plus matching `ANTHROPIC_API_KEY` injection lines, following the same
commented opt-in convention as the Playwright/JMeter certificate secrets so
OpenAI-only runs are unaffected (no forced interactive prompt). No
`ANTHROPIC_MAX_TOKENS` is hard-coded in the AppHost — the backend default
applies. `docs/aspire/aspire-setup-guide.md` documents the
`dotnet user-secrets set "Parameters:anthropic-api-key" ...` step under optional
secrets.

---

## 🐛 10. AG2 1.3.2 tool run-context leak into MCP calls

**Branch:** `upgrade/ag2-1.3.2-agui-1.0.0`

AG2 1.3.x injects its run context (an object holding the live, non-serializable
`ag2.stream.MemoryStream`) into every tool invocation under the reserved
`CONTEXT_OPTION_NAME` (`"__ctx__"`) keyword; a tool absorbs it via a
context-typed parameter and AG2 excludes it from the advertised schema. The
generic `**kwargs` gateway-MCP wrappers in `services/mcp_tool_registry.py`
declare no such parameter, so `__ctx__` was swept into `kwargs` and forwarded to
the FastMCP gateway, where request serialization failed with
`PydanticSerializationError: Unable to serialize unknown type:
<class 'ag2.stream.MemoryStream'>`. Every gateway tool call from a specialist
(e.g. `blazemeter_get_workspaces`) died after the retry budget.

- **Fix:** `services/mcp_client.py::prepare_mcp_call()` — the single chokepoint
  every MCP dispatch path shares — now strips the injected run context via
  `_strip_injected_run_context()` before any args reach the gateway, importing
  the reserved keyword from `ag2.utils` so it tracks the installed AG2 version.
- The agent-side AG2 run context and the server-side FastMCP request/session
  `Context` are unrelated concepts in separate processes; neither belongs on the
  MCP wire, which carries only JSON arguments matching the tool input schema.
- Provider-agnostic (not Anthropic-specific) and affects any agent that
  registers gateway MCP tools. Covered by a new hermetic regression test.

---

## 🐛 11. AG-UI history replay of concatenated tool arguments

**Branch:** `upgrade/ag2-1.3.2-agui-1.0.0`

A later Web-UI turn could die before the model was called when a prior
assistant tool call's arguments string was one JSON value followed by
more text. AG2 parses that string with `json.loads` while rebuilding the
next request, and `Extra data` became a `RUN_ERROR`. The observed shape
is an empty object concatenated with the real argument object.

- **Fix:** `services/helpers/replayed_tool_arguments.py` rewrites those
  strings on the CopilotKit request before dispatch. A valid JSON object
  is left unchanged. An empty object followed by a real object keeps the
  real object. Anything that still does not parse as one object becomes
  `{}` so the turn can continue. The log records the tool name and the
  repair reason, not the argument text.

---

## ✨ 6. Files created

| File | Purpose |
|------|---------|
| `agent-framework/backend/services/helpers/task_result_fields.py` | Whitelisted key-field extractor for task results |
| `agent-framework/backend/services/resolvers/project_catalog.py` | Project and capability resolver for environments.yaml |
| `tests/agent_framework/services/test_project_catalog.py` | Catalog, alias, and context-dict tests |
| `tests/agent_framework/services/test_caller_identity_lifecycle.py` | 10 regression tests for snapshot/restore caller identity |
| `tests/agent_framework/services/test_mcp_passthrough_retry_policy.py` | 12 tests for validation error short-circuit and transient retry |
| `tests/agent_framework/services/test_execution_agent_dispatch.py` | 8 tests for three-way dispatch routing |
| `tests/agent_framework/services/test_task_result_fields.py` | 16 tests for whitelisted key-field extraction |
| `tests/agent_framework/services/test_completion_summary_enrichment.py` | 7 tests for completion summary enrichment |
| `tests/agent_framework/agents/test_execution_agent_gateway_registration.py` | 3 tests for gateway MCP tool registration |
| `tests/agent_framework/services/test_mcp_client_context_strip.py` | 4 regression tests: AG2 `__ctx__` run context stripped before MCP dispatch |

## 🔧 7. Files modified

| File | Changes |
|------|---------|
| `agent-framework/backend/agents/orchestrator/agent.py` | Added `snapshot_caller_identity()` and `restore_caller_identity()` helpers |
| `agent-framework/backend/services/specialist_agents.py` | Snapshot/restore in `_restore_web_ui_caller`; replaced MCP pass-through with LLM dispatch; removed unused pass-through imports |
| `agent-framework/backend/services/helpers/mcp_passthrough.py` | Added `_is_validation_error()` guard; validation errors return on attempt 1 |
| `agent-framework/backend/services/task_executor.py` | `_build_completion_summary` enriched with key-field extraction for execution-agent results |
| `agent-framework/backend/agui_server.py` | `MAX_TASK_RESULTS_INJECTION = 20` constant; known-task-results system hint injection |
| `agent-framework/backend/agents/orchestrator/INSTRUCTIONS.md` | Removed MCP pass-through table (§9.6); added intent-based delegation; §5 Step 2 expanded for BlazeMeter discovery; §11 item 3 prohibition |
| `agent-framework/backend/agents/execution-agent/INSTRUCTIONS.md` | Added §2 MCP tools runtime discovery + "How to use your tools"; renamed §3 to "composite agent tools"; rewrote §5.1 point 3 as permissive |
| `agent-framework/backend/agents/execution-agent/agent.py` | Added `GATEWAY_MCP_NAMESPACES` constant and `_register_gateway_tools()` helper; `build_execution_agent()` registers gateway MCP tools |
| `agent-framework/backend/agents/execution-agent/config.example.yaml` | Updated §2 comment with full 18-tool non-deprecated `blazemeter_*` catalog |
| `agent-framework/backend/services/llm_provider.py` | `_resolve_llm_model()` + `DEFAULT_MODELS` / `PROVIDER_MODEL_ENV` maps; legacy model keys raise; `DEFAULT_ANTHROPIC_MAX_TOKENS` set to 16384 (under the SDK non-streaming limit) |
| `agent-framework/backend/services/model_adapters/{openai,ollama,anthropic}.py` | Read the single `llm_model` key |
| `agent-framework/backend/core/base_agent.py` | Corrected stale `utils/llm_provider.py` loader-path docstring |
| `agent-framework/backend/config/agents.example.yaml` + `agents/*/config.example.yaml` | `llm_model` key; provider list / loader-path nits; orchestrator example fix |
| `agent-framework/backend/.env.example` | `llm_model` fallback note; `ANTHROPIC_MAX_TOKENS=16384` |
| `docker/agent-backend/.env.example` + `README.md` | Anthropic chat provider rows; `llm_model` fallback note |
| `docker/.env.example` | Anthropic chat section; Azure embedding/chat collision removed; `ANTHROPIC_MAX_TOKENS=16384` |
| `mcp-perf-suite/perfmemory-mcp/utils/config.py` + `services/embeddings.py` | `AZURE_OPENAI_DEPLOYMENT` → `AZURE_OPENAI_EMBEDDING_MODEL` (embeddings) |
| `mcp-perf-suite/perfmemory-mcp/.env.example` + `README.md`, `docker/perfmemory-mcp/.env.example` + `README.md` | Azure embedding env var rename |
| `tests/agent_framework/services/test_llm_provider_config.py` | `llm_model` migration + hard-cut / fallback / precedence / default coverage |
| `aspire/apphost.cs` | Optional `anthropic-api-key` parameter + commented `ANTHROPIC_API_KEY` injection on `perfpilot-a2a` / `perfpilot-agui` |
| `docs/aspire/aspire-setup-guide.md` | Documented the optional `anthropic-api-key` user-secret |
| `agent-framework/backend/services/mcp_client.py` | `prepare_mcp_call()` strips AG2's injected `__ctx__` run context before gateway dispatch (`_strip_injected_run_context`) |

---

## 📚 Previous Changelogs

| Month | Link | Highlights |
|-------|------|------------|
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

*Last Updated: November 28, 2026*
