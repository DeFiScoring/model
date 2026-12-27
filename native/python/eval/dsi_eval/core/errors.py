"""Typed failures with the shared exit codes of `contracts/exit-codes.v1.json`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import NoReturn


def _root() -> Path:
    for folder in Path(__file__).resolve().parents:
        if (folder / "contracts" / "exit-codes.v1.json").is_file():
            return folder
    raise RuntimeError("the evaluator must stay inside a checkout that holds contracts/")


ROOT = _root()
EXIT: dict[str, int] = {k: v["exit"] for k, v in json.loads((ROOT / "contracts" / "exit-codes.v1.json").read_text("utf-8"))["codes"].items()}


class DsiError(Exception):
    """`kind` selects the exit code and `code` is a stable reason. Never put raw input or a secret in `detail`."""

    def __init__(self, kind: str, code: str, detail: str = "") -> None:
        if kind not in EXIT:
            raise TypeError("unknown exit kind")
        super().__init__(f"{code}: {detail}" if detail else code)
        self.kind, self.code, self.exit = kind, code, EXIT[kind]


def fail(kind: str, code: str, detail: str = "") -> NoReturn:
    raise DsiError(kind, code, detail)
