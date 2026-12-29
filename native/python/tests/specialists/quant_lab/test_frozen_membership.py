from __future__ import annotations

from dataclasses import replace

from dsi_intelligence.specialists.quant_lab.features import Example
from dsi_intelligence.specialists.quant_lab.splits import walk_forward


def rows() -> list[Example]:
    return [
        Example("entity", i, f"observation-{i}", {"x": float(i if i != 4 else 0)}, "A", i + 1, (), i, key=str(i if i != 4 else 0))
        for i in range(12)
    ]


def test_future_label_change_cannot_decide_whether_an_independent_earlier_row_trains():
    original = rows()
    altered = [replace(e, y="B") if e.at == 4 else e for e in original]
    for given in (original, altered):
        fold = walk_forward(given, folds=2, min_train=1)[0]
        assert [e.at for e in fold.train] == [0, 1, 2, 3]


def test_shared_source_disqualifies_test_row_without_rewriting_training_membership():
    original = rows()
    given = [replace(e, group=original[0].group) if e.at == 4 else e for e in original]
    fold = walk_forward(given, folds=2, min_train=1)[0]
    assert [e.at for e in fold.train] == [0, 1, 2, 3]
    assert [e.at for e in fold.test] == [5, 6, 7]


def test_embargo_boundary_uses_label_availability_and_requires_past_observation():
    given = rows()
    given[4] = replace(given[4], label_known=1)
    fold = walk_forward(given, folds=2, min_train=1, embargo_ms=2)[0]
    assert [e.at for e in fold.train] == [0, 1]
