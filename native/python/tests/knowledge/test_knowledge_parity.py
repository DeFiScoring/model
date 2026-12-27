"""The port against the legacy reference: the same bytes, the same refusals, and stores that either side can continue."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from knowledge.release_scenarios import by_legacy, by_port, files_of, job, random_scenario
from legacy import needs_legacy

pytestmark = needs_legacy
SCENARIOS = 40


def test_random_histories_give_the_same_answers_and_the_same_files(tmp_path: Path) -> None:
    scenarios = [random_scenario(random.Random(seed)) for seed in range(SCENARIOS)]
    theirs = by_legacy([job(tmp_path / f"js{i}", s, s["steps"]) for i, s in enumerate(scenarios)])
    refused = 0
    for i, (s, legacy) in enumerate(zip(scenarios, theirs, strict=True)):
        mine = by_port(job(tmp_path / f"py{i}", s, s["steps"]))
        assert mine["records"] == legacy["records"], i
        for step, a, b in zip(s["steps"], mine["out"], legacy["out"], strict=True):
            assert a == b, (i, step)
            refused += isinstance(a, dict) and "refused" in a
        assert files_of(tmp_path / f"py{i}") == files_of(tmp_path / f"js{i}"), i
    assert refused > 10, "the histories have to reach refusals too"


def test_either_side_continues_a_store_of_the_other(tmp_path: Path) -> None:
    scenarios = [random_scenario(random.Random(1000 + seed)) for seed in range(16)]
    whole = by_legacy([job(tmp_path / f"whole{i}", s, s["steps"]) for i, s in enumerate(scenarios)])
    cut = [len(s["steps"]) // 2 for s in scenarios]
    for first, second, name in ((by_port, None, "py-js"), (None, by_port, "js-py")):
        jobs = [job(tmp_path / f"{name}{i}", s, s["steps"][:n]) for i, (s, n) in enumerate(zip(scenarios, cut, strict=True))]
        begun = [first(j) for j in jobs] if first else by_legacy(jobs)
        # The set of excluded IDs belongs to the process, so the second half starts with what the first had.
        rest = [
            job(tmp_path / f"{name}{i}", s, [*[x for x in s["steps"][:n] if x[0] == "exclude"][-1:], *s["steps"][n:]], b["state"])
            for i, (s, n, b) in enumerate(zip(scenarios, cut, begun, strict=True))
        ]
        ended = [second(j) for j in rest] if second else by_legacy(rest)
        for i, (w, b, e, n) in enumerate(zip(whole, begun, ended, cut, strict=True)):
            assert b["out"] == w["out"][:n] and e["out"][-len(w["out"][n:]) :] == w["out"][n:], (name, i)
            assert files_of(tmp_path / f"{name}{i}") == files_of(tmp_path / f"whole{i}"), (name, i)


def test_no_answer_depends_on_python_only_values(tmp_path: Path) -> None:
    s: dict[str, Any] = random_scenario(random.Random(7))
    out = by_port(job(tmp_path, s, s["steps"]))["out"]
    assert json.loads(json.dumps(out, allow_nan=False)) == out
