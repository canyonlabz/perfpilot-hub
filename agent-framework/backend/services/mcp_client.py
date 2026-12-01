"""FastMCP StreamableHTTP client for the PerfPilot Hub gateway-mcp.

Each agent uses this module to reach MCP tools (BlazeMeter, JMeter, Datadog,
PerfAnalysis, PerfReport, Confluence, PerfMemory, MSTeams, SharePoint)
through the `gateway-mcp` aggregator at `http://localhost:8888/mcp/` (local)
or whatever URL `GATEWAY_MCP_URL` resolves to (production). The script-agent
additionally reaches the Microsoft Playwright MCP container via the
separate URL resolved by `resolve_playwright_url()`.

Two namespace-filter layers protect agents from invoking tools they should
not see:

  1. The agent's `mcp_tools.allowed_namespaces` list in its per-agent
     `config.yaml` declares the prefixes the agent may use (for example
     `["blazemeter", "jmeter"]` for the execution-agent). The orchestrator
     uses `["*"]` to see everything.
  2. `MCPClient.call_tool()` enforces the allowlist on every invocation,
     raising `PermissionError` if a tool name falls outside the agent's
     declared namespaces. `MCPClient.list_tools()` likewise hides
     out-of-namespace tools from the catalog returned to the LLM.

This is a security and clarity boundary, not a hard protocol restriction
(any client process with the gateway URL can call any mounted tool). See
V2 doc Section 13.

Status:
    F3.2 - URL resolution, namespace filtering helper, public API skeleton
        (real client raised `NotImplementedError`).
    F3.7 - status update; client still skeletonized (orchestrator did not
        yet need MCP).
    F3.8.2 (this commit) - real FastMCP `StreamableHttpTransport` wiring.
        Adds `MCPClient` async context manager with cached `list_tools()`
        and allowlist-enforced `call_tool()`. Adds the
        `smoke_test_mcp_client.py` connectivity smoke.
    F3.13 - planned: auth header propagation (gateway-mcp auth surface)
        and OpenTelemetry span hooks.

Heavy imports (`fastmcp`) are deferred into the methods that need them so
this module can be imported in environments without FastMCP installed
(structural smoke test, IDE indexing, etc.).
"""

import logging
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable
from uuid import UUID

log = logging.getLogger(__name__)
_LOGGER_NAME = "services.mcp_client"

DEFAULT_GATEWAY_URL = "http://localhost:8888/mcp/"
DEFAULT_PLAYWRIGHT_URL = "http://localhost:8931/mcp"

# FastMCP namespace separator. `gateway.mount(..., namespace="blazemeter")`
# in `gateway-mcp/gateway.py` prefixes every tool from blazemeter-mcp with
# `blazemeter_`. The same convention applies to every other mounted MCP.
# Filter and allowlist checks key off this separator.
NAMESPACE_SEPARATOR = "_"


@dataclass(frozen=True)
class McpClientConfig:
    """Connection configuration for a per-agent MCP client.

    Attributes:
        gateway_url: HTTP endpoint of the PerfPilot Hub gateway. Must end
            with a path that the gateway's FastMCP HTTP transport serves
            the MCP protocol on (default `/mcp/`).
        allowed_namespaces: Tuple of namespace prefixes (for example
            `("blazemeter", "jmeter")`) that this client may invoke.
            Bare-form ("blazemeter") and underscored-form ("blazemeter_")
            are both accepted; the comparison helper appends the
            `NAMESPACE_SEPARATOR` automatically when needed. The
            single-element tuple `("*",)` allows everything
            (orchestrator-only convention).
    """

    gateway_url: str
    allowed_namespaces: tuple[str, ...]


def resolve_gateway_url() -> str:
    """Resolve the gateway-mcp URL.

    Priority:
        1. `GATEWAY_MCP_URL` environment variable
        2. `DEFAULT_GATEWAY_URL` (loopback for local dev)
    """
    return os.environ.get("GATEWAY_MCP_URL", DEFAULT_GATEWAY_URL)


def resolve_playwright_url() -> str:
    """Resolve the Microsoft Playwright MCP URL.

    Used only by the script-agent. Other agents must not call this.
    """
    return os.environ.get("PLAYWRIGHT_MCP_URL", DEFAULT_PLAYWRIGHT_URL)


def build_client_config(allowed_namespaces: Iterable[str]) -> McpClientConfig:
    """Construct an `McpClientConfig` from an agent's `allowed_namespaces`.

    Args:
        allowed_namespaces: Iterable of namespace prefixes from the agent's
            `config.yaml -> mcp_tools.allowed_namespaces`. Duplicates are
            deduplicated and ordering is made deterministic for
            reproducibility (cache hits, log readability).

    Returns:
        Frozen `McpClientConfig` ready to pass to `MCPClient(config)` or
        `create_mcp_client(config)`.
    """
    namespaces = tuple(sorted({n.strip() for n in allowed_namespaces if n and n.strip()}))
    if not namespaces:
        log.warning(
            "build_client_config received an empty allowed_namespaces list; "
            "the resulting client will expose no tools to the LLM"
        )
    return McpClientConfig(
        gateway_url=resolve_gateway_url(),
        allowed_namespaces=namespaces,
    )


# =============================================================================
# Namespace allowlist helpers
# =============================================================================

def _normalize_prefix(namespace: str) -> str:
    """Return `namespace` with `NAMESPACE_SEPARATOR` appended if missing.

    Accepts both bare-form (`"blazemeter"`) and already-suffixed
    (`"blazemeter_"`) namespace declarations. The two are equivalent.
    """
    if namespace == "*":
        return namespace
    return namespace if namespace.endswith(NAMESPACE_SEPARATOR) else namespace + NAMESPACE_SEPARATOR


def is_tool_allowed(tool_name: str, allowed_namespaces: tuple[str, ...]) -> bool:
    """Return True if `tool_name` falls inside any of the allowed namespaces.

    Uses `<ns>_` prefix matching so `"blazemeter"` allows
    `"blazemeter_start_test"` but does NOT accidentally allow
    `"blazemetersomething"` (rare edge case, but worth closing).
    """
    if not allowed_namespaces:
        return False
    if "*" in allowed_namespaces:
        return True
    if not tool_name:
        return False
    for ns in allowed_namespaces:
        if tool_name.startswith(_normalize_prefix(ns)):
            return True
    return False


def filter_tools(
    tool_catalog: list,
    allowed_namespaces: tuple[str, ...],
) -> list:
    """Filter the gateway's full tool catalog to only the allowed namespaces.

    Tool names follow the convention `<namespace>_<tool_name>`, for example
    `blazemeter_start_test` or `jmeter_analyze_jmeter_log`, established by
    `gateway-mcp/gateway.py::gateway.mount(..., namespace="<ns>")`.

    Args:
        tool_catalog: Full list of tools returned by `Client.list_tools()`.
            Each entry may be an `mcp.types.Tool` object (with `.name`) or
            a dict containing a `"name"` key; both shapes are accepted.
        allowed_namespaces: Tuple of allowed prefixes; `("*",)` for "all".

    Returns:
        Filtered list, preserving original tool order.
    """
    if not allowed_namespaces:
        return []
    if "*" in allowed_namespaces:
        return list(tool_catalog)

    filtered: list = []
    for tool in tool_catalog:
        tool_name = _tool_name(tool)
        if tool_name and is_tool_allowed(tool_name, allowed_namespaces):
            filtered.append(tool)
    return filtered


def _tool_name(tool: Any) -> str | None:
    """Extract the tool `.name` regardless of whether `tool` is an SDK object or a dict."""
    if hasattr(tool, "name"):
        return getattr(tool, "name")
    if isinstance(tool, dict):
        return tool.get("name")
    return None


# =============================================================================
# Web-UI hop (JWT, binding preflight, redact). A2A leaves surface unset.
# =============================================================================

_SECRET_KEYS = frozenset({
    "token", "user_id", "api_key", "api_secret", "app_key",
    "password", "authorization", "pat", "secret",
})


class McpPreflightError(Exception):
    """Web-UI BYOT binding or JWT missing. Do not call the MCP."""


def _normalize_task_id(task_id: object) -> str | None:
    if task_id is None:
        return None
    text = str(task_id).strip()
    return text or None


def _context_option_name() -> str:
    try:
        from ag2.utils import CONTEXT_OPTION_NAME
    except Exception:
        return "__ctx__"
    return CONTEXT_OPTION_NAME


def task_id_from_tool_args(args: dict | None) -> str | None:
    """Read ``task_id`` off the in-process AG2 run object, if present.

    ``agent.ask(..., variables={"task_id": ...})`` copies that variable onto
    the run context. The tool wrapper receives the context under the reserved
    keyword and must drop the object before any gateway call. This reads the
    task id only. It does not read or write a user id.
    """
    if not isinstance(args, dict):
        return None
    ctx = args.get(_context_option_name())
    variables = getattr(ctx, "variables", None)
    getter = getattr(variables, "get", None)
    if not callable(getter):
        return None
    return _normalize_task_id(getter("task_id"))


def _caller_field(key: str) -> Any:
    try:
        from agents.orchestrator.agent import _caller_identity
    except Exception:
        return None
    return _caller_identity.get(key)


def _is_web_ui() -> bool:
    return _caller_field("surface") == "web_ui"


def _web_ui_user_id() -> str | None:
    value = _caller_field("user_id")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _byot_name(tool_name: str) -> str | None:
    from services.settings_catalog import INTEGRATION_COMPONENTS

    if not tool_name or "_" not in tool_name:
        return None
    prefix = tool_name.split("_", 1)[0]
    return prefix if prefix in INTEGRATION_COMPONENTS else None


def redact_tool_args(args: dict | None) -> dict:
    """Copy args with secret-like values replaced. Never logs the original."""
    if not isinstance(args, dict):
        return {}
    return {
        key: ("***" if str(key).lower() in _SECRET_KEYS else value)
        for key, value in args.items()
    }


def _strip_secret_kwargs(args: dict | None) -> dict:
    if not isinstance(args, dict):
        return {}
    return {
        key: value
        for key, value in args.items()
        if str(key).lower() not in _SECRET_KEYS
    }


def _strip_injected_run_context(args: dict | None) -> dict:
    """Drop the agent framework's injected run context before an MCP call.

    AG2 1.3.x injects its run context (an object holding the live, non-
    serializable event stream) into every tool invocation under a reserved
    keyword. A tool that declares a context-typed parameter absorbs it; the
    generic ``**kwargs`` MCP wrappers in ``mcp_tool_registry`` do not, so the
    object lands in ``kwargs``. Forwarding it to the gateway makes the MCP
    request serialization fail (the stream object is not JSON-serializable).

    This run context is an agent-process concept and must never cross the MCP
    wire: the protocol carries only the JSON arguments that match a tool's
    input schema. (The MCP server injects its own, separate request/session
    context into the tool implementation on its side; the two are unrelated.)
    The reserved keyword name is imported from the agent framework so it tracks
    the installed version rather than being hardcoded here.
    """
    if not isinstance(args, dict):
        return {}
    try:
        from ag2.utils import CONTEXT_OPTION_NAME
    except Exception:
        CONTEXT_OPTION_NAME = "__ctx__"
    return {key: value for key, value in args.items() if key != CONTEXT_OPTION_NAME}


@dataclass(frozen=True)
class _TaskCaller:
    """Whether a task's session is Web-UI, and that session's owner.

    ``user_id`` is ``auth.owner_of_task`` when ``web_ui`` is true and the
    session row has an owner. It is never taken from the process-wide
    caller slot.
    """

    web_ui: bool
    user_id: str | None


def _log_identity(
    body: str,
    task_id: str | None = None,
    *,
    level: int = logging.WARNING,
    exception_type: str | None = None,
) -> None:
    """Record an identity event. Attributes carry no user id, token, or PAT."""
    from utils.logging_config import log_event

    attributes: dict[str, str] = {}
    if task_id:
        attributes["mcp.task_id"] = task_id
    if exception_type:
        attributes["exception.type"] = exception_type
    log_event(_LOGGER_NAME, level, body, attributes)


async def _task_caller(task_id: str | None) -> _TaskCaller:
    """Load the task's session and return its Web-UI owner.

    Missing task id, a non-UUID, a missing row, or a session whose
    ``source`` is not ``web_ui`` mints nothing. A Web-UI session with no
    owner is logged and also mints nothing.
    """
    normalized = _normalize_task_id(task_id)
    if normalized is None:
        return _TaskCaller(False, None)
    try:
        task_uuid = UUID(normalized)
    except ValueError:
        _log_identity("mcp_identity_task_id_not_uuid")
        return _TaskCaller(False, None)

    try:
        from stores import session_store, task_store
        from utils.auth import owner_of_task

        task = await task_store.get_task(task_uuid)
        if task is None:
            _log_identity("mcp_identity_task_not_found", normalized)
            return _TaskCaller(False, None)
        session = await session_store.get_session(task.session_id)
        if session is None:
            _log_identity("mcp_identity_session_not_found", normalized)
            return _TaskCaller(False, None)
        if session.source != "web_ui":
            return _TaskCaller(False, None)
        owner = await owner_of_task(task_uuid)
    except Exception as exc:
        _log_identity(
            "mcp_identity_lookup_failed",
            normalized,
            exception_type=type(exc).__name__,
        )
        return _TaskCaller(False, None)

    if not isinstance(owner, str) or not owner.strip():
        _log_identity("mcp_identity_web_ui_owner_missing", normalized)
        return _TaskCaller(True, None)
    return _TaskCaller(True, owner.strip())


# Re-mint when the one-hour JWT is inside this window of its exp. A shorter
# TTL keeps the window to a tenth of that TTL so a call does not refresh
# on every use.
_TOKEN_REFRESH_WINDOW = timedelta(seconds=60)
# No session-teardown signal exists. Drop a cached token that has not been
# used for this long. The next call mints again. A long tool call does not
# need the cache while it is in flight; the next call after a quiet gap
# longer than this re-mints.
_TOKEN_IDLE_TIMEOUT = timedelta(hours=4)

_token_cache: dict[str, "_CachedMint"] = {}
_token_cache_lock = threading.Lock()


@dataclass
class _CachedMint:
    """One user's minted Web-UI token. The token value is never logged."""

    token: str
    expires_at: datetime
    last_used: datetime


def _refresh_window(ttl_seconds: int) -> timedelta:
    seconds = min(int(_TOKEN_REFRESH_WINDOW.total_seconds()), max(1, ttl_seconds // 10))
    return timedelta(seconds=seconds)


def _drop_idle_locked(now: datetime) -> None:
    """Remove unused entries. Caller holds ``_token_cache_lock``."""
    stale = [
        key
        for key, entry in _token_cache.items()
        if now - entry.last_used >= _TOKEN_IDLE_TIMEOUT
    ]
    for key in stale:
        _token_cache.pop(key, None)


def _cached_token(user_id: str, now: datetime) -> str | None:
    """Return a cached token that is still inside its refresh window."""
    from services.mcp_context_jwt import MCP_JWT_TTL_SECONDS

    window = _refresh_window(MCP_JWT_TTL_SECONDS)
    with _token_cache_lock:
        _drop_idle_locked(now)
        entry = _token_cache.get(user_id)
        if entry is None or now >= entry.expires_at - window:
            return None
        entry.last_used = now
        return entry.token


def _store_token(user_id: str, token: str, expires_at: datetime, now: datetime) -> None:
    with _token_cache_lock:
        _token_cache[user_id] = _CachedMint(
            token=token,
            expires_at=expires_at,
            last_used=now,
        )
        _drop_idle_locked(now)


async def resolve_mcp_http_headers(task_id: str | None = None) -> dict[str, str]:
    """Mint ``Authorization: Bearer`` for a Web-UI task. Empty dict otherwise.

    The user is the session owner of ``task_id`` (``auth.owner_of_task``).
    A minted token is reused for that user until it nears expiry or sits
    unused past the idle timeout. A2A sessions and calls with no task id
    mint nothing, so they keep using environment credentials.
    """
    caller = await _task_caller(task_id)
    if not caller.web_ui or not caller.user_id:
        return {}
    user_id = caller.user_id
    now = datetime.now(timezone.utc)
    cached = _cached_token(user_id, now)
    if cached is not None:
        return {"Authorization": f"Bearer {cached}"}
    name = ""
    email = ""
    try:
        from stores import user_store

        profile = await user_store.get_user(user_id)
        if profile is not None:
            name = profile.display_name or ""
            email = profile.email or ""
    except Exception as exc:
        _log_identity(
            "mcp_identity_profile_lookup_skipped",
            level=logging.DEBUG,
            exception_type=type(exc).__name__,
        )
    try:
        from services.mcp_context_jwt import MCP_JWT_TTL_SECONDS, mint_mcp_context_jwt

        issued = datetime.now(timezone.utc)
        token = mint_mcp_context_jwt(
            user_id=user_id,
            name=name,
            email=email,
            now=issued,
        )
    except Exception as exc:
        _log_identity(
            "mcp_identity_jwt_not_minted",
            exception_type=type(exc).__name__,
        )
        return {}
    _store_token(
        user_id,
        token,
        issued + timedelta(seconds=MCP_JWT_TTL_SECONDS),
        issued,
    )
    return {"Authorization": f"Bearer {token}"}


async def prepare_mcp_call(
    tool_name: str,
    args: dict | None,
    task_id: str | None = None,
) -> dict:
    """Web-UI: preflight BYOT tools and strip secret kwargs. A2A: pass through.

    Both paths first drop the agent framework's injected run context (see
    ``_strip_injected_run_context``), which must never reach the gateway.
    ``task_id`` is read from that object first when the caller did not pass
    one, so the gateway still receives only JSON arguments. Web-UI preflight
    uses that task's session owner. Any other session passes args through.
    """
    if task_id is None:
        task_id = task_id_from_tool_args(args)
    args = _strip_injected_run_context(args)
    caller = await _task_caller(task_id)
    if not caller.web_ui:
        return dict(args)
    byot = _byot_name(tool_name)
    if byot:
        user_id = caller.user_id
        if not user_id:
            raise McpPreflightError(
                f"Web-UI cannot call {byot} because the task session has no owner."
            )
        from stores import user_project_binding_store

        binding = await user_project_binding_store.get_active_binding(user_id)
        token_name = (
            getattr(binding, f"{byot}_token_name", None) if binding else None
        )
        if not token_name or not str(token_name).strip():
            project = binding.project_key if binding else "(none active)"
            raise McpPreflightError(
                f"No token configured for {byot} on project {project}."
            )
        headers = await resolve_mcp_http_headers(task_id=task_id)
        if "Authorization" not in headers:
            raise McpPreflightError(
                f"Web-UI cannot call {byot} because the secrets "
                "master key is not available."
            )
    return _strip_secret_kwargs(args)


async def build_webui_secrets_hint(user_id: str) -> str | None:
    """Names-only. No values, JWT, or ciphertext."""
    if not user_id:
        return None
    try:
        from services.settings_catalog import INTEGRATION_COMPONENTS
        from stores import user_project_binding_store, user_secret_store

        binding = await user_project_binding_store.get_active_binding(user_id)
        secrets = await user_secret_store.list_secrets(user_id)
    except Exception:
        log.debug("secrets hint skipped", exc_info=True)
        return None
    names = sorted({item.name for item in secrets if item.name})
    named = ", ".join(names) if names else "(none)"
    if binding is None:
        return (
            f"Web-UI secrets: no active project. Token names on file: {named}. "
            "Do not invent credentials. Do not put a PAT on a tool argument."
        )
    flags = "; ".join(
        f"{key}="
        + (getattr(binding, f"{key}_token_name", None) or "not configured")
        for key in INTEGRATION_COMPONENTS
    )
    confluence_mode_hint = ""
    confluence_token = getattr(binding, "confluence_token_name", None)
    if confluence_token:
        for item in secrets:
            if item.name != confluence_token:
                continue
            if item.component == "confluence-cloud":
                confluence_mode_hint = " confluence_mode=cloud."
            elif item.component == "confluence-onprem":
                confluence_mode_hint = " confluence_mode=onprem."
            break
    return (
        f"Web-UI secrets: active project {binding.project_key}. {flags}."
        f"{confluence_mode_hint} "
        f"Stored token names: {named}. "
        "Never put a PAT, JWT, or secret value in a tool argument. "
        "For Confluence tools, omit mode when confluence_mode is set; "
        "the MCP resolves cloud vs onprem from Settings."
    )


# =============================================================================
# Real FastMCP client (PBI 3.8.2)
# =============================================================================

class MCPClient:
    """Async, namespace-filtered FastMCP client for the gateway-mcp aggregator.

    Use as an async context manager:

        config = build_client_config(["blazemeter", "jmeter"])
        async with MCPClient(config) as client:
            tools = await client.list_tools()
            result = await client.call_tool(
                "blazemeter_get_artifacts_path", {}
            )

    The client wraps `fastmcp.Client` + `StreamableHttpTransport` so the
    agent-framework never imports FastMCP directly anywhere else. Two
    invariants:

    - `list_tools()` returns only tools whose name prefix matches the
      configured `allowed_namespaces`. Cached on first call (override
      with `use_cache=False`).
    - `call_tool(name, args)` raises `PermissionError` when `name` is
      outside the allowlist, before any network call leaves the agent.

    Retry semantics live one layer up. Per the project's
    `mcp-error-handling` rule, agent tools that wrap MCP calls implement
    their own retry budget (3 retries with 5-10 s back-off for API-based
    MCPs; no retry for code-based MCPs like `jmeter_analyze_jmeter_log`).
    `MCPClient` itself does a single round-trip per `call_tool()` and
    surfaces whatever the gateway returns.
    """

    def __init__(self, config: McpClientConfig):
        self._config = config
        self._client: Any = None
        self._transport: Any = None
        self._tool_catalog_cache: list | None = None

    @property
    def gateway_url(self) -> str:
        return self._config.gateway_url

    @property
    def allowed_namespaces(self) -> tuple[str, ...]:
        return self._config.allowed_namespaces

    async def __aenter__(self) -> "MCPClient":
        from fastmcp import Client
        from fastmcp.client.transports import StreamableHttpTransport

        # Connect has no task. A tool call passes the run's task id and
        # mints from that task's session row.
        headers = await resolve_mcp_http_headers(task_id=None)
        if headers:
            self._transport = StreamableHttpTransport(
                url=self._config.gateway_url,
                headers=headers,
            )
        else:
            self._transport = StreamableHttpTransport(url=self._config.gateway_url)
        self._client = Client(self._transport)
        await self._client.__aenter__()
        log.debug(
            "MCPClient connected to %s (allowed_namespaces=%s)",
            self._config.gateway_url, self._config.allowed_namespaces,
        )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._client is not None:
            try:
                await self._client.__aexit__(exc_type, exc, tb)
            finally:
                self._client = None
                self._transport = None
                self._tool_catalog_cache = None

    async def list_tools(self, *, use_cache: bool = True) -> list:
        """Return all tools the gateway exposes, filtered to the allowlist.

        Cached on first call. Pass `use_cache=False` to force a refetch
        (useful after a gateway restart or namespace-flip test).
        """
        self._require_connected()
        if not use_cache or self._tool_catalog_cache is None:
            self._tool_catalog_cache = await self._client.list_tools()
        return filter_tools(self._tool_catalog_cache or [], self._config.allowed_namespaces)

    async def list_tools_raw(self) -> list:
        """Return the unfiltered tool catalog (admin / smoke-test use only).

        Bypasses the allowlist filter so smokes can compare
        `len(allowlist_filtered)` vs `len(raw_catalog)` and assert the
        filter behaves. Do NOT use from agent tools; that defeats the
        per-agent namespace boundary documented in V2 §13.
        """
        self._require_connected()
        return await self._client.list_tools()

    async def call_tool(self, name: str, args: dict | None = None) -> Any:
        """Invoke a tool by name. Enforces the allowlist before dispatch.

        Args:
            name: Fully-qualified gateway tool name (e.g.
                `"blazemeter_get_artifacts_path"`).
            args: Keyword arguments for the tool (defaults to empty dict).

        Returns:
            The FastMCP `CallToolResult` returned by the gateway. Callers
            typically read `.data` (structured output) or
            `.content[0].text` (raw text). The agent-framework does NOT
            unwrap on behalf of the caller; the agent tool that wraps
            this call is the right place to normalize.

        Raises:
            PermissionError: when `name` falls outside the agent's
                declared `allowed_namespaces`. Raised before any network
                round-trip.
            fastmcp.exceptions.ToolError: when the gateway-side tool
                itself errors. Caller is responsible for catching and
                applying its own retry policy per the project's
                `mcp-error-handling` rule.
        """
        self._require_connected()
        if not is_tool_allowed(name, self._config.allowed_namespaces):
            raise PermissionError(
                f"Tool '{name}' is outside the allowed namespaces "
                f"{self._config.allowed_namespaces} for this MCP client. "
                "Adjust the agent's config.yaml->mcp_tools.allowed_namespaces "
                "if this is a legitimate addition."
            )
        dispatch_args = await prepare_mcp_call(name, args)
        log.debug("MCPClient.call_tool(%s, %s)", name, redact_tool_args(args))
        return await self._client.call_tool(name, dispatch_args)

    def _require_connected(self) -> None:
        if self._client is None:
            raise RuntimeError(
                "MCPClient is not connected. Use it as an async context manager: "
                "`async with MCPClient(config) as client: ...`"
            )


async def create_mcp_client(config: McpClientConfig) -> MCPClient:
    """Construct an `MCPClient` (not yet connected).

    Equivalent to `MCPClient(config)`; kept as a thin factory so the
    F3.2 public API surface stays stable for callers that import the
    function name.

    The returned client is **not yet connected** -- the caller must
    enter it as an async context manager before invoking
    `list_tools()` / `call_tool()`.
    """
    return MCPClient(config)
