"""Damages a JSON value in ways that a careless check would accept. Test-only."""

from __future__ import annotations

import json
import random
from copy import deepcopy
from typing import Any

NASTY: list[Any] = [
    None, True, False, 0, 1, -1, 1.5, 2**53, 1e308, "", " ", "x", "\n", "null", "1", "true", [], {}, [None], [[]], {"a": 1}, "\u0000", "\u00e9", "e\u0301",
    "\U0001f600", "\u2028", "__proto__", "constructor", "toString", "a" * 64, "A" * 64, f"sha256:{'a' * 64}", "a" * 4001, "\u0661", "2026-02-30T00:00:00Z",
    "2026-01-01T00:00:00Z\n", "2026-01-01", "2030-01-01T00:00:00Z", "doc.x", "src_" + "0" * 32,
]


def _places(value: Any, at: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    inner = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    return [at] * bool(at) + [p for k, v in inner for p in _places(v, (*at, k))]


def damage(value: Any, r: random.Random) -> tuple[str, Any]:
    """(what was done, the damaged copy)."""
    out = deepcopy(value)
    place = r.choice(_places(out))
    parent = out
    for k in place[:-1]:
        parent = parent[k]
    last, old = place[-1], parent[place[-1]]
    kind = r.choice(["replace", "replace", "replace", "wrap", "delete", "add", "edit", "twice"])
    if kind == "wrap":
        parent[last] = [old]
    elif kind == "delete":
        del parent[last]
    elif kind == "add" and isinstance(old, dict):
        old[r.choice(["extra", "__proto__", "id", "digest"])] = r.choice(NASTY)
    elif kind == "twice" and isinstance(parent, list):
        parent.append(deepcopy(old))
    elif kind == "edit" and isinstance(old, str) and old:
        i = r.randrange(len(old))
        parent[last] = old[:i] + r.choice(["", "0", "x", " ", "\u0661", old[i].upper()]) + old[i + 1 :]
    elif kind == "edit" and isinstance(old, int):
        parent[last] = old + r.choice([-1, 1, 0.5])
    else:
        kind, parent[last] = "replace", r.choice(NASTY)
    return f"{kind} {'/'.join(map(str, place))}", out


def damaged(value: Any, count: int, seed: int) -> list[tuple[str, Any]]:
    """`count` copies with one to three changes, as both sides read them from JSON."""
    r, out = random.Random(seed), []
    while len(out) < count:
        names, x = [], value
        for _ in range(r.choice([1, 1, 1, 2, 3])):
            if not _places(x):
                break
            name, x = damage(x, r)
            names.append(name)
        out.append((", ".join(names), json.loads(json.dumps(x))))
    return out
