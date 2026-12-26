"""The fast check may never say yes where the real validator finds a problem."""

from __future__ import annotations

import random
from copy import deepcopy
from typing import Any

import pytest
from samples import sample

from dsi_intelligence.core.contracts import _certainly_valid, _validators
from dsi_intelligence.core.fast import compile_schema

ODD = [None, True, False, 0, 1, -1, 1.0, 0.5, 2**60, "", "x", "a.b", "a\n", "a" * 40, "a" * 64, "a" * 64 + "\n", "٣", "\U0001f680" * 513, [], {}, [1], [1, 1], ["a", "a"], [True, 1], ("a",),
       "2026-01-01T00:00:00Z", "git", "document", "model", "tool", "human", "human-owner", "verification-runner", "src/", "../x"]


def places(v: Any, at: tuple = ()) -> list[tuple]:
    out = [at] if at else []
    for k, x in v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else ():
        out += places(x, (*at, k))
    return out


@pytest.mark.parametrize("name", list(_validators))
def test_a_quick_yes_is_a_real_yes(name: str) -> None:
    r, yes = random.Random(name), 0
    assert _certainly_valid[name](sample(name)), "the fast way is taken for an ordinary value"
    for _ in range(2500):
        v = sample(name)
        for _ in range(r.choice([1, 1, 1, 2, 3])):
            *path, last = r.choice(places(v))
            at = v
            for k in path:
                at = at[k]
            how = r.randrange(5)
            if how == 0:
                del at[last]
            elif how == 1 and isinstance(at, dict):
                at["extra"] = 1
            elif how == 2 and isinstance(at, list):
                at.append(deepcopy(r.choice(at)))
            else:
                at[last] = deepcopy(r.choice(ODD))
            if not places(v):
                break
        quick, real = _certainly_valid[name](v), not any(True for _ in _validators[name].iter_errors(v))
        yes += quick
        assert real or not quick, v
    assert yes > 50


def test_an_unknown_keyword_stops_the_import() -> None:
    with pytest.raises(ValueError, match="maximum"):
        compile_schema({"maximum": 3}, {})
    with pytest.raises(ValueError):
        compile_schema({"additionalProperties": {"type": "string"}}, {})
