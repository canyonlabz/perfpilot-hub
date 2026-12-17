"""Read-only, run-scoped artifact filesystem access for specialist agents.

Attaches AG2's ``FilesystemToolkit`` in read-only mode, scoped to a single
test run's artifact folder (``<artifacts_base>/<test_run_id>/``), so an agent
can discover which files exist (``find_files``) and read one (``read_file``)
without any write/delete capability and without reaching another run's folder.

Scoping rules:
    * No ``test_run_id`` -> no tools attached (returns 0).
    * The run folder must already exist. This module never creates it and never
      mints an id; a missing folder for a known id is a no-op (returns 0) logged
      at DEBUG, since existing code owns folder creation.

The toolkit's own path-traversal guard rejects any path or glob that escapes
the scoped base directory, so one run cannot read another run's artifacts.
Per-call execution is captured by ``ToolTraceMiddleware`` (``tool_call_traces``)
like every other agent tool; this module adds only a DEBUG registration log.

The heavy ``ag2`` import is deferred into the function so this module stays
cheap to import. This module does not use ``from __future__ import annotations``
to stay consistent with the native-tool modules that introspect annotations.
"""

import logging

logger = logging.getLogger(__name__)

# Specialist agents granted the read-only artifact toolkit. ``_run_mcp_specialist_agent``
# attaches the tools for any agent in this set after the per-task build. The
# execution-agent is included because its intent-based delegation (no ``tool``
# field) runs through that same runner. ``script-repair-agent`` is built as a
# subagent of ``script-agent`` (not via the runner), so it registers the tools
# from its own factory; it is listed here for documentation.
FILESYSTEM_READ_AGENTS = frozenset(
    {
        "execution-agent",
        "script-agent",
        "script-repair-agent",
        "analysis-agent",
        "reporting-agent",
    }
)


def register_run_filesystem_tools(agent, test_run_id) -> int:
    """Attach read-only, run-scoped ``read_file`` + ``find_files`` tools.

    Args:
        agent: A native ``ag2.Agent`` exposing ``add_tool`` and ``name``.
        test_run_id: The active test run id. When falsy, or when the run's
            artifact folder does not already exist, no tools are attached.

    Returns:
        The number of tools attached (``0`` or ``2``). Never raises: any
        failure is logged and returns ``0`` so the agent still functions.
    """
    from utils.logging_config import log_event
    from utils.paths import get_artifacts_base

    agent_name = getattr(agent, "name", None)

    if not test_run_id or not str(test_run_id).strip():
        log_event(
            "agent.filesystem_tools",
            logging.DEBUG,
            "filesystem tools skipped: no test_run_id",
            attributes={"agent": agent_name},
        )
        return 0

    run_id = str(test_run_id).strip()
    base = get_artifacts_base() / run_id

    if not base.is_dir():
        # Do not create the folder and do not mint an id. A missing folder for a
        # known id means upstream has not created it yet (normal for a brand-new
        # script-creation turn) or a bigger bug; either way, degrade gracefully.
        log_event(
            "agent.filesystem_tools",
            logging.DEBUG,
            "filesystem tools skipped: run folder does not exist",
            attributes={
                "agent": agent_name,
                "test_run_id": run_id,
                "base_path": str(base),
            },
        )
        return 0

    try:
        from ag2.tools.toolkits import FilesystemToolkit

        fs = FilesystemToolkit(base_path=base, read_only=True)
        agent.add_tool(fs.read_file())
        agent.add_tool(fs.find_files())
    except Exception:
        logger.warning(
            "filesystem tools not attached for %s (test_run_id=%s)",
            agent_name,
            run_id,
            exc_info=True,
        )
        return 0

    log_event(
        "agent.filesystem_tools",
        logging.DEBUG,
        "filesystem tools attached (read-only, run-scoped)",
        attributes={
            "agent": agent_name,
            "test_run_id": run_id,
            "base_path": str(base),
            "tools": "read_file,find_files",
        },
    )
    return 2
