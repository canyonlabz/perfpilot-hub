"""Background task runner for the A2A server (V2 doc Section 14).

Owns the lifecycle of an `agent_tasks` row from `pending` through one of the
terminal states (`completed`, `failed`, `cancelled`). Three things are
implemented here:

  1. **State-transition publication.** While a task runs, every status change
     is broadcast to in-process subscribers (`subscribe()` / `unsubscribe()`)
     so the SSE endpoint can stream events to the caller without polling
     the database.

  2. **Webhook delivery.** When a task reaches a terminal state, every URL
     in `agent_tasks.subscriber_endpoints` receives a `POST` of the final
     status payload. Three retries with exponential backoff (per V2
     Section 14.2). Webhook failures are logged but do not change the task
     status - the task is still authoritatively `completed` in the DB.

  3. **Agent dispatch.** `_dispatch_agent()` picks the right runtime per
     `task.agent_name`:
       - `"orchestrator"`: builds a native orchestrator from
         `agents/orchestrator/agent.py::build_orchestrator()`, loads
         any prior `conversation_messages` rows tied to the task's
         A2A thread, runs one ``agent.ask`` (current user text as the
         message, earlier rows as prompt strings), then persists the
         new user + assistant turns. The orchestrator's five delegation
         tools are available; specialist delegation is in-process via
         `task_store` + `task_executor` (no HTTP hop to the A2A surface).
       - `"execution-agent"` (PBI 3.8.6): runs `_run_execution_agent()`,
         which reads the task payload's `tool` field as an EXPLICIT
         dispatch key (no LLM loop) and routes to one of the three F3.8
         agent tools (`start_performance_test`, `wait_for_completion`,
         `extract_test_run_artifacts`). The `action` field is echoed
         into the result envelope for audit; tool-side failures surface
         as `tool_result.ok = False` rather than raising. Closes the
         F3.7 -> F3.8 contract: when the orchestrator delegates to
         `execution-agent` via `delegate_to_specialist`, the task now
         performs real work instead of the stub 3-phase sleep.
       - Any other agent name: keeps the F3.5 stub workflow
         (`pending -> running -> completed` with a 3-second simulated
         runtime). Specialists ship in F3.9+ and will replace their stub
         dispatch one at a time.

Heavy imports (`httpx`, `asyncpg` via task_store) are reached only inside
the dispatch coroutine so this module imports cleanly in environments
without those packages.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Optional
from uuid import UUID

from services import hitl_gates
from services.subscriptions import (
    TaskEvent,
    broadcast as _broadcast,
    clear_in_turn_consumer,
    clear_in_turn_release,
    has_in_turn_consumer,
    in_turn_wait_released,
    register_parent_task,
    subscribe,
    unsubscribe,
)
from services.specialist_agents import (
    ANALYSIS_AGENT_NAME,
    EXECUTION_AGENT_NAME,
    EXECUTION_AGENT_TOOL_NAMES,
    MONITORING_AGENT_NAME,
    REPORTING_AGENT_NAME,
    SCRIPT_AGENT_NAME,
    _run_analysis_agent,
    _run_execution_agent,
    _run_monitoring_agent,
    _run_native_agent,
    _run_reporting_agent,
    _run_script_agent,
    _run_stub_agent,
)

from stores import task_store

log = logging.getLogger(__name__)

# Subscription-bus symbols (TaskEvent, subscribe, unsubscribe,
# register_parent_task, _broadcast) are re-exported from
# ``services.subscriptions`` via the imports above so existing callers
# keep working unchanged. Canonical home: ``services.subscriptions``.

WEBHOOK_RETRY_ATTEMPTS = 3
WEBHOOK_BACKOFF_BASE_SECONDS = 1.0
WEBHOOK_TIMEOUT_SECONDS = 15.0

# Specialist replies pasted into the conversation thread. Long enough for a
# post-test summary (verdict, KPIs, log findings, and a report URL) without
# filling the thread with a full tool payload.
COMPLETION_SUMMARY_MAX_CHARS = 2500

# =============================================================================
# Push notification: inject completion message into conversation thread
# =============================================================================

def _build_completion_summary(task: task_store.AgentTask) -> str:
    """Compose a short orchestrator-voice message summarizing task outcome."""
    agent = task.agent_name
    if task.status == "completed":
        result_snippet = ""
        if isinstance(task.result, dict):
            reply_text = task.result.get("reply_text", "")
            if reply_text:
                result_snippet = reply_text
            else:
                result_snippet = task.result.get("summary") or task.result.get("message") or ""

            # Execution-agent envelope results carry structured data in
            # tool_result but no reply_text. Extract whitelisted fields
            # so the conversation thread gets actionable facts (sessions_id,
            # public_url, artifacts_path, etc.) instead of a bare
            # "completed successfully" message.
            if not result_snippet:
                tool_result = task.result.get("tool_result")
                if isinstance(tool_result, dict):
                    from services.helpers.task_result_fields import extract_key_fields
                    key_fields = extract_key_fields(task.result.get("tool"), tool_result)
                    if key_fields:
                        result_snippet = json.dumps(key_fields, indent=2)

        msg = f"**{agent}** completed successfully."
        if result_snippet:
            # Truncate very long results for the chat bubble.
            if len(result_snippet) > COMPLETION_SUMMARY_MAX_CHARS:
                result_snippet = result_snippet[:COMPLETION_SUMMARY_MAX_CHARS] + "..."
            msg += f"\n\n{result_snippet}"
        if task.test_run_id:
            msg += f"\n\n*Test run ID: `{task.test_run_id}`*"
        return msg
    elif task.status == "failed":
        error_msg = ""
        if isinstance(task.error, dict):
            error_msg = task.error.get("message") or str(task.error)
        elif isinstance(task.error, str):
            error_msg = task.error
        return (
            f"**{agent}** encountered an error.\n\n"
            f"**Error:** {error_msg or 'Unknown error — check task logs.'}\n\n"
            f"*Task ID: `{task.task_id}`*"
        )
    return f"**{agent}** reached status `{task.status}`."


async def _inject_completion_message(task: task_store.AgentTask) -> None:
    """Persist the specialist's completion into the conversation thread.

    This is the server-side push notification (Change 1 from the push
    notification enhancement doc). The message appears in the thread's
    history so the next time the user's UI loads messages (or if a
    React polling hook is active), the result is visible without the
    user needing to ask "is it done?".
    """
    from stores import conversation_store, thread_store

    thread_id = task.thread_id
    if thread_id is None:
        # No conversation thread bound to this task — nothing to persist.
        return

    summary = _build_completion_summary(task)
    from services.helpers.dashboard_refs import message_dashboards

    content: dict = {"text": summary, "source": "task_executor_callback"}
    links = message_dashboards(task.task_id, task.agent_name, task.status, task.result)
    if links:
        content["dashboards"] = links
    try:
        await conversation_store.append_message(
            thread_id,
            agent_name="orchestrator",
            role="assistant",
            content=content,
        )
        await thread_store.touch_thread(thread_id)
        log.info(
            "Injected completion message for task %s into thread %s",
            task.task_id, task.thread_id,
        )
    except Exception:
        log.exception(
            "Failed to inject completion message for task %s thread %s",
            task.task_id, task.thread_id,
        )


# Process-local like SSE subscriptions. Only committed transitions emit events.
_active_runs: dict[UUID, asyncio.Task] = {}


async def cancel_task(task_id: UUID, user_id: str, *, reason: str) -> None:
    """Signal local workers and publish only committed cancellation transitions."""
    changed = await task_store.cancel_owned_task(task_id, user_id, reason)
    for task in changed:
        worker = _active_runs.get(task.task_id)
        if worker is not None and worker is not asyncio.current_task():
            worker.cancel()
    for task in changed:
        await _broadcast(task.task_id, TaskEvent(
            task_id=str(task.task_id),
            session_id=str(task.session_id),
            external_session_id=task.external_session_id,
            agent_name=task.agent_name,
            status="cancelled",
            error=task.error,
        ))
    for task in changed:
        if task.subscriber_endpoints:
            await _deliver_webhooks(task)


async def execute_task(task_id: UUID) -> None:
    """Track the coroutine for cooperative cancellation, including specialist runs."""
    worker = asyncio.current_task()
    assert worker is not None
    _active_runs[task_id] = worker
    try:
        await _execute_task(task_id)
    finally:
        if _active_runs.get(task_id) is worker:
            del _active_runs[task_id]


async def _execute_task(task_id: UUID) -> None:
    """Run the task end-to-end. Schedule with `asyncio.create_task(...)`."""
    # Local import matches the module's convention for core.* symbols
    # (keeps the file free of cycles if a future core submodule imports
    # back into services.*).
    from core.task_signals import TaskInputRequiredSignal

    task = await task_store.get_task(task_id)
    if task is None:
        log.error("execute_task: task %s not found", task_id)
        return

    if task.status in task_store.TERMINAL_STATUSES:
        log.info("execute_task: task %s already terminal (%s); nothing to do", task_id, task.status)
        return

    common: dict[str, Any] = dict(
        task_id=str(task.task_id),
        session_id=str(task.session_id) if task.session_id else None,
        external_session_id=task.external_session_id,
        agent_name=task.agent_name,
    )

    try:
        # Resume already atomically transitioned input_required to running.
        if task.status != "running" and not await task_store.mark_running(task.task_id):
            return
        await _broadcast(task.task_id, TaskEvent(status="running", progress="started", **common))

        # Config-driven HITL gate: pause before executing if approval is
        # required. The frontend polls /api/hitl/tasks/{task_id} and renders
        # an inline approval card. The gate blocks here until decided.
        #
        # Callback-injection design: hitl_gates.py stays free of TaskEvent /
        # _broadcast imports so it can be tested in isolation and avoids a
        # circular dependency with this module.
        async def _hitl_progress(message: str) -> None:
            await _broadcast(
                task.task_id,
                TaskEvent(status="running", progress=message, **common),
            )

        hitl_rejection = await hitl_gates.enforce_at_task_start(
            task, on_progress=_hitl_progress,
        )
        if hitl_rejection is not None:
            if not await task_store.mark_cancelled(task.task_id, reason=hitl_rejection):
                return
            await _broadcast(
                task.task_id,
                TaskEvent(
                    status="cancelled",
                    error={"reason": hitl_rejection},
                    **common,
                ),
            )
            return

        result = await _dispatch_agent(task, common)
        from services.helpers.input_required_msgs import (
            raise_if_specialist_asks_for_input,
        )
        raise_if_specialist_asks_for_input(result)
        if not await task_store.mark_completed(task.task_id, result):
            return
        await _broadcast(task.task_id, TaskEvent(status="completed", result=result, **common))
    except asyncio.CancelledError:
        if not await task_store.mark_cancelled(task.task_id, reason="execution cancelled"):
            raise
        await _broadcast(
            task.task_id,
            TaskEvent(status="cancelled", error={"reason": "execution cancelled"}, **common),
        )
        raise
    except TaskInputRequiredSignal as sig:
        # A2A §4.1.3 TASK_STATE_INPUT_REQUIRED (non-terminal). The agent
        # cannot proceed without additional client input. Persist the
        # structured prompt + reasonCode so the SSE stream can emit a
        # spec-compliant TaskStatusUpdateEvent with TaskStatus.message,
        # and so the HTTP poll endpoint sees the same info on reload.
        # The client resumes by sending a follow-up message carrying the
        # same taskId + contextId (A2A §6.3 multi-turn interaction).
        log.info(
            "execute_task: task %s needs input (%s)",
            task_id,
            sig.reason_code,
        )
        if not await task_store.mark_input_required(
            task.task_id,
            question_text=sig.question_text,
            reason_code=sig.reason_code,
            reason_data=sig.reason_data,
        ):
            return
        await _broadcast(
            task.task_id,
            TaskEvent(
                status="input_required",
                input_required_text=sig.question_text,
                input_required_reason_code=sig.reason_code,
                input_required_data=sig.reason_data,
                **common,
            ),
        )
    except Exception as exc:
        log.exception("execute_task: task %s failed", task_id)
        error = {"type": type(exc).__name__, "message": str(exc)}
        if not await task_store.mark_failed(task.task_id, error):
            return
        await _broadcast(task.task_id, TaskEvent(status="failed", error=error, **common))

    # Reload to get the final terminal row (DB is source of truth) and fan out webhooks.
    final = await task_store.get_task(task.task_id)
    if final is not None and final.subscriber_endpoints:
        await _deliver_webhooks(final)

    # Push the completion into the thread when no in-turn wait owns it.
    # The Orchestrator summarizes a task it waited on; a second push would
    # duplicate that summary. Timeout and interrupted waits release ownership
    # so this push still delivers.
    if final is not None and final.thread_id and final.status in task_store.TERMINAL_STATUSES:
        if has_in_turn_consumer(final.task_id):
            from utils.logging_config import log_event

            log_event(
                log.name,
                logging.INFO,
                "completion_injection_skipped",
                {
                    "task.id": str(final.task_id),
                    "agent.name": final.agent_name,
                },
            )
            clear_in_turn_consumer(final.task_id)
        else:
            await _inject_completion_message(final)
            if in_turn_wait_released(final.task_id):
                clear_in_turn_release(final.task_id)


# =============================================================================
# Agent dispatch
# =============================================================================
# PBI 3.7.8: the orchestrator runs the real AG2 agent; other agent names
# continue to use the F3.5 stub workflow until their own F3.9+ scaffolds
# replace them. The dispatch table is intentionally a simple if/elif --
# at seven agents total a registry pattern would over-engineer it.

ORCHESTRATOR_AGENT_NAME = "orchestrator"

# Specialist agent names, tool lists, and runtimes live in
# ``services.specialist_agents`` and are re-imported above so
# existing ``task_executor.EXECUTION_AGENT_NAME`` / test and smoke
# imports keep working.

# =============================================================================
# HITL gate infrastructure — MOVED
# =============================================================================
# The `HitlGateRule` dataclass, rule list, matcher, enforcers, and
# publish-tool resolver now live in `services/hitl_gates.py`. That
# module is the single source of truth for HITL policy across the
# framework (Web UI, orchestrator delegation, A2A, SDK). Adding a new
# HITL gate is documented at `docs/agent-framework/hitl-configuration.md`.


def _load_orchestrator_config() -> dict:
    """Load the full orchestrator config.yaml (cached by config_loader)."""
    from utils import config_loader

    return config_loader.load_agent_config("orchestrator")


def _get_pipeline_config() -> dict:
    """Return the ``pipeline:`` section of the orchestrator config."""
    cfg = _load_orchestrator_config()
    pipeline = cfg.get("pipeline")
    return pipeline if isinstance(pipeline, dict) else {}


async def _dispatch_agent(task: task_store.AgentTask, common: dict) -> dict:
    """Route to the right runtime based on `task.agent_name`."""
    if task.agent_name == ORCHESTRATOR_AGENT_NAME:
        return await _run_orchestrator(task, common)
    if task.agent_name == EXECUTION_AGENT_NAME:
        return await _run_execution_agent(task, common)
    if task.agent_name == MONITORING_AGENT_NAME:
        return await _run_monitoring_agent(task, common)
    if task.agent_name == ANALYSIS_AGENT_NAME:
        return await _run_analysis_agent(task, common)
    if task.agent_name == REPORTING_AGENT_NAME:
        return await _run_reporting_agent(task, common)
    if task.agent_name == SCRIPT_AGENT_NAME:
        return await _run_script_agent(task, common)
    return await _run_stub_agent(task, common)


def _attach_a2a_project_context(payload: Any, user_message: Optional[str]) -> Optional[str]:
    """Resolve A2A project metadata and append a briefing to the prompt.

    Stores the composite context for ``delegate_to_specialist``. A missing
    or unknown project leaves the prompt unchanged.
    """
    from agents.orchestrator.agent import _caller_identity, set_project_context
    from services.resolvers.project_catalog import (
        ProjectNotFoundError,
        environment_name_from_payload,
        format_project_context_briefing,
        project_identifier_from_payload,
        resolve_project_context,
    )

    identifier = project_identifier_from_payload(payload)
    if not identifier:
        if _caller_identity.get("surface") != "web_ui":
            set_project_context(None)
        return user_message
    try:
        context = resolve_project_context(
            identifier,
            environment=environment_name_from_payload(payload),
            source="a2a.metadata",
        )
    except ProjectNotFoundError:
        log.warning(
            "A2A project '%s' is not in environments.yaml",
            identifier,
        )
        return user_message
    set_project_context(context)
    briefing = format_project_context_briefing(context)
    if not briefing:
        return user_message
    if user_message:
        return f"{user_message}\n\n{briefing}"
    return briefing


async def _run_orchestrator(task: task_store.AgentTask, common: dict) -> dict:
    """Run the real PerfPilot Orchestrator agent against the task payload.

    Behavior (PBI 3.7.8 + Decision 14):
      1. Resolve the A2A thread for this task. The thread label was
         resolved by `a2a_server` at request time and stored in
         `task.payload["_perfpilot_thread"]`. If absent (e.g. a legacy
         caller that bypasses the resolver), fall back to "no thread"
         single-turn behavior.
      2. Extract the user's message from the payload. Accepts
         `payload["text"]`, `payload["message"]`, or the whole payload
         as a fallback (whatever the caller sent gets stringified so the
         agent always receives a coherent prompt).
      3. Load prior conversation history for the thread (when known).
      4. Persist the new user message.
      5. Run one native ``agent.ask`` via ``_invoke_orchestrator()``.
         The orchestrator's four tools (``delegate_to_specialist``,
         ``check_task_status``, ``list_available_specialists``,
         ``request_human_approval``) run inside that turn. A per-turn
         observer starts specialist tasks created by
         ``delegate_to_specialist`` before the next model round so
         ``check_task_status`` sees them as running.
      6. Persist the assistant reply.
      7. Return a structured result dict the A2A response wraps verbatim,
         including the tool rounds audit trail and exit reason.

    A2A identity propagation: ``session_id``, ``thread_id``, and
    ``user_id`` from the parent orchestrator task are propagated to child
    specialist tasks via ContextVars (``agent_session_id_var``,
    ``agent_thread_id_var``, ``agent_user_id_var``).
    """
    from a2a_protocol.server.helpers.payload import (
        extract_resume_messages_from_payload,
        extract_thread_id_from_payload,
        extract_user_message_from_payload,
        resume_message_to_text,
    )

    thread_id = extract_thread_id_from_payload(task.payload)
    user_message = extract_user_message_from_payload(task.payload)
    user_message = _attach_a2a_project_context(task.payload, user_message)

    # A2A §6.3 resume messages — follow-up user turns appended to
    # payload["resume_messages"] by task_store.append_resume_message
    # when a client answers an input_required prompt. Extract their
    # text once so both the LLM context and the resolver see the new
    # content.
    resume_messages = extract_resume_messages_from_payload(task.payload)
    resume_texts: list[str] = []
    for rm in resume_messages:
        rm_text = resume_message_to_text(rm)
        if rm_text:
            resume_texts.append(rm_text)

    # Build the "effective" user text passed to the test_run_id
    # resolver so a resumed task that previously raised
    # TaskInputRequiredSignal(missing_test_run_id) can satisfy the
    # resolver on its next pass (the resume text typically carries the
    # test_run_id the user supplied).
    if resume_texts:
        if user_message:
            effective_user_text = user_message + "\n\n" + "\n\n".join(resume_texts)
        else:
            effective_user_text = "\n\n".join(resume_texts)
    else:
        effective_user_text = user_message

    # Phase markers so SSE consumers see liveness signals during a
    # potentially long LLM call.
    await _broadcast(task.task_id, TaskEvent(status="running", progress="loading_history", **common))

    history = await _load_thread_history_as_ag2_messages(thread_id) if thread_id else []

    if user_message and thread_id and not resume_texts:
        # Only persist the original user message on the first execution.
        # On resume, the original turn is already in conversation_store
        # from the previous pass, so we only persist the new resume
        # turns below.
        try:
            from stores import conversation_store

            await conversation_store.append_message(
                thread_id,
                agent_name="user",
                role="user",
                content={"text": user_message, "payload": task.payload},
            )
        except Exception:
            log.exception("_run_orchestrator: failed to persist user message; continuing")

    # Persist each resume turn to the conversation thread so later
    # history loads include the follow-up content and so the Web UI
    # renders a coherent transcript across turns.
    if resume_texts and thread_id:
        try:
            from stores import conversation_store

            for rm_text in resume_texts:
                await conversation_store.append_message(
                    thread_id,
                    agent_name="user",
                    role="user",
                    content={"text": rm_text, "payload": task.payload},
                )
        except Exception:
            log.exception("_run_orchestrator: failed to persist resume messages; continuing")

    messages_for_llm = list(history)
    if user_message and not resume_texts:
        # On the first pass, append the original user turn (history
        # does not yet contain it since persistence happens just above).
        messages_for_llm.append({"role": "user", "content": user_message})
    for rm_text in resume_texts:
        messages_for_llm.append({"role": "user", "content": rm_text})

    from services.helpers.a2a_surface import prepend_a2a_surface_briefing

    messages_for_llm = prepend_a2a_surface_briefing(
        messages_for_llm,
        _a2a_request_mode(task.payload),
    )

    await _broadcast(task.task_id, TaskEvent(status="running", progress="invoking_llm", **common))

    # Propagate the task owner's user_id, session_id, thread_id, and
    # request source into the orchestrator's tool execution context so
    # `delegate_to_specialist` can create child tasks with the correct
    # A2A identity chain. Setting source to "a2a" tells the orchestrator
    # to delegate via the A2A surface.
    from agents.orchestrator.agent import (
        agent_user_id_var,
        agent_thread_id_var,
        agent_session_id_var,
        agent_request_source_var,
        agent_task_id_var,
        agent_test_run_id_var,
    )
    agent_request_source_var.set("a2a")
    agent_task_id_var.set(str(task.task_id))

    # Mint/reuse test_run_id first, then persist Playwright specs.
    # persist_test_spec_from_parts is reuse-only and will skip if the
    # ID is not yet on the task or payload.
    from services.helpers.test_specs import resolve_test_run_id_then_persist_spec

    ensured_test_run_id = await resolve_test_run_id_then_persist_spec(
        task, effective_user_text, thread_id,
    )
    if ensured_test_run_id:
        agent_test_run_id_var.set(ensured_test_run_id)

    if task.session_id:
        agent_session_id_var.set(str(task.session_id))
        try:
            from stores import session_store as _ss
            _session = await _ss.get_session(task.session_id)
            if _session and _session.user_id:
                agent_user_id_var.set(_session.user_id)
        except Exception:
            log.debug("_run_orchestrator: could not resolve user_id from session; continuing")
    if thread_id:
        agent_thread_id_var.set(thread_id)

    try:
        assistant_text, raw_reply, tool_rounds, exit_reason, ctx_metrics = (
            await _invoke_orchestrator(
                messages_for_llm, task.task_id, common,
                payload=task.payload,
            )
        )
    except Exception as exc:
        log.exception("_run_orchestrator: LLM invocation failed")
        raise RuntimeError(f"Orchestrator agent invocation failed: {exc}") from exc

    if thread_id and assistant_text:
        try:
            from stores import conversation_store, thread_store

            await conversation_store.append_message(
                thread_id,
                agent_name=ORCHESTRATOR_AGENT_NAME,
                role="assistant",
                content={"text": assistant_text, "raw": raw_reply},
            )
            await thread_store.touch_thread(thread_id)
        except Exception:
            log.exception("_run_orchestrator: failed to persist assistant reply; continuing")

    result: dict = {
        "agent": ORCHESTRATOR_AGENT_NAME,
        "thread_id": thread_id,
        "messages_processed": len(messages_for_llm),
        "history_loaded": len(history),
        "reply_text": assistant_text,
        "reply_raw": raw_reply,
        "tool_rounds": tool_rounds,
        "total_rounds": len(tool_rounds),
        "exit_reason": exit_reason,
    }
    if ctx_metrics:
        result["context_tokens"] = ctx_metrics["context_tokens"]
        result["context_utilization_pct"] = ctx_metrics["context_utilization_pct"]
        result["context_limit"] = ctx_metrics["context_limit"]
    return result


def _format_prior_message(message: dict) -> str:
    """Render one stored thread row as a prompt line."""
    role = message.get("role")
    role_text = role if isinstance(role, str) and role else "user"
    body = message.get("content")
    body_text = body if isinstance(body, str) else str(body or "")
    return f"{role_text}: {body_text}"


def _orchestrator_turn_inputs(messages: list[dict]) -> tuple[str, tuple[str, ...]]:
    """Split thread rows into the current user text and earlier prompt lines.

    The last user-role row is the ``agent.ask`` message. Earlier rows, and
    any rows after that user turn, become prompt strings. Full native event
    history is a later change; this keeps the existing conversation rows.
    """
    last_user_index: int | None = None
    for index, message in enumerate(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            last_user_index = index
    if last_user_index is None:
        prior = [
            _format_prior_message(message)
            for message in messages
            if isinstance(message, dict)
        ]
        return "", tuple(prior)

    current = messages[last_user_index]
    content = current.get("content") if isinstance(current, dict) else ""
    user_prompt = content if isinstance(content, str) else str(content or "")
    prior_messages = [
        message
        for index, message in enumerate(messages)
        if index != last_user_index and isinstance(message, dict)
    ]
    return user_prompt, tuple(
        _format_prior_message(message) for message in prior_messages
    )


def _start_delegated_tasks(
    pending: list[UUID],
    *,
    task_id: Any,
    delegated_task_ids: list[UUID],
    proxy_sse_enabled: bool,
) -> None:
    """Start specialist tasks queued by ``delegate_to_specialist``.

    When ``proxy_specialist_sse`` is enabled, each child is registered so
    specialist events are forwarded to the orchestrator's SSE subscribers.
    """
    for pending_task_id in pending:
        log.info(
            "Orchestrator task %s: starting delegated specialist task %s",
            task_id, pending_task_id,
        )
        delegated_task_ids.append(pending_task_id)
        if proxy_sse_enabled:
            register_parent_task(pending_task_id, task_id)
        asyncio.create_task(execute_task(pending_task_id))


def _build_delegation_drain_observer(
    *,
    task_id: Any,
    delegated_task_ids: list[UUID],
    proxy_sse_enabled: bool,
    drain_pending_executions: Any,
) -> Any:
    """Build a per-turn observer that starts delegated tasks mid-turn.

    ``delegate_to_specialist`` appends child UUIDs to a module list. This
    observer drains that list when the matching tool result is published,
    before the next model round, so ``check_task_status`` sees the child
    as running.
    """
    from typing import cast

    from ag2.events import BaseEvent, Condition, ToolResultEvent
    from ag2.observers import BaseObserver
    from ag2.watch import EventWatch

    # Class-level field comparison builds a Condition. The field is
    # declared as its value type, so the checker sees a bool.
    delegation_result = cast(
        Condition,
        ToolResultEvent.name == "delegate_to_specialist",
    )

    class _DelegationDrainObserver(BaseObserver):
        def __init__(self) -> None:
            super().__init__(
                "orchestrator-delegation-drain",
                watch=EventWatch(delegation_result),
            )

        async def process(self, events: list[BaseEvent], ctx: Any) -> None:
            _start_delegated_tasks(
                drain_pending_executions(),
                task_id=task_id,
                delegated_task_ids=delegated_task_ids,
                proxy_sse_enabled=proxy_sse_enabled,
            )
            return None

    return _DelegationDrainObserver()


def _a2a_request_mode(payload: Any) -> Optional[str]:
    """Return ``send`` or ``streaming`` from an A2A payload, else ``None``.

    AG-UI calls do not set this. ``None`` means the in-turn wait polls.
    """
    if not isinstance(payload, dict):
        return None
    metadata = payload.get("metadata")
    if not isinstance(metadata, dict):
        return None
    raw = metadata.get("request_mode")
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    if cleaned in ("send", "streaming"):
        return cleaned
    return None


async def _invoke_orchestrator(
    messages: list[dict],
    task_id: Any,
    common: dict,
    *,
    payload: Optional[dict] = None,
) -> tuple[str, Any, list[dict], str, dict | None]:
    """Build a fresh orchestrator and run one native ``agent.ask``.

    One harness instance is built for this task and closed when the turn
    ends. The current user text is the ask message. Earlier thread rows
    are prompt strings. A delegation observer starts specialist tasks as
    soon as ``delegate_to_specialist`` publishes its result, and a final
    drain starts anything still queued after the turn.

    Args:
        messages: Role/content rows for this turn, including history.
        task_id: The orchestrator's own task UUID (for SSE broadcasts).
        common: SSE broadcast fields (task_id, session_id, etc.).

    Returns:
        Tuple of (reply_text, raw_reply, tool_rounds_audit, exit_reason,
        final_context_metrics).

    Raises:
        RuntimeError: when the orchestrator config disables the agent.
    """
    import sys

    from utils.paths import get_framework_dir
    framework_dir = get_framework_dir()
    if str(framework_dir) not in sys.path:
        sys.path.insert(0, str(framework_dir))

    from agents.orchestrator.agent import (
        build_orchestrator,
        drain_pending_executions,
        set_request_mode,
    )

    agent = await asyncio.to_thread(build_orchestrator)
    if isinstance(agent, dict):
        raise RuntimeError(
            f"{ORCHESTRATOR_AGENT_NAME} is disabled in its config."
        )

    from core.agent_harness import load_harness_settings
    from services.helpers.token_context_window import resolve_context_budget_for_agent
    from utils import config_loader

    orch_config = config_loader.load_agent_config("orchestrator")
    # The harness enforces loop limits and the prompt budget. These reads
    # only label SSE progress and fill the envelope's context fields.
    harness_settings = load_harness_settings("orchestrator")
    context_budget = resolve_context_budget_for_agent("orchestrator")
    proxy_sse_enabled = bool(orch_config.get("proxy_specialist_sse", True))
    delegated_task_ids: list[UUID] = []
    observer = _build_delegation_drain_observer(
        task_id=task_id,
        delegated_task_ids=delegated_task_ids,
        proxy_sse_enabled=proxy_sse_enabled,
        drain_pending_executions=drain_pending_executions,
    )
    # Durable native event history: a per-turn observer records this
    # orchestrator turn's non-transient AG2 events to agent_stream_events,
    # keyed by the A2A context id derived from the payload. None for a
    # stateless request. `_run_native_agent` flushes it after `agent.ask`.
    from a2a_protocol.server.utils.event_history import build_a2a_event_observer

    event_observer = build_a2a_event_observer(payload)
    extra_observers = (
        (observer,) if event_observer is None else (observer, event_observer)
    )
    user_prompt, prior_prompt = _orchestrator_turn_inputs(messages)
    request_mode = _a2a_request_mode(payload)
    set_request_mode(request_mode)

    try:
        reply_text, raw_reply, tool_rounds, exit_reason, ctx_metrics = (
            await _run_native_agent(
                agent,
                user_prompt=user_prompt,
                secrets_hint=None,
                extra_prompt=prior_prompt,
                extra_observers=extra_observers,
                task_id=task_id,
                common=common,
                agent_name=ORCHESTRATOR_AGENT_NAME,
                max_tool_rounds=harness_settings.max_tool_rounds,
                context_budget=context_budget,
            )
        )
    finally:
        set_request_mode(None)
        try:
            from core.base_agent import aclose_agent

            await aclose_agent(agent)
        except Exception:
            log.warning("Failed to close orchestrator agent", exc_info=True)
        _start_delegated_tasks(
            drain_pending_executions(),
            task_id=task_id,
            delegated_task_ids=delegated_task_ids,
            proxy_sse_enabled=proxy_sse_enabled,
        )

    # SendStreamingMessage keeps the parent task running only for children
    # the in-turn wait did not already handle. A consumed or released child
    # is skipped with no extra sleep. SendMessage does not enter this loop.
    # A2A v1.0.0 closes the stream when this parent task is terminal; it does
    # not require the server to wait for child tasks.
    wait_enabled = bool(orch_config.get("streaming_wait_for_specialists", True))
    poll_interval = float(
        orch_config.get("streaming_wait_poll_interval_seconds", 5)
    )

    if (
        request_mode == "streaming"
        and wait_enabled
        and delegated_task_ids
    ):
        from a2a_protocol.server.helpers.wait import SETTLED_STATUSES

        pending: list[UUID] = []
        for child_id in delegated_task_ids:
            if has_in_turn_consumer(child_id) or in_turn_wait_released(child_id):
                continue
            child = await task_store.get_task(child_id)
            if child is None or child.status in SETTLED_STATUSES:
                continue
            pending.append(child_id)

        if pending:
            log.info(
                "Orchestrator task %s: streaming mode — waiting for %d "
                "delegated task(s) the in-turn wait did not handle",
                task_id, len(pending),
            )
            await _broadcast(
                task_id,
                TaskEvent(
                    status="running",
                    progress="waiting_for_specialists",
                    result={"delegated_task_ids": [str(t) for t in pending]},
                    **common,
                ),
            )

            remaining = set(pending)
            while remaining:
                await asyncio.sleep(poll_interval)
                settled = set()
                for child_id in remaining:
                    child = await task_store.get_task(child_id)
                    if child is None or child.status in SETTLED_STATUSES:
                        settled.add(child_id)
                remaining -= settled

            log.info(
                "Orchestrator task %s: %d delegated task(s) left to the "
                "post-turn wait have settled",
                task_id, len(pending),
            )

    for child_id in delegated_task_ids:
        if in_turn_wait_released(child_id):
            clear_in_turn_release(child_id)

    return reply_text, raw_reply, tool_rounds, exit_reason, ctx_metrics


async def _load_thread_history_as_ag2_messages(thread_id: str) -> list[dict]:
    """Load conversation_messages for ``thread_id`` as role/content rows.

    Each row's ``content.text`` becomes the message content. Non-string
    payloads are stringified so the prompt never sees None.
    """
    from stores import conversation_store

    rows = await conversation_store.list_for_thread(thread_id, limit=200, ascending=True)
    shaped: list[dict] = []
    for row in rows:
        text = _coerce_message_text(row.content)
        # Stored roles are system, user, assistant, or tool.
        # conversation_store.VALID_ROLES already checked them on insert.
        shaped.append({"role": row.role, "content": text})
    return shaped


def _coerce_message_text(content: Any) -> str:
    """Extract a string body from a JSONB conversation_messages.content row."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if isinstance(content.get("text"), str):
            return content["text"]
        if isinstance(content.get("content"), str):
            return content["content"]
        return json.dumps(content)
    return str(content)



# =============================================================================
# Webhook delivery (Pattern 3 from V2 Section 14.2)
# =============================================================================

async def _deliver_webhooks(task: task_store.AgentTask) -> None:
    """POST the final task body to each subscriber URL with retry/backoff."""
    import httpx

    body = {
        "task_id": str(task.task_id),
        "session_id": str(task.session_id) if task.session_id else None,
        "external_session_id": task.external_session_id,
        "agent_name": task.agent_name,
        "status": task.status,
        "result": task.result,
        "error": task.error,
        "submitted_at": task.submitted_at.isoformat() if task.submitted_at else None,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
    }

    async with httpx.AsyncClient(timeout=WEBHOOK_TIMEOUT_SECONDS) as client:
        for url in task.subscriber_endpoints or []:
            await _post_with_retry(client, url, body, task.task_id)


async def _post_with_retry(client: Any, url: str, body: dict, task_id: UUID) -> None:
    delay = WEBHOOK_BACKOFF_BASE_SECONDS
    for attempt in range(1, WEBHOOK_RETRY_ATTEMPTS + 1):
        try:
            response = await client.post(url, json=body, headers={"X-Task-Id": str(task_id)})
            if response.status_code < 500:
                # 2xx = success; 4xx = caller's mistake, no point retrying.
                if response.status_code >= 400:
                    log.warning(
                        "Webhook %s returned %d for task %s; not retrying (4xx).",
                        url, response.status_code, task_id,
                    )
                else:
                    log.info("Webhook %s delivered task %s (%d).", url, task_id, response.status_code)
                return
            log.warning(
                "Webhook %s returned %d for task %s (attempt %d/%d).",
                url, response.status_code, task_id, attempt, WEBHOOK_RETRY_ATTEMPTS,
            )
        except Exception as exc:
            log.warning(
                "Webhook %s raised %s for task %s (attempt %d/%d): %s",
                url, type(exc).__name__, task_id, attempt, WEBHOOK_RETRY_ATTEMPTS, exc,
            )
        if attempt < WEBHOOK_RETRY_ATTEMPTS:
            await asyncio.sleep(delay)
            delay *= 2  # exponential backoff
    log.error("Webhook %s exhausted %d attempts for task %s.", url, WEBHOOK_RETRY_ATTEMPTS, task_id)


