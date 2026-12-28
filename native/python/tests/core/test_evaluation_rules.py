"""The rules for evaluation material, which Go, Python and Rust share as one file."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.kit import EVALUATION_RULES, evaluation_contents, evaluation_path, read_evaluation_rules

NATIVE = Path(__file__).resolve().parents[3]
RULES = EVALUATION_RULES.read_bytes()


def test_the_copies_of_the_other_languages_are_equal() -> None:
    for other in ("go/internal/evalpath/rules.v1.json", "rust/crates/dsi-isolation/data/evaluation-rules.v1.json"):
        assert not (NATIVE / other).exists() or (NATIVE / other).read_bytes() == RULES, other


def test_damaged_rules_stop_the_program() -> None:
    read_evaluation_rules(RULES)
    v: dict[str, Any] = json.loads(RULES)
    [place] = v["exceptions"]
    for change in (
        {"schema": "x"}, {"held": []}, {"held": [""]}, {"held": ["("]}, {"held": "eval"}, {"held": [1]}, {"held": None}, {"exceptions": None},
        {"exceptions": [{**place, "prefix": ""}]}, {"exceptions": [{**place, "suffix": 1}]}, {"exceptions": [{}]},
    ):
        with pytest.raises(DsiError) as e:
            read_evaluation_rules(json.dumps({**v, **change}).encode())
        assert e.value.code == "evaluation_rules_damaged", change
    for data in (b"", RULES[: len(RULES) // 2], b"[]"):
        with pytest.raises(DsiError):
            read_evaluation_rules(data)


def test_the_end_of_a_pattern_is_the_end_of_the_path() -> None:
    assert evaluation_path("x/answers.json") and not evaluation_path("x/answers.json\n") and not evaluation_path("an\u017fwers/x") and not evaluation_path(None)


def test_the_same_bytes_are_held_and_an_empty_file_says_nothing() -> None:
    files = [("eval/a", "a", 1), ("src/a", "a", 1), ("eval/none", "e", 0), ("eval/unknown", "u", None), ("src/b", "b", 1)]
    assert evaluation_contents(files) == {"a"}
