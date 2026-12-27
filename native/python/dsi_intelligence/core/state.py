"""Private data lives outside every Git work tree. This is the only place that decides where."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from .errors import fail

STORES = ("research", "code-index", "attempts", "verified", "financial", "receipts", "tasks", "github", "authority", "runner")


def state_root(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    home = env.get("DSI_HOME") or os.path.join(env.get("XDG_STATE_HOME") or os.path.join(Path.home(), ".local", "state"), "dsi")
    # realpath follows the links of every existing ancestor, so a link cannot hide a checkout.
    root = Path(os.path.realpath(home))
    if any((d / ".git").exists() for d in (root, *root.parents)):
        fail("refused", "state_dir_inside_checkout")
    return root


def store_dir(name: str, env: Mapping[str, str] | None = None) -> Path:
    """A store directory with owner-only permissions. The blind store is never resolvable here."""
    if name not in STORES:
        fail("refused", "unknown_store", "the blind store is under separate custody" if name == "blind" else "")
    d = state_root(env) / name
    private_dir(d)
    return d


def private_dir(d: Path) -> None:
    for x in [*reversed(d.parents), d]:
        if not x.exists():
            x.mkdir(mode=0o700, exist_ok=True)
