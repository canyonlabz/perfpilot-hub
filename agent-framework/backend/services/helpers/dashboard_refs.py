"""Collect saved-run references for one Web-UI specialist task."""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TypeGuard


_runs: ContextVar[dict[str, None] | None] = ContextVar("dashboard_runs", default=None)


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
