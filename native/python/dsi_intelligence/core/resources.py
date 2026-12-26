"""Finds the shared contracts: the copy inside an installed wheel, or /contracts of the checkout."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_PACKAGED = Path(__file__).resolve().parent.parent / "_contracts"
_CHECKOUT = Path(__file__).resolve().parents[4] / "contracts" if len(Path(__file__).resolve().parents) > 4 else _PACKAGED


def contract_file(name: str) -> Path:
    for root in (_PACKAGED, _CHECKOUT):
        if (root / name).is_file():
            return root / name
    raise FileNotFoundError(f"shared contract {name} is not installed")


def contract_json(name: str) -> Any:
    return json.loads(contract_file(name).read_text("utf-8"))
