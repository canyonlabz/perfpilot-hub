"""Load gateway-mcp modules without leaking ``utils`` into other suites."""

from __future__ import annotations

import contextlib
import importlib
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve()
while not (REPO / "mcp-perf-suite").is_dir() and REPO.parent != REPO:
    REPO = REPO.parent
GATEWAY_ROOT = REPO / "mcp-perf-suite" / "gateway-mcp"
ISOLATED = ("utils", "gateway")


@contextlib.contextmanager
def gateway_modules():
    """Import ``gateway`` from gateway-mcp and restore interpreter state."""
    root = str(GATEWAY_ROOT)
    saved_path = list(sys.path)
    saved = {
        key: module
        for key, module in sys.modules.items()
        if key.split(".")[0] in ISOLATED
    }
    for key in saved:
        sys.modules.pop(key, None)
    sys.path.insert(0, root)
    cwd = os.getcwd()
    os.chdir(root)
    try:
        yield importlib.import_module("gateway")
    finally:
        os.chdir(cwd)
        sys.path[:] = saved_path
        for key in [key for key in sys.modules if key.split(".")[0] in ISOLATED]:
            sys.modules.pop(key, None)
        sys.modules.update(saved)
