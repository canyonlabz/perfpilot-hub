"""Load platform-specific PerfViz settings without creating artifact directories."""

import platform
from pathlib import Path

import yaml


def load_config() -> dict:
    root = Path(__file__).resolve().parent.parent
    platform_config = {"Darwin": "config.mac.yaml", "Windows": "config.windows.yaml"}
    filenames = [platform_config.get(platform.system()), "config.yaml", "config.example.yaml"]
    for filename in filenames:
        if filename and (root / filename).is_file():
            config = yaml.safe_load((root / filename).read_text(encoding="utf-8"))
            break
    else:
        raise FileNotFoundError("No PerfViz configuration file found")

    artifacts = config.setdefault("artifacts", {})
    path = artifacts.get("artifacts_path")
    if not path:
        artifacts["artifacts_path"] = str(root.parent / "artifacts")
    elif not Path(path).is_absolute():
        raise ValueError("artifacts.artifacts_path must be empty or an absolute path")
    return config
