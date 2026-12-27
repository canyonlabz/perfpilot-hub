"""Collect saved-run references for one Web-UI specialist task."""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TypeGuard


_runs: ContextVar[dict[str, None] | None] = ContextVar("dashboard_runs", default=None)
_turn: ContextVar[tuple[str, list[dict]] | None] = ContextVar("dashboard_turn", default=None)


def message_dashboards(task_id: object, agent: str, status: str, result: object) -> list[dict]:
    """Link to Phase 3B by task and index. Never copy view data into messages."""
    if agent != "execution-agent" or status != "completed" or not isinstance(result, dict):
        return []
    refs = result.get("dashboard_refs")
    if not isinstance(refs, list):
        return []
    return [
        {"task_id": str(task_id), "index": index}
        for index in range(len(refs)) if referenced_run(result, index) is not None
    ]


def begin_dashboard_turn(thread_id: str, links: list[dict]):
    """Child tool calls share this list only for the current CopilotKit turn."""
    return _turn.set((thread_id, links))


def end_dashboard_turn(token) -> None:
    _turn.reset(token)


def record_waited_dashboards(row: dict) -> None:
    turn = _turn.get()
    if not turn or not turn[0] or row.get("thread_id") != turn[0]:
        return
    agent = row.get("agent_name")
    status = row.get("status")
    if not isinstance(agent, str) or not isinstance(status, str):
        return
    for link in message_dashboards(row.get("task_id"), agent, status, row.get("result")):
        if link not in turn[1]:
            turn[1].append(link)


@contextmanager
def collect_dashboard_refs(*, enabled: bool) -> Generator[list[dict[str, str]], None, None]:
    """Share a collector with child tool calls, then snapshot it on normal exit."""
    runs: dict[str, None] = {}
    refs: list[dict[str, str]] = []
    token = _runs.set(runs if enabled else None)
    try:
        yield refs
        refs.extend({"kind": "performance", "test_run_id": key} for key in runs)
    finally:
        _runs.reset(token)


def _valid_run(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and value.isascii() and value.isdecimal()


def referenced_run(result: object, index: int) -> str | None:
    """Resolve only a recorded performance dashboard, never a browser-supplied run."""
    refs = result.get("dashboard_refs") if isinstance(result, dict) else None
    if not isinstance(refs, list) or not 0 <= index < len(refs):
        return None
    ref = refs[index]
    if not isinstance(ref, dict) or ref.get("kind") != "performance":
        return None
    run = ref.get("test_run_id")
    return run if _valid_run(run) else None


def record_dashboard(test_run_id: object, structured_content: object) -> None:
    """Only record the dispatched ID when PerfViz supplied a Prefab view."""
    runs = _runs.get()
    if (
        runs is not None
        and _valid_run(test_run_id)
        and isinstance(structured_content, dict)
        and "$prefab" in structured_content
    ):
        runs[test_run_id] = None
