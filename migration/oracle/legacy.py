"""The frozen JavaScript version as an oracle for tests. Nothing here is part of a native program."""

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
INVENTORY = HERE.parent / "legacy-inventory.v1.json"
# The last commit of main whose JavaScript the ports are compared with. A reviewed fix that lands later moves it.
REFERENCE: str = json.loads(INVENTORY.read_text())["reference"]


class LegacyError(Exception):
    """A typed error of the legacy code."""

    def __init__(self, kind: str, code: str) -> None:
        super().__init__(f"{kind}:{code}")
        self.kind, self.code = kind, code


def environment() -> dict[str, str]:
    """No credential and no setting of the caller reaches the legacy code."""
    return {"PATH": os.environ["PATH"], "HOME": tempfile.gettempdir(), "LC_ALL": "C", "NODE_NO_WARNINGS": "1"}


class Oracle:
    """A legacy checkout at the reference commit."""

    def __init__(self, checkout: Path) -> None:
        git = ["git", "-C", str(checkout)]
        head = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run([*git, "status", "--porcelain"], capture_output=True, text=True, check=True).stdout
        if head != REFERENCE or dirty:
            raise SystemExit(f"the legacy checkout must be a clean checkout of {REFERENCE}")
        self.checkout = checkout

    def ask(self, calls: list[dict[str, Any]]) -> list[Any]:
        """The results in order. A typed error of the legacy code is returned as a LegacyError."""
        lines = "".join(json.dumps(c) + "\n" for c in calls)
        argv = ["node", str(HERE / "oracle.mts"), str(self.checkout)]
        done = subprocess.run(argv, input=lines.encode(), stdout=subprocess.PIPE, env=environment(), check=True, timeout=300)
        answers = [json.loads(line) for line in done.stdout.splitlines()]
        if len(answers) != len(calls):
            raise RuntimeError("the oracle did not answer every call")
        return [LegacyError(**a["error"]) if "error" in a else a["result"] for a in answers]


def call(module: str, export: str, *args: Any) -> dict[str, Any]:
    """One call of an exported function."""
    return {"module": module, "export": export, "args": list(args)}
