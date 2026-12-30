"""`dsi-intelligence ask`.

The command line imports every command at start, and the claim rules hold many patterns. So the work is in asking.py, which is
imported only when this command runs.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..core.options import parse

NAME = "ask"
SUMMARY = (
    "Read-only question: ask --revision SHA --release ID|none [--as-of T] [--exclusion FILE] [--knowledge FILE] [--path PATH [--proposal REV]] "
    "[--backend FILE | --routed [--specialist NAME] [--backends FILE] [--no-review] [--tokens N] [--seconds N] [--memory-bytes N]] "
    "[--authority FILE] [--retrieval FILE] [--verify-claims] [--json] QUESTION"
)
_OPTIONS = {
    **dict.fromkeys((
        "revision", "release", "as-of", "website", "exclusion", "knowledge", "repo", "backend", "specialist", "backends", "tokens", "seconds", "memory-bytes",
        "classification", "authority", "retrieval"), "text"),
    "path": "many", "proposal": "many", "json": "flag", "routed": "flag", "no-review": "flag", "verify-claims": "flag",
}
_DEFAULTS = {"repo": "DeFiScoring/website", "specialist": "repository-analyst", "classification": "restricted"}


async def run(
    argv: Sequence[str], io: Any, *, env: Mapping[str, str] | None = None, clock: Callable[[], float] = lambda: time.time() * 1000, provider: Any = None,
) -> int:
    """provider is for tests: a scripted model, or with --routed a function from the model ID to one."""
    given, questions = parse(argv, _OPTIONS, positionals=True)
    from .asking import answer

    return await answer({**_DEFAULTS, **given}, questions, io, env=os.environ if env is None else env, clock=clock, provider=provider)
