"""PerfPilot Orchestrator factory and delegation tools.

Constructs a native ``ag2.Agent`` on demand from the sibling
``INSTRUCTIONS.md``, ``agent_card.json``, and one of ``config.yaml`` /
``config.example.yaml``. Callers (the AG-UI bridge and the A2A task
executor) import ``build_orchestrator()``.

The factory wires five delegation tools:

1. ``list_available_specialists()``
2. ``delegate_to_specialist(...)``
3. ``wait_for_specialist(...)``
4. ``check_task_status(...)``
5. ``request_human_approval(...)``

Tools are module-level functions so tests can import and exercise them
without spinning up a model. ``delegate_to_specialist`` and
``check_task_status`` create and read specialist tasks in-process and
return structured results rather than raising. ``request_human_approval``
inserts a prompt and waits for a decision or timeout.

Heavy imports live inside the functions that need them so this module
stays cheap to import in tests that do not exercise the agent.

NOTE: This module deliberately does NOT use ``from __future__ import
annotations``. Native tool registration introspects live annotations
through ``fast_depends``. A bare string inside ``Annotated`` is treated
as a forward reference, so parameter descriptions use
``Annotated[T, Field(description=...)]``.
"""

import asyncio
import json
import logging
import os
from contextvars import ContextVar
from pathlib import Path
from typing import Annotated, Any, Optional
from uuid import UUID

from pydantic import Field

log = logging.getLogger(__name__)

from utils.paths import get_framework_dir

AGENT_DIR = Path(__file__).resolve().parent
AGENT_NAME = "orchestrator"
FRAMEWORK_DIR = get_framework_dir()  # agent-framework/backend/
AGENTS_ROOT = FRAMEWORK_DIR / "agents"  # agent-framework/backend/agents/

# AG-UI base URL for Web UI delegation. Resolution order:
#   1. PERFPILOT_AGUI_BASE_URL  (full URL override)
#   2. http://127.0.0.1:{AGUI_PORT}  (reads same env var agui_server.py uses)
#   3. http://127.0.0.1:8102  (hardcoded fallback)
DEFAULT_AGUI_PORT = "8102"
AGUI_BASE_URL_ENV = "PERFPILOT_AGUI_BASE_URL"
AGUI_PORT_ENV = "AGUI_PORT"

# HITL polling defaults live in `agent-framework/backend/config/hitl.yaml`
# and are resolved at call time via `services.hitl_gates.get_default_*()`.
# `request_human_approval` accepts optional per-call overrides — when the
# caller omits them, the framework-wide values from hitl.yaml apply.

# ── ContextVars (A2A task-executor path only) ──
# AG2 runs tool functions in an isolated thread, so ContextVars set in
# the AG-UI handler do NOT propagate into tool execution. Specialist
# delegation therefore uses standalone DB connections
# (`_standalone_create_task` / `_standalone_get_task`) rather than the
# shared pool. These ContextVars remain for the A2A task_executor path,
# which invokes the orchestrator in the same thread where the vars are set.
agent_user_id_var: ContextVar[Optional[str]] = ContextVar("perfpilot_agent_user_id", default=None)
agent_thread_id_var: ContextVar[Optional[str]] = ContextVar("perfpilot_agent_thread_id", default=None)
agent_external_session_id_var: ContextVar[Optional[str]] = ContextVar(
    "perfpilot_agent_external_session_id", default=None
)
agent_request_source_var: ContextVar[Optional[str]] = ContextVar(
    "perfpilot_agent_request_source", default=None
)
agent_session_id_var: ContextVar[Optional[str]] = ContextVar(
    "perfpilot_agent_session_id", default=None
)
agent_task_id_var: ContextVar[Optional[str]] = ContextVar(
    "perfpilot_agent_task_id", default=None
)
# NOTE: agent_task_id_var is a *convenience layer* for propagating the
# orchestrator's task_id within a single async call stack (route -> executor
# -> tool loop -> delegate_to_specialist). The DB parent_task_id column is
# the canonical source of truth for parent-child relationships. ContextVars
# are fragile across thread pools and different async executors. If this value 
# is ever missing or stale, the child task is still created, just without SSE proxying.

agent_spec_file_var: ContextVar[Optional[str]] = ContextVar(
    "agent_test_spec_file", default=None
)
# NOTE: agent_spec_file_var propagates the path to a normalized test spec
# file saved during orchestrator processing. When set, delegate_to_specialist
# auto-injects the path into the child task's payload so the Script Agent
# can use it directly for browser automation.

agent_test_run_id_var: ContextVar[Optional[str]] = ContextVar(
    "agent_test_run_id", default=None
)
agent_project_context_var: ContextVar[Optional[dict]] = ContextVar(
    "agent_project_context", default=None
)
# NOTE: agent_test_run_id_var propagates the framework-resolved (or minted)
# test_run_id so delegate_to_specialist auto-injects it into child tasks.
# Prefer a caller-supplied ID (metadata / payload / tool arg); mint only
# when the delegated work needs an ID and none was provided.

# ── Per-request identity for HTTP header construction ──
# AG2's thread isolation means tools can't read ContextVars.
# The AG-UI handler sets these before dispatch so that
# _agent_outbound_headers() can build the correct HTTP headers
# for calls to /api/delegate and /api/tasks/{id}.
# Only identity values -- no event loops, no DB connections.
# ``test_run_id`` is set at AG-UI / A2A ingress via
# ``ensure_test_run_id_for_inbound`` so delegate_to_specialist prefers the
# framework-resolved ID over any LLM-invented tool argument.
_caller_identity: dict[str, Any] = {
    "user_id": None,
    "thread_id": None,
    "session_id": None,
    "task_id": None,
    "test_run_id": None,
    # Distinct test_run_ids previously minted or persisted on the current
    # conversation thread (newest-first). Set at Web-UI ingress by
    # ``set_known_test_run_ids`` and consumed by ``delegate_to_specialist``
    # for comparison-report intents so specialists see the full candidate
    # list. Empty list = no prior candidates / not populated.
    "known_test_run_ids": [],
    # Inbound surface. ``web_ui`` enables JWT mint and BYOT preflight.
    # A2A leaves this unset so MCP hops stay env-var credentials.
    "surface": None,
    # Composite environments.yaml context for the active project.
    # Stamped onto specialist payloads by delegate_to_specialist.
    "project_context": None,
    # A2A method for this turn: "send", "streaming", or None (AG-UI waits).
    # "send" makes wait_for_specialist return without polling.
    "request_mode": None,
}

# Strong references to background tasks so they aren't garbage collected
# before completion. Standard Python pattern for fire-and-forget tasks.
_background_tasks: set[asyncio.Task] = set()

# Task IDs queued for background execution. The tool function appends here
# (inside AG2's context), and agui_server drains after dispatch completes
# (in normal FastAPI context where asyncio.create_task works reliably).
_pending_executions: list[UUID] = []


def drain_pending_executions() -> list[UUID]:
    """Pop all queued specialist task IDs.

    Called when a delegation result is published, again after the turn,
    and by the AG-UI stream after each chunk. The caller starts those
    tasks so a later status check sees them running.
    """
    result = list(_pending_executions)
    _pending_executions.clear()
    return result


def set_caller_identity(
    user_id: Optional[str],
    thread_id: Optional[str],
    session_id: Optional[str],
    *,
    task_id: Optional[str] = None,
    test_run_id: Optional[str] = None,
) -> None:
    _caller_identity["user_id"] = user_id
    _caller_identity["thread_id"] = thread_id
    _caller_identity["session_id"] = session_id
    _caller_identity["task_id"] = task_id
    _caller_identity["test_run_id"] = test_run_id


def set_caller_surface(surface: Optional[str]) -> None:
    """Mark the inbound surface. Dedicated so ``set_caller_identity`` stays unchanged.

    ``web_ui`` enables JWT headers and BYOT binding preflight. A2A never
    calls this, so those hops keep env-var credentials.
    """
    if not surface or not isinstance(surface, str):
        _caller_identity["surface"] = None
        return
    cleaned = surface.strip()
    _caller_identity["surface"] = cleaned or None


def set_request_mode(request_mode: Optional[str]) -> None:
    """Record the A2A method for this turn.

    ``send`` makes ``wait_for_specialist`` return immediately.
    ``streaming`` and ``None`` (AG-UI) wait. Dedicated so
    ``set_caller_identity`` stays unchanged.
    """
    if not request_mode or not isinstance(request_mode, str):
        _caller_identity["request_mode"] = None
        return
    cleaned = request_mode.strip().lower()
    _caller_identity["request_mode"] = cleaned or None


def get_request_mode() -> Optional[str]:
    """Return the current turn's A2A method, or ``None`` on AG-UI."""
    mode = _caller_identity.get("request_mode")
    if isinstance(mode, str) and mode:
        return mode
    return None


def set_project_context(context: Optional[dict]) -> None:
    """Store the resolved environments.yaml context for this request.

    ``None`` or a non-dict clears the slot. The dict is copied so later
    payload stamps cannot mutate the stored context.
    """
    if not isinstance(context, dict) or not context:
        _caller_identity["project_context"] = None
        agent_project_context_var.set(None)
        return
    copied = dict(context)
    _caller_identity["project_context"] = copied
    agent_project_context_var.set(copied)


def current_project_context() -> Optional[dict]:
    """Return the request's project context, if one was resolved."""
    stored = _caller_identity.get("project_context")
    if isinstance(stored, dict) and stored:
        return stored
    stored = agent_project_context_var.get()
    if isinstance(stored, dict) and stored:
        return stored
    return None


def set_known_test_run_ids(ids: Optional[list[str]]) -> None:
    """Populate the thread's known ``test_run_id`` candidates.

    Called at Web-UI ingress after
    ``services.helpers.webui_resolve.resolve_test_run_id_for_webui``
    has prefetched the candidate list from ``task_store``. Kept as a
    dedicated setter (rather than extending ``set_caller_identity``)
    so A2A callers that don't prefetch retain their existing wiring.
    Passing ``None`` or an empty list clears the slot.

    Args:
        ids: Distinct ``test_run_id`` values from the thread's prior
            tasks (newest-first). Non-string entries are filtered.
    """
    if not ids:
        _caller_identity["known_test_run_ids"] = []
        return
    cleaned = [
        t.strip() for t in ids
        if isinstance(t, str) and t.strip()
    ]
    _caller_identity["known_test_run_ids"] = cleaned


def snapshot_caller_identity() -> dict[str, Any]:
    """Return a shallow copy of the current ``_caller_identity`` dict.

    Used by specialist executors to capture the orchestrator's live
    identity before entering a child context, so the identity can be
    restored after the child exits (stack semantics). The
    ``known_test_run_ids`` list is copied so mutations in the snapshot
    do not affect the live dict.
    """
    snap = dict(_caller_identity)
    snap["known_test_run_ids"] = list(_caller_identity.get("known_test_run_ids") or [])
    raw_context = _caller_identity.get("project_context")
    snap["project_context"] = dict(raw_context) if isinstance(raw_context, dict) else None
    return snap


def restore_caller_identity(snapshot: dict[str, Any]) -> None:
    """Restore ``_caller_identity`` from a prior ``snapshot_caller_identity`` snapshot.

    Overwrites every field in the module-level dict with the snapshot's
    values. Fields present in the dict but absent in the snapshot are
    reset to their default (``None`` or ``[]``). This is intentionally
    a full overwrite — partial restores would leave stale child-context
    fields in the dict.
    """
    _caller_identity["user_id"] = snapshot.get("user_id")
    _caller_identity["thread_id"] = snapshot.get("thread_id")
    _caller_identity["session_id"] = snapshot.get("session_id")
    _caller_identity["task_id"] = snapshot.get("task_id")
    _caller_identity["test_run_id"] = snapshot.get("test_run_id")
    _caller_identity["known_test_run_ids"] = list(
        snapshot.get("known_test_run_ids") or []
    )
    _caller_identity["surface"] = snapshot.get("surface")
    _caller_identity["request_mode"] = snapshot.get("request_mode")
    raw_context = snapshot.get("project_context")
    _caller_identity["project_context"] = (
        dict(raw_context) if isinstance(raw_context, dict) else None
    )
    agent_project_context_var.set(_caller_identity["project_context"])


def clear_caller_identity() -> None:
    _caller_identity["user_id"] = None
    _caller_identity["thread_id"] = None
    _caller_identity["session_id"] = None
    _caller_identity["task_id"] = None
    _caller_identity["test_run_id"] = None
    _caller_identity["known_test_run_ids"] = []
    _caller_identity["surface"] = None
    _caller_identity["request_mode"] = None
    _caller_identity["project_context"] = None
    agent_project_context_var.set(None)


# =============================================================================
# Standalone DB helpers (bypass shared asyncpg pool)
# =============================================================================

async def _get_standalone_conn():
    """Open a fresh asyncpg connection (not from the shared pool).

    AG2's dispatch pipeline corrupts pool connection state across internal
    task boundaries. These helpers use a standalone connection that is
    completely isolated from the pool used by the rest of the AG-UI server.
    """
    import asyncpg
    from stores.db import load_settings_from_env

    settings = load_settings_from_env()
    return await asyncpg.connect(
        host=settings.host,
        port=settings.port,
        database=settings.database,
        user=settings.user,
        password=settings.password,
    )


async def _standalone_create_task(
    session_id: UUID,
    agent_name: str,
    payload: dict,
    test_run_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    parent_task_id: Optional[UUID] = None,
) -> dict:
    """INSERT a task row using a standalone connection. Returns a plain dict."""
    conn = await _get_standalone_conn()
    try:
        row = await conn.fetchrow(
            """
            INSERT INTO agent_tasks (
                session_id, agent_name, status,
                test_run_id, thread_id, payload, parent_task_id
            )
            SELECT $1, $2, 'pending', $3, $4, $5::jsonb, $6::uuid
            WHERE $6::uuid IS NULL OR EXISTS (
                SELECT 1 FROM agent_tasks
                WHERE task_id = $6 AND session_id = $1 AND status = 'running'
                FOR UPDATE
            )
            RETURNING task_id, session_id, agent_name, status,
                      test_run_id, thread_id, parent_task_id, submitted_at
            """,
            session_id,
            agent_name,
            test_run_id,
            thread_id,
            json.dumps(payload),
            parent_task_id,
        )
        if row is None:
            raise RuntimeError("Parent task is no longer active")
        return {
            "task_id": row["task_id"],
            "session_id": row["session_id"],
            "agent_name": row["agent_name"],
            "status": row["status"],
            "parent_task_id": row["parent_task_id"],
            "submitted_at": row["submitted_at"].isoformat(),
        }
    finally:
        await conn.close()


def _task_caller_user_id() -> Optional[str]:
    """Resolve task ownership from trusted caller state, never from tool arguments."""
    # A2A must not inherit a Web UI caller if its session lookup failed.
    if agent_request_source_var.get() == "a2a":
        return agent_user_id_var.get()
    return _caller_identity.get("user_id") or agent_user_id_var.get()


async def _standalone_get_task(task_id: UUID, user_id: Optional[str]) -> Optional[dict]:
    """SELECT a task row using a standalone connection. Returns a plain dict.

    Match task_store.get_owned_task: missing identity, foreign tasks and
    unknown tasks all return None. A user's session may change between turns.
    """
    if not user_id:
        return None
    conn = await _get_standalone_conn()
    try:
        row = await conn.fetchrow(
            """
            SELECT t.task_id, t.session_id, t.agent_name, t.status,
                   t.test_run_id, t.thread_id, t.result, t.error,
                   t.submitted_at, t.started_at, t.completed_at
            FROM agent_tasks t
            JOIN agent_sessions s ON s.session_id = t.session_id
            WHERE t.task_id = $1 AND s.user_id = $2
            """,
            task_id, user_id,
        )
        if row is None:
            return None
        result_val = row["result"]
        error_val = row["error"]
        if isinstance(result_val, str):
            result_val = json.loads(result_val)
        if isinstance(error_val, str):
            error_val = json.loads(error_val)
        return {
            "task_id": row["task_id"],
            "session_id": row["session_id"],
            "agent_name": row["agent_name"],
            "status": row["status"],
            "test_run_id": row["test_run_id"],
            "thread_id": row["thread_id"],
            "result": result_val,
            "error": error_val,
            "submitted_at": row["submitted_at"].isoformat() if row["submitted_at"] else None,
            "started_at": row["started_at"].isoformat() if row["started_at"] else None,
            "completed_at": row["completed_at"].isoformat() if row["completed_at"] else None,
        }
    finally:
        await conn.close()


# =============================================================================
# Factory
# =============================================================================

def build_orchestrator() -> Any:
    """Construct the PerfPilot Orchestrator as a native ``ag2.Agent``.

    Instructions and the LLM provider come from the four-file definition.
    The shared harness supplies the approval gate, round cap, repeat
    throttle, and context budget. The five delegation tools are attached
    after construction.

    Returns:
        A native ``ag2.Agent``, or the disabled-marker dict when the
        agent's config sets ``enabled: false``.

    Raises:
        FileNotFoundError: when one of the required sibling files is missing.
        Anything the LLM provider raises when credentials are not configured.
    """
    from core.agent_harness import build_agent_harness
    from core.base_agent import create_agent, load_agent_definition

    definition = load_agent_definition(AGENT_DIR)
    harness = build_agent_harness(definition.name)
    agent = create_agent(definition, **harness.agent_kwargs())
    if isinstance(agent, dict):
        log.info("%s is disabled in its config", AGENT_NAME)
        return agent

    _register_tools(agent)
    log.info("%s built — 5 delegation tools", AGENT_NAME)
    return agent


def _register_tools(agent: Any) -> None:
    """Register the five delegation tools on the native agent.

    Each function is wrapped with ``ag2.tools.tool`` so the model sees
    its name, description, and parameter schema, then attached with
    ``agent.add_tool``.
    """
    from ag2.tools import tool

    from agents.orchestrator.tools.wait_for_specialist import wait_for_specialist

    agent.add_tool(tool(
        name="list_available_specialists",
        description=(
            "List PerfPilot specialist agents currently enabled in agents.yaml. "
            "Returns specialist descriptions, status, URL, mcp_namespaces and "
            "mcp_tool_grants (individual permissions, subject to live availability). "
            "Excludes the orchestrator itself. Use before delegate_to_specialist "
            "to confirm the target is enabled, or to answer 'what can you do?' user questions."
        ),
    )(list_available_specialists))

    agent.add_tool(tool(
        name="delegate_to_specialist",
        description=(
            "Route a task payload to a specific specialist agent in-process. Returns "
            "immediately with the specialist's task_id; the actual work runs asynchronously. "
            "Always include test_run_id when the work is part of a tracked test run so "
            "downstream agents correlate. Use after list_available_specialists confirms "
            "the target is enabled."
        ),
    )(delegate_to_specialist))

    agent.add_tool(tool(
        name="wait_for_specialist",
        description=(
            "Wait until a specialist task delegated earlier in this turn reaches "
            "a terminal or interrupted status, or the per-agent time budget "
            "elapses. Call once after delegate_to_specialist on AG-UI and A2A "
            "SendStreamingMessage. Returns the task envelope on completion or "
            "input_required, or {status: still_running} when the budget elapses. "
            "On A2A SendMessage this returns still_running without waiting. "
            "Do not call it in a loop."
        ),
    )(wait_for_specialist))

    agent.add_tool(tool(
        name="check_task_status",
        description=(
            "Poll the current status of a previously-delegated task. Returns "
            "{status, result, error, ...} where status is one of pending/running/"
            "completed/failed/cancelled. Use when the user asks 'is it done?' or when "
            "the orchestrator needs a specialist's terminal result before advancing the "
            "pipeline to the next stage. Do not spin-loop; the underlying client throttles."
        ),
    )(check_task_status))

    agent.add_tool(tool(
        name="request_human_approval",
        description=(
            "Open a Human-in-the-Loop approval prompt and BLOCK until the human "
            "decides (approves / rejects-with-feedback / timeout). Returns "
            "{decision, feedback, decided_by, timed_out}. Use ONLY when HITL is "
            "required per the orchestrator config (§4.1 of INSTRUCTIONS.md). "
            "CRITICAL: task_id MUST be a valid UUID from a PRIOR "
            "delegate_to_specialist call — it is the internal task identifier. "
            "Do NOT pass a BlazeMeter test_id, an integer, or any non-UUID value "
            "as task_id. You must delegate first to obtain a task_id before "
            "calling this tool."
        ),
    )(request_human_approval))


# =============================================================================
# Tool 1 (PBI 3.7.3): list_available_specialists
# =============================================================================

def list_available_specialists() -> str:
    """Return the catalog of currently-enabled PerfPilot specialist agents.

    Each entry is a dict shaped roughly like an A2A AgentCard plus a few
    convenience fields the orchestrator uses to decide where to delegate:

        {
            "name": "execution-agent",
            "display_name": "PerfPilot Execution Agent",  # metadata.displayName
            "description": "...",
            "status": "available" | "in_development" | "stub",  # metadata.status
            "tags": [...],  # metadata.tags
            "url": "/agents/execution-agent",
            "mcp_namespaces": ["blazemeter_*"],
            "mcp_tool_grants": ["perfviz_show_test_run_dashboard"],
        }

    Sources:
      - `utils.agents_config.list_enabled_agents()` for the enable/disable
        gate (reads `config/agents.yaml`).
      - `utils.base_agent.read_agent_card()` for each agent's on-disk card
        (with the truthful stub fallback when no card has been scaffolded).
      - The agent's optional `mcp_namespaces` from its on-disk
        `config.example.yaml` / `config.yaml` (when present); the
        orchestrator surfaces this so the LLM can reason about which
        specialist owns which MCP territory.

    Excludes:
      - The orchestrator itself ("never recommend yourself").
      - Any agent disabled in `agents.yaml`.
      - Any agent whose folder does not exist on disk yet (the
        `agents.yaml` may list an agent ahead of its scaffold).

    Returns:
        A JSON string encoding the list of specialist dicts.
        Empty JSON array when no specialists are enabled.
    """
    from utils import agents_config

    enabled_names = agents_config.list_enabled_agents(FRAMEWORK_DIR)
    specialists: list[dict] = []
    for name in enabled_names:
        if name == AGENT_NAME:
            continue
        agent_folder = AGENTS_ROOT / name
        if not agent_folder.is_dir():
            log.debug(
                "list_available_specialists: %s enabled in agents.yaml but folder %s "
                "does not exist on disk; skipping.",
                name, agent_folder,
            )
            continue
        try:
            card = _safe_read_agent_card(agent_folder)
            mcp_namespaces, grants = _read_mcp_permissions(agent_folder)
        except Exception:
            log.exception(
                "list_available_specialists: failed to read card for %s; skipping",
                name,
            )
            continue
        specialists.append(
            {
                "name": card.get("name", name),
                "display_name": _card_display_name(card, name),
                "description": card.get("description", ""),
                "status": _card_status(card),
                "tags": _card_tags(card),
                "url": card.get("url", f"/agents/{name}"),
                "mcp_namespaces": mcp_namespaces,
                "mcp_tool_grants": grants,
            }
        )
    return json.dumps(specialists, indent=2)


def _safe_read_agent_card(agent_folder: Path) -> dict:
    """Wrapper that imports the helper lazily so this module stays import-cheap."""
    from core.base_agent import read_agent_card

    return read_agent_card(agent_folder)


def _card_display_name(card: dict, fallback: str) -> str:
    from core.base_agent import card_display_name

    return card_display_name(card, fallback=fallback)


def _card_status(card: dict) -> str:
    from core.base_agent import card_status

    return card_status(card)


def _card_tags(card: dict) -> list[str]:
    from core.base_agent import card_tags

    return card_tags(card)


def _read_mcp_permissions(agent_folder: Path) -> tuple[list[str], list[str]]:
    """Return namespace permissions and exact tool grants separately.

    Delegates YAML loading to ``config_loader.load_agent_config()`` which
    handles candidate resolution, utf-8-sig encoding, caching, and error
    handling centrally.

    The Execution Agent also supports older configs without an exact allowlist.
    """
    from utils.config_loader import load_agent_config

    parsed = load_agent_config(agent_folder.name)
    grants = []
    if agent_folder.name == "execution-agent":
        from services.mcp_tool_registry import execution_tool_grants

        grants = execution_tool_grants(parsed)
    raw = parsed.get("mcp_tools")
    if isinstance(raw, dict):
        raw = raw.get("allowed_namespaces", [])
    if not isinstance(raw, list):
        return [], grants
    return [str(entry) for entry in raw if isinstance(entry, (str, int))], grants


# =============================================================================
# Tool 2 (PBI 3.7.4): delegate_to_specialist
# =============================================================================


def _stamp_resolved_project_context(body: dict) -> None:
    """Copy the active project's YAML context onto a specialist payload.

    Uses the context resolved at ingress when present. Otherwise resolves
    from a project key on the payload. An unknown project is logged and
    skipped so delegation still proceeds.
    """
    from services.resolvers.project_catalog import (
        ProjectNotFoundError,
        environment_name_from_payload,
        project_identifier_from_payload,
        resolve_project_context,
        stamp_project_context,
    )

    context = current_project_context()
    if not context:
        identifier = project_identifier_from_payload(body)
        if identifier:
            try:
                context = resolve_project_context(
                    identifier,
                    environment=environment_name_from_payload(body),
                    source="delegate_to_specialist",
                )
            except ProjectNotFoundError:
                log.warning(
                    "delegate_to_specialist: project '%s' not in environments.yaml",
                    identifier,
                )
                context = None
    if isinstance(context, dict) and context:
        stamp_project_context(body, context)


async def delegate_to_specialist(
    agent_name: Annotated[
        str,
        Field(description="Specialist agent name (e.g. 'execution-agent')."),
    ],
    payload: Annotated[
        dict,
        Field(description="JSON-serializable task payload (the body POSTed to A2A)."),
    ],
    test_run_id: Annotated[
        Optional[str],
        Field(description="Optional test_run_id for correlation across the PTLC pipeline."),
    ] = None,
    source_type: Annotated[
        Optional[str],
        Field(description=(
            "For script-agent delegations only: one of 'playwright', 'har', "
            "or 'openapi'. Signals the script-source classifier so the "
            "framework can mint a test_run_id for the new script-creation "
            "run. Silently ignored for any other agent_name."
        )),
    ] = None,
) -> str:
    """Create and dispatch work on a specialist agent.

    Always in-process: ``task_store.create_task()`` plus
    ``task_executor.execute_task()``. The caller thread (Web UI
    CopilotKit ``thread_id`` or A2A ``X-Thread-Id``) is stored on the
    child task so the Tasks panel and SSE proxy can discover it. No
    HTTP hop back to the A2A surface.

    Returns immediately (the work runs asynchronously). Use
    ``check_task_status(agent_name, task_id)`` for polling.

    Returns:
        On success: {"ok": True, "task_id": "<uuid>", "session_id":
            "<uuid>", "agent_name": "<name>", "status": "<status>",
            "submitted_at": "<iso>"}.
        On failure: {"ok": False, "error": {"type": "<...>", "message":
            "<...>"}}.

    The tool never raises -- the LLM gets a structured error dict so it
    can narrate the failure to the user instead of crashing the agent
    loop.
    """
    # AG2's dispatch pipeline corrupts asyncpg pool connection state across
    # internal task boundaries ("cannot perform operation: another operation
    # is in progress"). Bypass the shared pool: use a standalone connection
    # for the INSERT, then fire background execution on the main loop.
    log.debug("delegate_to_specialist: agent=%s", agent_name)

    # Resolution order: module-level _caller_identity (set by AG-UI
    # handler, survives AG2 thread boundary) then ContextVars (set by
    # A2A task_executor before invoking the orchestrator tool loop).
    session_id_str = (
        _caller_identity.get("session_id")
        or agent_session_id_var.get()
    )
    thread_id = (
        _caller_identity.get("thread_id")
        or agent_thread_id_var.get()
    )

    # Parent task ID for SSE event proxying.
    # The ContextVar / _caller_identity are convenience layers; the DB
    # parent_task_id column is the source of truth. If neither source
    # provides a value (e.g. called from an unexpected execution context),
    # the child task is still created -- just without parent linkage.
    parent_task_id_str = (
        _caller_identity.get("task_id")
        or agent_task_id_var.get()
    )
    if not parent_task_id_str:
        log.warning(
            "delegate_to_specialist: no parent task_id available for agent=%s; "
            "child task will be created without parent linkage "
            "(SSE proxying will not apply)",
            agent_name,
        )

    if not session_id_str:
        return json.dumps({
            "ok": False,
            "error": {
                "type": "NoSession",
                "message": "No session available for delegation.",
            },
        })

    body = dict(payload or {})
    _stamp_resolved_project_context(body)

    # Web-UI: stamp surface + user on the child payload and forward the
    # names-only secrets briefing. The MCP token is minted from the
    # task's session row, not from this dict. The dict still carries
    # test run, project context, and known test-run ids for the turn.
    # A2A never sets surface=web_ui.
    if _caller_identity.get("surface") == "web_ui":
        body.setdefault("caller_surface", "web_ui")
        hint_user = _caller_identity.get("user_id")
        if hint_user:
            body.setdefault("caller_user_id", hint_user)
        if hint_user and "webui_secrets_hint" not in body:
            try:
                from services.mcp_client import build_webui_secrets_hint

                secrets_hint = await build_webui_secrets_hint(hint_user)
                if secrets_hint:
                    body["webui_secrets_hint"] = secrets_hint
            except Exception:
                log.debug(
                    "delegate_to_specialist: secrets hint skipped",
                    exc_info=True,
                )

    # Auto-inject the normalized test spec file path into the child
    # task's payload so the specialist agent can use it directly for
    # browser automation without calling get_test_specs.
    spec_file = agent_spec_file_var.get()
    if spec_file and "test_spec_file" not in body:
        body["test_spec_file"] = spec_file

    # Normalize + thread the optional source_type arg. Only honored
    # for script-agent delegations; other specialists ignore it
    # (silent debug log so operators can audit when the LLM passes
    # it to the wrong agent).
    source_type_normalized: Optional[str] = None
    if isinstance(source_type, str) and source_type.strip():
        source_type_normalized = source_type.strip().lower()
        if agent_name == "script-agent":
            body["source_type"] = source_type_normalized
            from services.scm_resolver import log_script_creation_destination

            scm_block = body.get("scm")
            log_script_creation_destination(
                scm_block if isinstance(scm_block, dict) else None,
                source_type=source_type_normalized,
            )
        else:
            log.debug(
                "delegate_to_specialist.source_type_ignored",
                extra={
                    "agent_name": agent_name,
                    "source_type": source_type_normalized,
                    "note": (
                        "source_type is only honored for script-agent "
                        "delegations; silently dropped for other agents"
                    ),
                },
            )

    # Comparison-report intent observability: when the LLM delegates
    # to reporting-agent with ``comparison.test_run_ids`` on the
    # payload, surface it in the log stream so operators can trace
    # the end-to-end comparison flow (orchestrator → reporting-agent
    # envelope → PerfReport MCP). The payload itself passes through
    # unchanged via the ``body = dict(payload or {})`` shallow copy.
    if agent_name == "reporting-agent":
        comparison = body.get("comparison")
        if isinstance(comparison, dict):
            cmp_ids = comparison.get("test_run_ids")
            if isinstance(cmp_ids, list) and cmp_ids:
                log.info(
                    "delegate_to_specialist.comparison_intent",
                    extra={
                        "agent_name": agent_name,
                        "test_run_ids_count": len(cmp_ids),
                    },
                )

    # Framework-authoritative test_run_id resolution (A2A + Web UI):
    #   1. _caller_identity / ContextVar (minted or reused at ingress).
    #   2. For script-agent WITH source_type set: mint a fresh ID when
    #      none is on the ContextVars — this is the explicit
    #      script-creation signal the orchestrator LLM must send.
    #   3. For script-agent WITHOUT source_type: fall through to the
    #      LLM-tool-arg/body-dict branch; if that also returns None,
    #      ``_run_mcp_specialist_agent`` emits its last-resort mint
    #      warning so operators notice the missing contract field.
    #   4. For other specialists: allow tool arg / body (e.g. BlazeMeter
    #      IDs that are not UTC timestamps).
    from core.test_run_id import mint_test_run_id, resolve_test_run_id

    framework_id = resolve_test_run_id(
        _caller_identity.get("test_run_id"),
        agent_test_run_id_var.get(),
    )
    if framework_id:
        resolved_test_run_id = framework_id
    elif agent_name == "script-agent" and source_type_normalized:
        resolved_test_run_id = mint_test_run_id()
        log.info(
            "delegate_to_specialist.script_agent_mint",
            extra={
                "test_run_id": resolved_test_run_id,
                "source_type": source_type_normalized,
                "note": (
                    "script-agent delegation with explicit source_type; "
                    "minted authoritative test_run_id (ignoring LLM tool arg)"
                ),
            },
        )
    else:
        resolved_test_run_id = resolve_test_run_id(
            test_run_id,
            body.get("test_run_id"),
            payload=body,
        )

    if resolved_test_run_id:
        body["test_run_id"] = resolved_test_run_id
        agent_test_run_id_var.set(resolved_test_run_id)
        _caller_identity["test_run_id"] = resolved_test_run_id

    parent_uuid = UUID(parent_task_id_str) if parent_task_id_str else None

    try:
        task_row = await _standalone_create_task(
            session_id=UUID(session_id_str),
            agent_name=agent_name,
            payload=body,
            test_run_id=resolved_test_run_id,
            thread_id=thread_id,
            parent_task_id=parent_uuid,
        )
    except Exception as exc:
        log.warning("delegate_to_specialist create_task error: %s", exc)
        return json.dumps({"ok": False, "error": {"type": type(exc).__name__, "message": str(exc)}})

    _pending_executions.append(task_row["task_id"])

    return json.dumps({
        "ok": True,
        "task_id": str(task_row["task_id"]),
        "session_id": str(task_row["session_id"]),
        "agent_name": task_row["agent_name"],
        "status": task_row["status"],
        "thread_id": thread_id,
        "submitted_at": task_row["submitted_at"],
    })


async def _delegate_via_agui(
    agent_name: str,
    payload: Optional[dict],
    test_run_id: Optional[str],
) -> str:
    """HTTP delegation to the AG-UI server for Web UI callers.

    POSTs to ``/api/delegate`` on the AG-UI server. Identity and
    thread context travel as HTTP headers (``X-PerfPilot-Token``,
    ``X-Thread-Id``, ``X-Session-Id``), resolved by
    ``SessionMiddleware`` on the receiving end. No ContextVars,
    no direct DB access, no cross-thread hacks.
    """
    import httpx

    base = _agui_base_url()
    url = f"{base}/api/delegate"
    headers = _agent_outbound_headers()
    body: dict = {"agent_name": agent_name}
    inner_payload = dict(payload or {})
    if test_run_id is not None:
        inner_payload.setdefault("test_run_id", test_run_id)
        body["test_run_id"] = test_run_id
    body["payload"] = inner_payload

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, json=body, headers=headers)
    except Exception as exc:
        log.warning("delegate_to_specialist AG-UI error (%s): %s", url, exc)
        return json.dumps({"ok": False, "error": {"type": type(exc).__name__, "message": str(exc)}})

    if response.status_code >= 400:
        return json.dumps({
            "ok": False,
            "error": {
                "type": "HTTPError",
                "status_code": response.status_code,
                "message": response.text[:500],
            },
        })
    body_out = response.json() if response.content else {}
    body_out["ok"] = True
    return json.dumps(body_out)


# =============================================================================
# Tool 3 (PBI 3.7.5): check_task_status
# =============================================================================

def _adopt_test_run_id_from_start_result(result: Any) -> Optional[str]:
    """Update delegation context when a successful start returns its vendor ID."""
    if not isinstance(result, dict):
        return None
    if (
        result.get("agent") != "execution-agent"
        or result.get("tool") != "start_performance_test"
    ):
        return None

    tool_result = result.get("tool_result")
    test_run_id = result.get("test_run_id")
    if (
        not isinstance(tool_result, dict)
        or tool_result.get("ok") is not True
        or not isinstance(test_run_id, str)
        or not test_run_id.strip()
    ):
        return None

    adopted = test_run_id.strip()
    agent_test_run_id_var.set(adopted)
    _caller_identity["test_run_id"] = adopted
    return adopted


async def check_task_status(
    agent_name: Annotated[
        str,
        Field(description="Specialist agent that owns the task."),
    ],
    task_id: Annotated[
        str,
        Field(description="UUID of a previously-delegated task."),
    ],
) -> str:
    """GET the current status of a previously-delegated task.

    Always in-process via ``_standalone_get_task()`` (no HTTP hop), scoped to the caller.

    Returns:
        On success: the full task dict (``task_id``, ``status``,
            ``result``, ``error``, ``submitted_at``, ``started_at``,
            ``completed_at``, ...), augmented with ``ok: True``.
        On failure: {"ok": False, "error": {"type": "<...>", "message":
            "<...>"}}.

    The tool never raises -- the LLM gets a structured error dict.
    """
    log.debug("check_task_status: agent=%s task=%s", agent_name, task_id)

    try:
        task_row = await _standalone_get_task(UUID(task_id), _task_caller_user_id())
    except Exception as exc:
        log.warning("check_task_status error: %s", exc)
        return json.dumps({"ok": False, "error": {"type": type(exc).__name__, "message": str(exc)}})

    if task_row is None:
        return json.dumps({
            "ok": False,
            "error": {"type": "NotFound", "message": f"Task {task_id} not found."},
        })

    _adopt_test_run_id_from_start_result(task_row.get("result"))

    return json.dumps({
        "ok": True,
        "task_id": str(task_row["task_id"]),
        "session_id": str(task_row["session_id"]),
        "agent_name": task_row["agent_name"],
        "status": task_row["status"],
        "test_run_id": task_row.get("test_run_id"),
        "result": task_row.get("result"),
        "error": task_row.get("error"),
        "submitted_at": task_row.get("submitted_at"),
        "started_at": task_row.get("started_at"),
        "completed_at": task_row.get("completed_at"),
    })


async def _check_task_status_agui(task_id: str) -> str:
    """HTTP task status check via the AG-UI server for Web UI callers.

    GETs ``/api/tasks/{task_id}`` on the AG-UI server. Identity
    travels via ``X-PerfPilot-Token`` header; ``SessionMiddleware``
    resolves the user and enforces owner-filtering.
    """
    import httpx

    base = _agui_base_url()
    url = f"{base}/api/tasks/{task_id}"
    headers = _agent_outbound_headers()

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(url, headers=headers)
    except Exception as exc:
        log.warning("check_task_status AG-UI error (%s): %s", url, exc)
        return json.dumps({"ok": False, "error": {"type": type(exc).__name__, "message": str(exc)}})

    if response.status_code >= 400:
        return json.dumps({
            "ok": False,
            "error": {
                "type": "HTTPError",
                "status_code": response.status_code,
                "message": response.text[:500],
            },
        })
    body_out = response.json() if response.content else {}
    body_out["ok"] = True
    return json.dumps(body_out)


# =============================================================================
# Tool 4 (PBI 3.7.6): request_human_approval
# =============================================================================

async def request_human_approval(
    prompt_payload: Annotated[
        dict,
        Field(description="Structured prompt for the UI: {title, summary, artifact, ...}."),
    ],
    task_id: Annotated[
        str,
        Field(description="UUID of the agent_tasks row this approval is associated with."),
    ],
    poll_interval_seconds: Annotated[
        Optional[float],
        Field(description="Seconds between hitl_approvals polls. Defaults to framework hitl.yaml."),
    ] = None,
    timeout_seconds: Annotated[
        Optional[float],
        Field(description="Maximum seconds to wait for a decision. Defaults to framework hitl.yaml."),
    ] = None,
) -> str:
    """Open a HITL approval prompt and block until the human decides.

    Inserts a row in `hitl_approvals` via `stores.hitl_store.create_prompt`,
    then delegates the poll loop to `services.hitl_gates.wait_for_decision`
    so this tool uses the same HITL infrastructure as the framework's
    specialist enforcers. The UI is notified via the existing AG-UI SSE
    plumbing -- no push needed from here.

    When `poll_interval_seconds` or `timeout_seconds` are omitted (or
    passed as None), the framework-wide values from
    `agent-framework/backend/config/hitl.yaml` apply
    (resolved via `hitl_gates.get_default_poll_interval()` /
    `hitl_gates.get_default_timeout()`).

    Returns:
        {
            "ok": True,
            "approval_id": <int>,
            "decision": "approved" | "rejected" | "timeout",
            "feedback": <str or None>,
            "decided_by": <str or None>,
            "timed_out": <bool>,
        }

    On error (invalid task_id, DB failure, hitl_approvals row disappeared
    during poll):
        {"ok": False, "error": {"type": "<...>", "message": "<...>"}}.
    """
    from services import hitl_gates
    from stores import hitl_store

    try:
        task_uuid = UUID(task_id)
    except (TypeError, ValueError) as exc:
        return json.dumps({
            "ok": False,
            "error": {
                "type": "ValueError",
                "message": f"task_id is not a valid UUID: {exc}",
            },
        })

    try:
        approval = await hitl_store.create_prompt(task_uuid, dict(prompt_payload or {}))
    except Exception as exc:
        log.exception("request_human_approval: create_prompt failed")
        return json.dumps({"ok": False, "error": {"type": type(exc).__name__, "message": str(exc)}})

    # Resolve effective poll interval / timeout at call time. None
    # sentinels fall through to the framework-wide defaults sourced
    # from hitl.yaml — one source of truth for HITL polling config
    # across this tool, the specialist enforcers, and any future HITL
    # consumer.
    effective_poll_interval = (
        poll_interval_seconds
        if poll_interval_seconds is not None
        else hitl_gates.get_default_poll_interval()
    )
    effective_timeout = (
        timeout_seconds
        if timeout_seconds is not None
        else hitl_gates.get_default_timeout()
    )

    log.info(
        "request_human_approval: blocking on approval_id=%d (task_id=%s, timeout=%.1fs)",
        approval.id, task_id, effective_timeout,
    )

    decision = await hitl_gates.wait_for_decision(
        approval.id,
        poll_interval=effective_poll_interval,
        timeout=effective_timeout,
    )

    # `wait_for_decision` treats a missing hitl_approvals row as a
    # synthetic rejection with a specific feedback sentinel string.
    # Detect that case here so this tool's LLM-facing envelope keeps
    # its original distinction between "human rejected" (a business
    # decision the LLM should honor) and "persistence-layer failure"
    # (a technical problem the LLM should narrate as retry-able).
    #
    # NOTE: the sentinel string is tightly coupled to the
    # `wait_for_decision` implementation in `services/hitl_gates.py`.
    # If either side changes, keep both in sync.
    _ROW_MISSING_FEEDBACK = "hitl_approvals row disappeared during poll"
    if decision.rejected and decision.feedback == _ROW_MISSING_FEEDBACK:
        return json.dumps({
            "ok": False,
            "error": {
                "type": "RowMissing",
                "message": (
                    f"hitl_approvals row {decision.approval_id} disappeared "
                    f"during poll."
                ),
            },
        })

    if decision.timed_out:
        log.warning(
            "request_human_approval: timed out waiting on approval_id=%d after %.1fs",
            decision.approval_id, effective_timeout,
        )
        return json.dumps({
            "ok": True,
            "approval_id": decision.approval_id,
            "decision": "timeout",
            "feedback": None,
            "decided_by": None,
            "timed_out": True,
        })

    # Terminal decision: approved OR rejected (by the human, not by
    # the row-missing sentinel path handled above).
    return json.dumps({
        "ok": True,
        "approval_id": decision.approval_id,
        "decision": "approved" if decision.approved else "rejected",
        "feedback": decision.feedback,
        "decided_by": decision.decided_by,
        "timed_out": False,
    })


# =============================================================================
# Internal helpers
# =============================================================================

def _agui_base_url() -> str:
    """Return the local AG-UI surface base URL for Web UI delegation.

    Resolution order:
      1. ``PERFPILOT_AGUI_BASE_URL`` env var (full URL override).
      2. ``http://127.0.0.1:{AGUI_PORT}`` — reads the same ``AGUI_PORT``
         env var that ``agui_server.py`` uses so the orchestrator
         automatically targets the correct port even when 8102 is
         unavailable (e.g. occupied by another service on a work laptop).
      3. ``http://127.0.0.1:8102`` — hardcoded fallback.
    """
    explicit = os.environ.get(AGUI_BASE_URL_ENV)
    if explicit:
        return explicit.rstrip("/")
    port = os.environ.get(AGUI_PORT_ENV, DEFAULT_AGUI_PORT)
    return f"http://127.0.0.1:{port}"


def _agent_outbound_headers() -> dict:
    """Propagate orchestrator-as-caller identity headers when available.

    Resolution order (per-field):
      1. Module-level ``_caller_identity`` (survives AG2 thread boundary)
      2. ContextVar (set by A2A task executor in same thread)
      3. Environment variable (headless / CLI fallback)

    The thread identifier is unified: ``X-Thread-Id`` always carries the
    single internal ``thread_id`` regardless of source (Web UI, A2A, CLI).
    For A2A that same value is the client ``contextId``. Session headers
    remain source-aware (Web UI uses ``X-Session-Id``; A2A uses
    ``X-External-Session-Id``) for OpenTelemetry traceability.

    ``X-PerfPilot-Token`` is always sent regardless of source.
    """
    headers: dict = {}
    source = agent_request_source_var.get()
    user_id = (
        _caller_identity.get("user_id")
        or agent_user_id_var.get()
        or os.environ.get("PERFPILOT_AGENT_USER_ID")
    )
    thread_id = (
        _caller_identity.get("thread_id")
        or agent_thread_id_var.get()
        or os.environ.get("PERFPILOT_AGENT_THREAD_ID")
    )
    session_id = (
        _caller_identity.get("session_id")
        or agent_session_id_var.get()
    )

    if user_id:
        headers["X-PerfPilot-Token"] = user_id

    # Unified thread identity: a single X-Thread-Id for every source. This
    # also fixes A2A-sourced delegated child tasks, which previously lost
    # their thread_id because the downstream only reads X-Thread-Id.
    if thread_id:
        headers["X-Thread-Id"] = thread_id

    # Default to web_ui when source is None (AG2 thread isolation)
    effective_source = source if source else ("web_ui" if session_id else None)

    if effective_source == "web_ui":
        if session_id:
            headers["X-Session-Id"] = session_id
    else:
        external_session_id = (
            agent_external_session_id_var.get()
            or os.environ.get("PERFPILOT_AGENT_EXTERNAL_SESSION_ID")
        )
        if external_session_id:
            headers["X-External-Session-Id"] = external_session_id
    return headers
