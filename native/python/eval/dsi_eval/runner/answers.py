"""The only door to the answer folder of the runner. An arm, a member or a detector must never use it."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

FOLDER = Path(__file__).parent / "eval-answers"


def load(module: str) -> Any:
    """A hyphen cannot stand in an import statement, so the import goes through importlib."""
    return importlib.import_module(f"{__package__}.eval-answers.{module}")
