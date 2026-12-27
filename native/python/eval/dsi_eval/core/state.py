"""Private files of the evaluator. They live outside every checkout, and apart from the stores of the runtime."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from .errors import fail

STORES = ("eval-runs", "eval-receipts")


def state_root(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    home = env.get("DSI_HOME") or str(Path(env.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "dsi")
    root = Path(home).resolve()
    if any((d / ".git").exists() for d in (root, *root.parents)):
        fail("refused", "state_dir_inside_checkout")
    return root


def store_dir(name: str, env: Mapping[str, str] | None = None) -> Path:
    """A folder that only its owner can read. The blind store has another custodian and no path here."""
    if name not in STORES:
        fail("refused", "unknown_store", "the blind store is under separate custody" if name == "blind" else "")
    folder = state_root(env) / name
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder
