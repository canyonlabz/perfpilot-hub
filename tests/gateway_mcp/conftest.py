"""Shared fixtures for isolated Gateway proxy regression tests.

Import isolation: gateway-mcp ``utils`` is loaded only inside scoped
loaders (``_gateway_loader.gateway_modules``). This conftest does NOT
modify ``sys.path`` at module level, so combined test runs with
agent-framework suites see only the agent-framework ``utils`` package.
"""

from __future__ import annotations

import os
import signal
import socket
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from fastmcp import FastMCP
from fastmcp.apps import AppConfig
from fastmcp.tools import ToolResult


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class HttpMcpServer:
    """Run a FastMCP server on an ephemeral localhost HTTP port.

    Call ``stop()`` or use as a context manager to shut down the server
    and join the background thread. Fixtures use ``stop()`` in teardown.
    """

    def __init__(self, server: FastMCP, path: str = "/mcp", *, json_response: bool = False) -> None:
        self.json_response = json_response
        self.server = server
        self.path = path
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}{path}"
        self._thread: threading.Thread | None = None
        self._uvicorn_server: uvicorn.Server | None = None

    def start(self) -> None:
        config = uvicorn.Config(
            app=self.server.http_app(path=self.path, json_response=self.json_response),
            host="127.0.0.1",
            port=self.port,
            log_level="warning",
        )
        self._uvicorn_server = uvicorn.Server(config)

        self._thread = threading.Thread(
            target=self._uvicorn_server.run, daemon=True
        )
        self._thread.start()

        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                    return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError(f"MCP server did not start at {self.url}")

    def stop(self) -> None:
        if self._uvicorn_server is not None:
            self._uvicorn_server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        self._uvicorn_server = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()


def make_prefab_child(name: str) -> FastMCP:
    """Return a child server with a Prefab tool, custom UI, and ordinary resource."""
    pytest.importorskip("prefab_ui")
    from prefab_ui.app import PrefabApp
    from prefab_ui.components import Column, Heading

    mcp = FastMCP(name)

    @mcp.tool(app=True)
    def show_view() -> ToolResult:
        with Column() as view:
            Heading(name)
        return ToolResult(content=f"{name}-summary", structured_content=PrefabApp(view=view))

    @mcp.resource("ui://custom/view.html", mime_type="text/html;profile=mcp-app")
    def custom_view() -> str:
        return f"<html>{name}</html>"

    @mcp.tool(app=AppConfig(resource_uri="ui://custom/view.html"))
    def show_custom() -> str:
        return f"{name}-custom"

    @mcp.resource("data://plain")
    def plain() -> str:
        return f"{name}-ordinary"

    @mcp.tool
    def ping() -> str:
        return f"{name}-pong"

    return mcp


def make_same_name_child() -> FastMCP:
    """Return a child whose custom UI URI starts with the mount namespace.

    When mounted as ``blazemeter``, the child advertises
    ``ui://blazemeter/view.html``. The namespace transform must still
    prepend the namespace once, producing
    ``ui://blazemeter/blazemeter/view.html``, matching the resource
    listing.
    """
    pytest.importorskip("prefab_ui")
    mcp = FastMCP("same-name-child")

    @mcp.resource("ui://blazemeter/view.html", mime_type="text/html;profile=mcp-app")
    def view() -> str:
        return "<html>same-name</html>"

    @mcp.tool(app=AppConfig(resource_uri="ui://blazemeter/view.html"))
    def show_same_name() -> str:
        return "same-name-custom"

    return mcp


def make_plain_child(name: str) -> FastMCP:
    """Return a child server with ordinary tools and one ordinary resource."""
    mcp = FastMCP(name)

    @mcp.tool
    def ping() -> str:
        return f"{name}-pong"

    @mcp.tool
    def echo(text: str) -> str:
        return text

    @mcp.resource("data://plain")
    def plain() -> str:
        return f"{name}-ordinary"

    return mcp


@pytest.fixture
def prefab_child() -> Iterator[HttpMcpServer]:
    server = HttpMcpServer(make_prefab_child("blazemeter"))
    server.start()
    yield server
    server.stop()


@pytest.fixture
def second_prefab_child() -> Iterator[HttpMcpServer]:
    server = HttpMcpServer(make_prefab_child("datadog"))
    server.start()
    yield server
    server.stop()


@pytest.fixture
def same_name_child() -> Iterator[HttpMcpServer]:
    server = HttpMcpServer(make_same_name_child())
    server.start()
    yield server
    server.stop()


@pytest.fixture
def plain_child() -> Iterator[HttpMcpServer]:
    server = HttpMcpServer(make_plain_child("jmeter"))
    server.start()
    yield server
    server.stop()
