"""Typed failures that map to the shared exit codes in contracts/exit-codes.v1.json."""

from __future__ import annotations

from typing import NoReturn

from .resources import contract_json

EXIT: dict[str, int] = {k: v["exit"] for k, v in contract_json("exit-codes.v1.json")["codes"].items()}


class DsiError(Exception):
    """kind selects the exit code, code is a stable snake_case reason. detail must not contain secrets or raw input."""

    def __init__(self, kind: str, code: str, detail: str = "") -> None:
        if kind not in EXIT:
            raise TypeError(f"unknown exit kind {kind}")
        super().__init__(f"{code}: {detail}" if detail else code)
        self.kind, self.code, self.detail, self.exit = kind, code, detail, EXIT[kind]


def fail(kind: str, code: str, detail: str = "") -> NoReturn:
    raise DsiError(kind, code, detail)


def refuse(code: str, detail: str = "") -> NoReturn:
    """Intake and knowledge failures are refusals: the input is not used. The detail never repeats the input."""
    raise DsiError("refused", code, detail)
