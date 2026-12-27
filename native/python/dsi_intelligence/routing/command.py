"""`dsi-intelligence route`."""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import pretty
from ..core.errors import EXIT, fail
from ..core.options import parse
from ..core.times import iso
from .router import create_router, load_policy

NAME = "route"
SUMMARY = (
    "Explain which local route a task would take: "
    "route --kind KIND [--risk low] [--classification public] [--context N] [--registry FILE] [--budget-bytes N]"
)
_OPTIONS = dict.fromkeys(("kind", "risk", "classification", "context", "registry", "budget-bytes", "author-family"), "text")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def _number(text: str) -> float:
    """NaN for anything that is not a decimal number. A NaN passes no gate."""
    return float(text) if _NUMBER.fullmatch(text.strip()) else math.nan


def run(argv: Sequence[str], io: Any, *, clock: Callable[[], float] = lambda: time.time() * 1000) -> int:
    v, _ = parse(argv, _OPTIONS)
    if not v.get("kind"):
        fail("usage", "kind_required")
    registry = json.loads(Path(v["registry"]).read_text("utf-8")) if v.get("registry") else []
    task = {
        "kind": v["kind"], "risk": v.get("risk", "low"), "classification": v.get("classification", "public"),
        "context_tokens": _number(v.get("context", "8192")), "author_family": v.get("author-family"),
    }
    budget = _number(v["budget-bytes"]) if v.get("budget-bytes") else None
    d = create_router(policy=load_policy(), registry=registry).choose(task, at=iso(clock()), budget_bytes=budget)
    io.out(pretty(d))
    return EXIT["ok"] if d["decision"] == "route" else EXIT["abstained"]
