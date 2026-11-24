"""Small JSON state files shared by the hub server and the health check."""
from __future__ import annotations

import json
import os
from pathlib import Path

STATE_DIR = Path(os.environ.get("MODELHUB_STATE") or Path.home() / ".local/state/modelhub")


def load(name: str, default):
    try:
        return json.loads((STATE_DIR / name).read_text())
    except (OSError, ValueError):
        return default


def save(name: str, data) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_DIR / f"{name}.tmp"
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(STATE_DIR / name)  # atomic, so the server never reads half a file
