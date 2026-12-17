"""Tests for ``services.filesystem_tools.register_run_filesystem_tools``.

Covers the scoping and skip logic this module owns: no tools when the
``test_run_id`` is missing or the run folder does not exist, and exactly the
two read-only tools (``read_file`` / ``find_files``) scoped to
``<artifacts_base>/<test_run_id>/`` when it does. The AG2 ``FilesystemToolkit``
path-traversal guard is AG2's own tested code and is not re-exercised here; we
assert that ``read_only=True`` and the run-scoped ``base_path`` reach it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from services.filesystem_tools import (
    FILESYSTEM_READ_AGENTS,
    register_run_filesystem_tools,
)


class _StubAgent:
    """Minimal native-agent stand-in: ``name`` + ``add_tool`` capture."""

    def __init__(self, name: str = "reporting-agent") -> None:
        self.name = name
        self.tools: list = []

    def add_tool(self, function_tool) -> None:
        self.tools.append(function_tool)


@pytest.fixture
def artifacts_base(tmp_path, monkeypatch):
    """Point ``get_artifacts_base()`` at a temp dir and return it."""
    import utils.paths as paths

    monkeypatch.setattr(paths, "get_artifacts_base", lambda: tmp_path)
    return tmp_path


@pytest.mark.parametrize("bad", [None, "", "   "])
def test_skips_when_test_run_id_missing(artifacts_base, bad):
    agent = _StubAgent()
    assert register_run_filesystem_tools(agent, bad) == 0
    assert agent.tools == []


def test_skips_when_run_folder_missing(artifacts_base):
    agent = _StubAgent()
    # No folder created under artifacts_base for this id => graceful no-op.
    assert register_run_filesystem_tools(agent, "84227114") == 0
    assert agent.tools == []


def test_does_not_create_the_run_folder(artifacts_base):
    register_run_filesystem_tools(_StubAgent(), "84227114")
    # The helper must never mkdir / mint; the folder stays absent.
    assert not (artifacts_base / "84227114").exists()


def test_attaches_two_readonly_tools_when_folder_exists(artifacts_base):
    (artifacts_base / "84227114").mkdir()
    agent = _StubAgent()

    count = register_run_filesystem_tools(agent, "84227114")

    assert count == 2
    names = sorted(ft.name for ft in agent.tools)
    assert names == ["find_files", "read_file"]
    # read_only => no write/update/delete tools attached.
    assert "write_file" not in names
    assert "update_file" not in names
    assert "delete_file" not in names


def test_scopes_base_path_and_sets_read_only(artifacts_base, monkeypatch):
    (artifacts_base / "84227114").mkdir()
    captured: dict = {}

    import ag2.tools.toolkits as toolkits

    class _SpyToolkit:
        def __init__(self, base_path, *, read_only=False, middleware=()):
            captured["base_path"] = Path(base_path)
            captured["read_only"] = read_only

        def read_file(self):
            return type("_T", (), {"name": "read_file"})()

        def find_files(self):
            return type("_T", (), {"name": "find_files"})()

    monkeypatch.setattr(toolkits, "FilesystemToolkit", _SpyToolkit)

    count = register_run_filesystem_tools(_StubAgent(), "84227114")

    assert count == 2
    assert captured["read_only"] is True
    assert captured["base_path"] == artifacts_base / "84227114"


def test_never_raises_on_toolkit_error(artifacts_base, monkeypatch):
    (artifacts_base / "84227114").mkdir()

    import ag2.tools.toolkits as toolkits

    class _Boom:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("boom")

    monkeypatch.setattr(toolkits, "FilesystemToolkit", _Boom)

    agent = _StubAgent()
    assert register_run_filesystem_tools(agent, "84227114") == 0
    assert agent.tools == []


def test_filesystem_read_agents_membership():
    # The runner attaches the tools for agents in this set. execution-agent is
    # included so its intent-based delegation can read a run's artifacts.
    assert FILESYSTEM_READ_AGENTS == frozenset(
        {
            "execution-agent",
            "script-agent",
            "script-repair-agent",
            "analysis-agent",
            "reporting-agent",
        }
    )
