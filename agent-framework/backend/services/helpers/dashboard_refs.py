"""Collect saved-run references for one Web-UI specialist task."""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar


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


def record_dashboard(test_run_id: object, structured_content: object) -> None:
    """Only record the dispatched ID when PerfViz supplied a Prefab view."""
    runs = _runs.get()
    if (
        runs is not None
        and isinstance(test_run_id, str)
        and test_run_id.isascii()
        and test_run_id.isdecimal()
        and isinstance(structured_content, dict)
        and "$prefab" in structured_content
    ):
        runs[test_run_id] = None
