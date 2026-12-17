"""PerfPilot Script Repair Agent factory.

Builds a native ``ag2.Agent`` that repairs an existing JMeter script after
a failed smoke test. It smoke-tests to the first failing sampler, applies
one fix per iteration, and records each attempt in PerfMemory. Tools come
from the gateway (``jmeter_*``, ``perfmemory_*``); the procedure is the
``repair-jmeter-script`` skill in this folder.

The script-agent runs this agent as an AG2 subagent tool
(``Agent.as_tool``), so a repair runs inside the script-agent's task and
returns its result there. The agent is not in ``KNOWN_AGENTS``, so the
orchestrator cannot list or delegate to it.

This module does not use ``from __future__ import annotations``. Native
tool registration introspects live annotations.
"""

import logging
import pathlib

logger = logging.getLogger(__name__)

_AGENT_DIR = pathlib.Path(__file__).resolve().parent

AGENT_NAME = "script-repair-agent"
GATEWAY_MCP_NAMESPACES = ["jmeter", "perfmemory"]


def build_script_repair_agent(config=None, test_run_id=None):
    """Construct and return the PerfPilot Script Repair Agent.

    Args:
        config: Optional pre-built ``ModelConfig``. The script-agent passes
            its own, so the subagent shares the parent's LLM provider and
            the parent's ``aclose_agent`` releases it. When ``None``, the
            factory builds and retains a provider from this folder's
            ``llm_provider`` block.
        test_run_id: Active test run id. When set and the run's artifact
            folder exists, a read-only, run-scoped filesystem toolkit
            (``find_files`` / ``read_file``) is attached. ``None`` or a
            missing folder leaves the agent without those tools.

    Returns:
        A native ``ag2.Agent``, or the disabled-marker dict when the
        agent's config sets ``enabled: false``. If the gateway is
        unreachable, the agent is still returned with no MCP tools.
    """
    from core.agent_harness import build_agent_harness
    from core.base_agent import create_agent, load_agent_definition

    definition = load_agent_definition(_AGENT_DIR)
    harness = build_agent_harness(definition.name)
    agent = create_agent(definition, config=config, **harness.agent_kwargs())
    if isinstance(agent, dict):
        logger.info("%s is disabled in its config", AGENT_NAME)
        return agent

    tool_count = _register_gateway_tools(agent)

    from services.filesystem_tools import register_run_filesystem_tools

    fs_count = register_run_filesystem_tools(agent, test_run_id)
    logger.info(
        "%s built — %d gateway tools (%s) + %d filesystem tools",
        AGENT_NAME, tool_count, ", ".join(GATEWAY_MCP_NAMESPACES), fs_count,
    )
    return agent


def _register_gateway_tools(agent) -> int:
    """Auto-discover and register gateway MCP tools from the configured namespaces."""
    import asyncio

    from services.mcp_client import resolve_gateway_url
    from services.mcp_tool_registry import register_mcp_tools_on_agent

    gateway_url = resolve_gateway_url()

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                asyncio.run,
                register_mcp_tools_on_agent(agent, gateway_url, GATEWAY_MCP_NAMESPACES),
            )
            return future.result(timeout=30)
    return asyncio.run(
        register_mcp_tools_on_agent(agent, gateway_url, GATEWAY_MCP_NAMESPACES),
    )
