"""PerfPilot Script Agent factory.

The script-agent owns the JMeter-script lifecycle: convert
HAR/Swagger/Playwright captures to JMX, edit and analyze scripts,
run smoke tests, and publish scripts to version control. Repairs after a
failed smoke run in the script-repair-agent, which this agent invokes as
an AG2 subagent tool (``repair_jmeter_script``).

MCP collaboration (auto-discovered at build time):

1. JMeter MCP (via gateway, ``jmeter_*``) — JMX creation, editing,
   component manipulation, smoke testing, HAR/Swagger conversion,
   correlation, network traffic capture/analysis. Code-based (single
   attempt, no retry).

2. GitHub MCP (via gateway, ``github_*``) — Push generated JMX (and
   optional data files) to a repo/branch/path chosen by the caller.
   Idempotent branch create; per-request token supported for the
   Web UI encrypted-session path.

3. PerfMemory MCP (via gateway, ``perfmemory_*``) — Past issues and
   the fixes that cleared them. The script-repair-agent searches with
   the failing sampler and error, then records the attempt. This agent
   does not open its own debug session.

4. Playwright MCP (direct connection, ``browser_*``) — Browser
   automation for live network capture driven by test specification
   files. The Playwright MCP container (Microsoft ``playwright-mcp``)
   runs as a separate service and the script-agent connects directly
   to it (not through the gateway).

Heavy imports live inside the functions that need them so this module
is cheap to import in smoke tests.

NOTE: This module deliberately does NOT use ``from __future__ import
annotations``.
"""

import logging
import os
import pathlib

logger = logging.getLogger(__name__)

_AGENT_DIR = pathlib.Path(__file__).resolve().parent

GATEWAY_MCP_NAMESPACES = ["jmeter", "github", "perfmemory"]
PLAYWRIGHT_MCP_NAMESPACE = ["browser"]

REPAIR_AGENT_FOLDER = "script-repair-agent"
REPAIR_TOOL_NAME = "repair_jmeter_script"
_REPAIR_TOOL_DESCRIPTION = (
    "Repair an existing JMeter script that failed its smoke test. Runs the "
    "script-repair-agent as a subagent: smoke to the first failing sampler, "
    "search PerfMemory, apply one fix per iteration, and re-test, up to four "
    "iterations. Returns status (PASS, FAIL, or stopped), the JMX path, each "
    "iteration's change, the last failure, and the PerfMemory outcome. Call "
    "only when the user asked for a fix. In `context`, pass the test_run_id, "
    "the JMX path, the failing samplers and log summary from the last smoke, "
    "and the application name and environment when known. A repair can take "
    "many minutes."
)

# Playwright MCP endpoint resolution:
#   1. PLAYWRIGHT_MCP_URL env var (operator override)
#   2. Docker internal: http://playwright-mcp:8931 (when PERFPILOT_DOCKER=true)
#   3. Local default: http://localhost:8931
_DEFAULT_PLAYWRIGHT_URL_DOCKER = "http://playwright-mcp:8931/mcp"
_DEFAULT_PLAYWRIGHT_URL_LOCAL = "http://localhost:8931/mcp"


def _resolve_playwright_url(agent_config: dict) -> str | None:
    """Resolve the Playwright MCP endpoint URL.

    Returns None if Playwright is explicitly disabled in config.
    """
    playwright_cfg = agent_config.get("playwright_mcp", {})
    if not playwright_cfg.get("enabled", True):
        return None

    # Explicit env var takes priority
    env_url = os.environ.get("PLAYWRIGHT_MCP_URL")
    if env_url:
        return env_url

    # Config file override
    cfg_url = playwright_cfg.get("endpoint")
    if cfg_url:
        return cfg_url

    # Auto-detect Docker vs local
    from utils.paths import is_docker
    if is_docker():
        return _DEFAULT_PLAYWRIGHT_URL_DOCKER
    return _DEFAULT_PLAYWRIGHT_URL_LOCAL


def build_script_agent(
    stateful_client_holder: dict | None = None,
    test_run_id: str | None = None,
):
    """Construct and return the PerfPilot Script Agent.

    Args:
        stateful_client_holder: Optional mutable dict
            ``{"client": Client | None}`` for Playwright browser tools.
            When provided, ``browser_*`` tools use the shared persistent
            client instead of per-call connections, preserving browser
            state across turns. When ``None`` (default), all tools use
            per-call connections.
        test_run_id: Active test run id, forwarded to the repair subagent so
            its read-only, run-scoped filesystem toolkit is scoped to the same
            run's artifact folder. ``None`` leaves the repair without those
            tools. This agent's own filesystem tools are attached by the
            per-task runner, not here.

    Returns a native ``ag2.Agent`` with:
    - JMeter, GitHub, and PerfMemory MCP tools from the gateway
    - Playwright MCP tools from the Playwright container, when enabled

    ``force_tool_choice`` remains in the agent config. Native model
    configs keep tool choice on the provider object that
    ``create_agent`` owns (present on the OpenAI config, absent on the
    Anthropic config). The committed example leaves the flag false, so
    this factory does not apply it.
    """
    from core.agent_harness import build_agent_harness
    from core.base_agent import create_agent, load_agent_definition

    definition = load_agent_definition(_AGENT_DIR)
    harness = build_agent_harness(definition.name)
    agent = create_agent(definition, **harness.agent_kwargs())
    if isinstance(agent, dict):
        logger.info("script-agent is disabled in its config")
        return agent

    agent_config = definition.config

    # Register JMeter tools (via gateway)
    jmeter_count = _register_gateway_tools(agent)

    # Register Playwright tools (direct connection)
    playwright_url = _resolve_playwright_url(agent_config)
    playwright_count = 0
    if playwright_url:
        playwright_count = _register_playwright_tools(
            agent, playwright_url, stateful_client_holder,
        )

    repair_registered = _register_repair_subagent(agent, test_run_id)

    total = jmeter_count + playwright_count
    logger.info(
        "script-agent built — %d gateway tools (%s) + %d Playwright tools = %d total; "
        "%s subagent tool %s",
        jmeter_count, ", ".join(GATEWAY_MCP_NAMESPACES),
        playwright_count, total,
        REPAIR_TOOL_NAME, "registered" if repair_registered else "not registered",
    )
    return agent


def _register_repair_subagent(agent, test_run_id=None) -> bool:
    """Register the script-repair-agent as an AG2 subagent tool.

    ``Agent.as_tool`` runs the repair inside the tool call, so a repair of
    several smoke-and-fix iterations returns its result to this agent's
    turn. The subagent is built with this agent's model config, so the
    ``aclose_agent`` call at the end of the task releases the shared
    provider. ``test_run_id`` is forwarded so the repair's read-only,
    run-scoped filesystem toolkit is scoped to the same run. A build failure
    is logged and leaves the script-agent usable without the tool.
    """
    import importlib.util

    module_path = _AGENT_DIR.parent / REPAIR_AGENT_FOLDER / "agent.py"
    try:
        spec = importlib.util.spec_from_file_location(
            "agents_script_repair_agent_dynamic", module_path,
        )
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot build a module spec for {module_path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        repair_agent = module.build_script_repair_agent(
            config=agent.config, test_run_id=test_run_id,
        )
    except Exception:
        logger.warning(
            "script-repair-agent could not be built; %s not registered",
            REPAIR_TOOL_NAME, exc_info=True,
        )
        return False

    if isinstance(repair_agent, dict):
        logger.info("script-repair-agent is disabled; %s not registered", REPAIR_TOOL_NAME)
        return False

    agent.add_tool(
        repair_agent.as_tool(name=REPAIR_TOOL_NAME, description=_REPAIR_TOOL_DESCRIPTION),
    )
    return True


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
    else:
        return asyncio.run(
            register_mcp_tools_on_agent(agent, gateway_url, GATEWAY_MCP_NAMESPACES),
        )


def _register_playwright_tools(
    agent,
    playwright_url: str,
    stateful_client_holder: dict | None = None,
) -> int:
    """Auto-discover and register Playwright browser tools (direct connection).

    When ``stateful_client_holder`` is provided, ``browser_*`` tools are
    registered with a shared persistent client wrapper instead of the
    default per-call connection wrapper.
    """
    import asyncio

    from services.mcp_tool_registry import register_mcp_tools_on_agent

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    coro = register_mcp_tools_on_agent(
        agent, playwright_url, PLAYWRIGHT_MCP_NAMESPACE,
        stateful_client_holder=stateful_client_holder,
    )

    if loop and loop.is_running():
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(asyncio.run, coro)
            return future.result(timeout=30)
    else:
        return asyncio.run(coro)
