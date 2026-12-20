"""Load one MCP server module in isolation (Claude draft, not run).

Each server uses top-level packages named `services` and `utils`, which also
exist under agent-framework/backend. This loader gives the server its own
copies and restores sys.modules afterwards.
"""
from __future__ import annotations

import contextlib
import importlib
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve()
while not (REPO / "mcp-perf-suite").is_dir() and REPO.parent != REPO:
    REPO = REPO.parent
SERVERS = REPO / "mcp-perf-suite"
ISOLATED = ("services", "utils")


@contextlib.contextmanager
def server_modules(server_dir: str, entry: str):
    root = str(SERVERS / server_dir)
    saved_path = list(sys.path)
    saved = {k: v for k, v in sys.modules.items()
             if k.split(".")[0] in ISOLATED or k == entry}
    for k in saved:
        sys.modules.pop(k, None)
    sys.path.insert(0, root)
    cwd = os.getcwd()
    os.chdir(root)  # servers read config relative to their folder
    try:
        yield importlib.import_module(entry)
    finally:
        os.chdir(cwd)
        sys.path[:] = saved_path
        for k in [k for k in sys.modules if k.split(".")[0] in ISOLATED or k == entry]:
            sys.modules.pop(k, None)
        sys.modules.update(saved)
