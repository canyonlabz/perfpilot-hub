# 🧩 Agent Skills

How PerfPilot agents load procedures on demand.

Each specialist keeps a short `INSTRUCTIONS.md` for identity and guardrails. Longer procedures live in skills next to that agent. The model sees a catalog of skill names and descriptions on every turn, and calls `load_skill` when the request matches one.

Official AG2 reference: [Skills](https://docs.ag2.ai/docs/user-guide/skills/). PerfPilot uses AG2 1.3.2.

---

## 📁 Where a skill lives

```text
agent-framework/backend/agents/<agent-name>/.agents/skills/<skill-name>/
├── SKILL.md
└── references/          # optional, read with read_skill_resource
```

`SKILL.md` starts with YAML frontmatter. `name` matches the folder name. `description` says when to load the skill, in 1,024 characters or fewer.

Skills do not ship runnable scripts. The agent follows the markdown and calls the MCP tools it already has.

The notifications agent has no skills. Its adapters are not wired yet.

---

## ⚡ What happens at runtime

1. `create_agent` attaches a `SkillPlugin` when `.agents/skills/` exists, using that agent's absolute folder.
2. The plugin injects an `<available_skills>` catalog into the prompt.
3. The model calls `load_skill(name)` and receives the skill body.
4. A `skill_loaded` log records the agent name, the skill name, and `skill.loaded` (`true` or `false`). The skill text is not logged.

`skill.loaded` means the file was returned. It does not mean the procedure finished successfully.

---

## 🧭 Orchestrator

| Skill | When it loads |
| --- | --- |
| `route-test-pipeline` | The request continues past a single test start: wait, extract, Datadog, analysis, report, publish, compare runs, or build a new JMX and provision it |

A one-step "start this test id" stays in the orchestrator instructions. The orchestrator delegates. It does not call MCP tools.

---

## 🧪 Execution agent

| Skill | When it loads |
| --- | --- |
| `post-test-results` | Collecting or reviewing a finished run: before `extract_test_run_artifacts`, including when the same request also started the test and waited |
| `inspect-run-artifacts` | Read-only: list (`find_files`) or read (`read_file`) files within this run's `artifacts/<test_run_id>/` folder (intent-based turns only) |

The skill returns one review: verdict, key numbers, log findings, collection gaps, links, and a hand-off to analysis. It does not judge SLAs.

When the user asks to show a saved run, the Execution Agent uses `perfviz_show_test_run_dashboard` if that tool is in its catalog. That dashboard path lives in the agent instructions, not in a separate skill.

---

## 📈 Monitoring agent

| Skill | When it loads |
| --- | --- |
| `collect-datadog-metrics` | Collecting Datadog host metrics, Kubernetes metrics, APM traces, logs, or custom KPI metrics for the current run |

`start_time` and `end_time` are already in context from the execution-agent extract. The orchestrator may repeat them. The skill uses those values and does not ask the user for the times.

Custom KPI files (`kpi_metrics_*.csv`) are written only when the user names query names.

---

## 🔬 Analysis agent

| Skill | When it loads |
| --- | --- |
| `analyze-collected-results` | This agent is asked to analyze a run. That happens after the test has finished and monitoring has collected data |
| `inspect-run-artifacts` | Read-only: list (`find_files`) or read (`read_file`) files within this run's `artifacts/<test_run_id>/` folder |

The skill presents what the PerfAnalysis tools return. SLA comparison stays in those tools, using `slas.yaml` at three layers: global default, application profile, and per-API override. The agent does not collapse that into one pass/fail for the run.

`datadog/kpi_metrics_*.csv` is optional. When it is present, infrastructure analysis and bottleneck detection include the KPI phase (GC pressure, heap growth, server latency spikes, throughput divergence). When it is absent, the skill says the KPI phase did not run.

Reference: `references/analysis-inputs.md`.

---

## 📝 Reporting agent

| Skill | When it loads |
| --- | --- |
| `generate-performance-report` | Charts and the first Markdown report for one run. Does not publish |
| `revise-performance-report` | Revise an existing report, or publish after the user approves. Sections come from `report_config.yaml`, not from the user naming them |
| `compare-test-runs` | Two or more runs, side by side. Does not publish |
| `inspect-run-artifacts` | Read-only: list (`find_files`) or read (`read_file`) files within this run's `artifacts/<test_run_id>/` folder |

Publishing still waits for an explicit approval. Confluence `mode` is not asked; the MCP resolves it.

---

## 📜 Script agent

| Skill | When it loads |
| --- | --- |
| `capture-browser-flow` | A live browser journey or a test spec |
| `convert-har` | An HTTP Archive (`.har`) file |
| `convert-openapi` | A Swagger 2 or OpenAPI 3 spec |
| `publish-and-smoke` | A JMX already exists and the request includes Git publish or a local smoke test |
| `inspect-run-artifacts` | Read-only: list (`find_files`) or read (`read_file`) files within this run's `artifacts/<test_run_id>/` folder |

The script agent builds the script. When the user asks to fix a failed smoke, it calls `repair_jmeter_script`. It does not open its own PerfMemory debug session.

---

## 🔧 Script repair agent

| Skill | When it loads |
| --- | --- |
| `repair-jmeter-script` | Repairing an existing JMX that failed its smoke test |
| `inspect-run-artifacts` | Read-only: list (`find_files`) or read (`read_file`) files within this run's `artifacts/<test_run_id>/` folder |

This agent is not in the orchestrator catalog. The script agent runs it as a subagent. The repair smokes to the first failing sampler, then searches PerfMemory with that sampler, the error text, and the response code. A stored fix is applied only when it is that same failure on this application. One change per iteration, then another smoke.

PerfMemory is the record of past issues and the fixes that cleared them, so this agent can look them up instead of inventing every change.

The round cap is config-driven via `max_tool_rounds` in the agent's config; when it is reached, the loop is force-stopped. There is no fixed iteration count in the skill.

---

## 🗂️ Reading run artifacts (read-only)

The execution, script, script-repair, analysis, and reporting agents can inspect
the current run's artifact folder through the `inspect-run-artifacts` skill,
which exposes AG2's `FilesystemToolkit` in **read-only** mode: `find_files` to
list and `read_file` to read, scoped to `artifacts/<test_run_id>/`. For the
execution-agent this applies to its intent-based delegation only; its composite
start/wait/extract dispatch does not build an LLM agent and gets no tools.

Each agent's copy of the skill is tailored to that agent's focus area — it
points only at the subfolders that agent works with (the script and
script-repair agents stay within `jmeter/`; the execution-agent at
`blazemeter/` and the `analysis/` log analysis it writes; the analysis-agent
spans the upstream `jmeter/`, `blazemeter/`, and `datadog/` plus its own
`analysis/`; the reporting-agent at `analysis/`, `charts/`, `reports/`, and the
BlazeMeter aggregate). The two tools are identical across agents; only the
guidance differs.

The framework attaches those two tools per task (`services/filesystem_tools.py`,
called from the specialist runner and the script-repair subagent build), scoped
to the run's own folder. The toolkit's path-traversal guard blocks any path that
escapes it, so one run cannot read another's files. Writes, edits, and
processing still go through the MCP tools.

The tools are attached only when the run's folder already exists — the framework
never creates it and never mints an id here. A brand-new script-creation turn
may therefore not have them yet; agents operating on an existing run (reporting,
analysis, repair of a prior run) do. When no `test_run_id` is in scope, no tools
are attached.

## ➕ Adding a skill

1. Create `agents/<agent>/.agents/skills/<skill-name>/SKILL.md`.
2. Set `name` to the folder name and write a `description` that says when to load it.
3. Put the procedure in the body. Put long file lists in `references/`.
4. Point at the skill from that agent's `INSTRUCTIONS.md`.
5. Do not add a `scripts/` directory.

The next agent build picks the skill up. No registry edit is required.
