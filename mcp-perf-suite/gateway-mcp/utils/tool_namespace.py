"""Project tool UI resource URIs into a mount namespace.

FastMCP 4.2.10 namespaces listed resource URIs, but it leaves
``meta.ui.resourceUri`` unchanged. A host that reads the advertised URI
through a namespaced proxy then asks for an address the parent no longer
serves. This transform rewrites only those tool UI URIs, using the same
``scheme://namespace/path`` rule as resource listing. Resource routing
stays with the existing mount namespace.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from fastmcp.server.transforms import GetToolNext, Transform
from fastmcp.tools.base import Tool
from fastmcp.utilities.versions import VersionSpec

_URI_PATTERN = re.compile(r"^([^:]+://)(.*?)$")
_LEGACY_UI_URI_KEY = "ui/resourceUri"


def namespace_resource_uri(uri: str, namespace: str) -> str:
    """Return ``uri`` with ``namespace`` inserted after the scheme.

    URIs without ``://`` are unchanged, matching FastMCP namespace listing.
    The namespace is applied unconditionally, matching the FastMCP mount
    rule that always prepends the namespace once regardless of child path.
    The transform is applied once per mount at registration time and does
    not run on already-projected metadata.
    """
    match = _URI_PATTERN.match(uri)
    if not match:
        return uri
    protocol, path = match.groups()
    return f"{protocol}{namespace}/{path}"


def rewrite_tool_ui_uris(tool: Tool, namespace: str) -> Tool:
    """Return a copy of ``tool`` whose UI resource URIs use ``namespace``.

    The original tool and its metadata dictionaries are not mutated.
    Unrelated metadata keys are preserved.
    """
    meta = tool.meta
    if not meta:
        return tool

    new_meta = dict(meta)
    changed = False

    ui = meta.get("ui")
    if isinstance(ui, dict):
        resource_uri = ui.get("resourceUri")
        if isinstance(resource_uri, str) and resource_uri:
            namespaced = namespace_resource_uri(resource_uri, namespace)
            if namespaced != resource_uri:
                new_ui = dict(ui)
                new_ui["resourceUri"] = namespaced
                new_meta["ui"] = new_ui
                changed = True

    legacy_uri = meta.get(_LEGACY_UI_URI_KEY)
    if isinstance(legacy_uri, str) and legacy_uri:
        namespaced_legacy = namespace_resource_uri(legacy_uri, namespace)
        if namespaced_legacy != legacy_uri:
            new_meta[_LEGACY_UI_URI_KEY] = namespaced_legacy
            changed = True

    if not changed:
        return tool
    return tool.model_copy(update={"meta": new_meta})


class UiResourceNamespace(Transform):
    """Namespace transform scoped to one mounted proxy's UI tool metadata."""

    def __init__(self, namespace: str) -> None:
        self._namespace = namespace

    def __repr__(self) -> str:
        return f"UiResourceNamespace({self._namespace!r})"

    async def list_tools(self, tools: Sequence[Tool]) -> Sequence[Tool]:
        """Rewrite UI resource URIs on every listed tool."""
        return [rewrite_tool_ui_uris(tool, self._namespace) for tool in tools]

    async def get_tool(
        self, name: str, call_next: GetToolNext, *, version: VersionSpec | None = None
    ) -> Tool | None:
        """Rewrite UI resource URIs on a looked-up tool."""
        tool = await call_next(name, version=version)
        if tool is None:
            return None
        return rewrite_tool_ui_uris(tool, self._namespace)
