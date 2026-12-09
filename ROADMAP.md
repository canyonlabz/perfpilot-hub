# 🛣️ PerfPilot — Roadmap

> PerfPilot is an AG2 multi-agent performance-testing platform: an Orchestrator
> delegates to specialist agents, which drive a suite of MCP servers across the
> performance-testing lifecycle. This document captures where the platform is
> today and the planned phases ahead. Each phase is an independent feature
> branch and builds on the AG2 1.3.2 + AG-UI 1.0 foundation already in place.

---

## 📍 Current State

### 🤖 Agents

- **AG2 Orchestrator + specialist agents** — native `ag2.Agent` instances on
  AG2 1.3.2. The Orchestrator delegates to the Script, Execution, Monitoring,
  Analysis, Reporting, and Notifications specialists and tracks their tasks.
- **Two entry surfaces:** a **Web UI** built on AG-UI 1.0 / CopilotKit, and an
  **A2A server** (custom implementation, targeting A2A v1.0.0) for
  agent-to-agent integrations. These are kept as separate entry points.
- **Persistent agent context:** the chat transcript lives in
  `conversation_messages`, and non-transient native AG2 events are persisted to
  `agent_stream_events` (durable event history), keyed per conversation.

### 🔌 MCP suite (FastMCP v3.4.x)

- **10 first-party MCP servers** across the lifecycle: JMeter, BlazeMeter,
  Datadog, PerfAnalysis, PerfReport, Confluence, PerfMemory, GitHub, MS Teams,
  SharePoint.
- **PerfPilot Hub (Gateway MCP)** composes **8** of them behind a single
  endpoint via FastMCP `create_proxy()`: JMeter, BlazeMeter, Datadog,
  PerfAnalysis, PerfReport, Confluence, PerfMemory, GitHub.
- **Outside the gateway:** MS Teams and SharePoint run standalone (they require
  browser-based authentication), and **Playwright MCP** — Microsoft's
  `playwright-mcp` — is an external, **stateful** browser-automation server the
  Script Agent connects to directly (a persistent `browser_*` session) to
  capture live browser traffic for JMeter script generation.
- **Transport:** stdio when run locally (e.g., Cursor or Claude as the MCP
  client); HTTP under Aspire/Docker, where the gateway proxies each first-party
  server's HTTP endpoint.

### 📂 Data flow & contracts

- Specialists exchange results as **structured CSV, JSON, and Markdown
  artifacts** under `artifacts/<test_run_id>/`, passed from one MCP to the next
  across the pipeline (script → execution → monitoring → analysis → reporting →
  publishing).
- Together with the persistent agent context above, this replaces the earlier
  "the agent is the only glue" model: there are now explicit, inspectable
  artifact contracts plus durable conversation and event state.

### 🐳 Deployment

- Containerized with **Docker** and orchestrated locally via **.NET Aspire**
  (AppHost), with per-component images, environment-driven secrets, and health
  checks.

---

## ✅ Phase 1 — CopilotKit / React frontend upgrade (Completed)

**Goal:** Bring the Web UI fully onto the AG-UI 1.0 contract by upgrading
**CopilotKit to the 1.x line** and **`@ag-ui/client` to 1.0.x** (from CopilotKit
1.60 / `@ag-ui/client` 0.0.57).

**Status:** ✅ **Completed** on `upgrade/copilotkit-1.88.0-agui-1.0.2` —
CopilotKit pinned to `1.88.0` (single transitive `@ag-ui/client 1.0.2`), the
frontend containerized under Aspire, and the Streaming Orchestrator UX
delivered: the Orchestrator waits for the specialist and reports a single
human-readable summary in the chat instead of a "check back later" reply.
ADO/JIRA project binding and a read-only Project Details page were carried
forward to a follow-on Web-UI enhancements branch.

**Scope:**

- ✅ Migrate the chat surface, runtime endpoint, and agent wiring to the new
  CopilotKit APIs, then rebuild the frontend image.
- ✅ **Streaming Orchestrator UX** — surface specialist progress/results in the
  chat instead of a single "check back later" reply.
- ➡️ **ADO / JIRA project binding** in Settings → Projects — carried forward to
  a follow-on Web-UI enhancements branch.

---

## 🧠 Phase 2 — AG2 feature expansion (Subagents + Skills)

**Goal:** Adopt AG2 capabilities the platform does not yet use, starting with
**Skills for Agents**.

**Planned:**

- **Agent Skills** — give each specialist task-specific guidance via AG2 Skills.
- **Multimodality** — agents process images, audio, video, and documents
  alongside text.
- **Image generation** — agents create performance charts on demand.
- **Decision models** — integrate decision engines (e.g., Jev, OpenAI's
  Decisions API).
- **Built-in tools** — code execution, web search, file search, bash, and more.
- **Voice** — speech-to-text and text-to-speech.

See the [AG2 motivation guide](https://docs.ag2.ai/docs/user-guide/motivation/).

---

## 🗄️ Phase 3 — FastMCP v3 → v4 upgrade

**Goal:** Upgrade the MCP suite and the gateway from FastMCP v3.4.x to **v4**.

**Planned:**

- **FastMCP v4 Skills.**
- **Storage backend + caching** of MCP tools.
- **Built-in authentication + authorization.**
- **"Apps"** — interactive tools rendered directly into the Web UI, the biggest
  change for the user experience.

See the [FastMCP documentation](https://gofastmcp.com/docs/getting-started/welcome).

---

## 🔗 Phase 4 — Official A2A protocol SDK

**Goal:** Replace the custom A2A server with the **official A2A Python SDK**
(AG2-native `ag2.a2a` over the [`a2a-python`](https://github.com/a2aproject/a2a-python)
SDK), retiring the homegrown implementation while preserving PerfPilot's
message/artifact contracts, per-user isolation, and resume/HITL behavior.

---

## 🔭 Exploration & longer-term

- **🐝 SwarmChat — "Slack for Agents."** Investigate a shared, chat-style
  workspace where PerfPilot's agents collaborate and are observable in real
  time. Reference: [SwarmChat](https://github.com/Pranjal2041/swarmchat).
- **📈 Official OpenTelemetry SDK.** Logging today is OTEL-*shaped* (structlog)
  but not the official SDK. Adopt the OpenTelemetry SDK so logs, traces, and
  metrics export to any OTel-compatible APM — Datadog, New Relic, and others.

---

## 📈 Phase Summary

```text
Now      →  AG2 Orchestrator + specialists · AG-UI Web UI + custom A2A ·
            10 first-party MCP servers (8 behind the PerfPilot Hub gateway) + Playwright MCP · FastMCP v3.4.x ·
            structured artifact contracts + durable agent context · Docker + Aspire
Phase 1  →  ✅ CopilotKit 1.x / @ag-ui/client 1.0.x · streaming chat  (ADO/JIRA binding carried forward)
Phase 2  →  🧠 AG2 Skills, multimodality, image generation, decision models, built-in tools, voice
Phase 3  →  🗄️ FastMCP v4 — Skills, storage/caching, built-in auth, in-UI "Apps"
Phase 4  →  🔗 Official A2A Python SDK (retire the custom A2A server)
Future   →  🐝 SwarmChat · 📈 official OpenTelemetry SDK
```

Each phase ships on its own feature branch and depends on the AG2 1.3.2 +
AG-UI 1.0 foundation landing first.

---

## 📚 References

- 🤖 [AG2 — motivation & user guide](https://docs.ag2.ai/docs/user-guide/motivation/)
- 🔌 [FastMCP — getting started](https://gofastmcp.com/docs/getting-started/welcome)
- 🔗 [A2A Python SDK (`a2a-python`)](https://github.com/a2aproject/a2a-python)
- 🐝 [SwarmChat](https://github.com/Pranjal2041/swarmchat)
