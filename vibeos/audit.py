"""Append-only audit log: one JSON object per line.

Default: ~/.local/state/vibeos/actions.jsonl (override dir with VIBEOS_STATE_DIR).
"""
import json
import os
import time
from pathlib import Path


def log_path() -> Path:
    base = os.environ.get("VIBEOS_STATE_DIR") or Path.home() / ".local/state/vibeos"
    return Path(base) / "actions.jsonl"


def log(action: str, command: list, approved: bool, result: dict, extra: dict | None = None) -> None:
    p = log_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    rec = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "action": action,
           "command": command, "approved": approved, "result": result, **(extra or {})}
    with p.open("a") as f:           # append only, never rewrite
        f.write(json.dumps(rec) + "\n")
