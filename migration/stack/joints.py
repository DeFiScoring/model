"""Places where two parts exist and do not meet yet. An absent part is unknown, so it never looks connected."""

import json
from pathlib import Path
from typing import Any

COMMANDS = "native/rust/crates/dsi-cli/commands.v1.json"


def joints(folder: Path) -> list[dict[str, Any]]:
    """One row for each command: does `dsi` reach a native program for it?"""
    file = folder / COMMANDS
    if not file.exists():
        return [{"id": "commands", "state": "unknown", "issue": 109}]
    rows = json.loads(file.read_text())["commands"]
    return [{"id": f"command:{c['name']}", "state": "connected" if c["state"] == "native" else "open", "issue": c["issue"]} for c in rows]
