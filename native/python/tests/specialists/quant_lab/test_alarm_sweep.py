from __future__ import annotations

import itertools
import random
from unittest.mock import patch

import pytest

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.specialists.quant_lab.metrics import best_threshold, cost_at


def brute(scores, positive, costs):
    def result(cut):
        fired = [score >= cut for score in scores]
        hits = sum(f and p for f, p in zip(fired, positive, strict=True))
        false = sum(f and not p for f, p in zip(fired, positive, strict=True))
        missed = sum(p and not f for f, p in zip(fired, positive, strict=True))
        return false * costs["false_alarm"] + missed * costs["miss"], -cut, hits, false, missed

    return min(map(result, {*scores, 1.1}))


def check(scores, positive, false_alarm, miss):
    costs = {"false_alarm": false_alarm, "miss": miss}
    value, cut, hits, false, missed = brute(scores, positive, costs)
    best = best_threshold(scores, positive, costs)
    assert best == -cut
    result = cost_at(scores, positive, best, costs)
    assert (result["cost"], result["true_alarms"], result["false_alarms"], result["missed"]) == (value, hits, false, missed)


def test_exhaustive_small_probability_grids_and_costs():
    pairs = list(itertools.product((0.0, 0.5, 1.0), (False, True)))
    for size in range(5):
        for rows in itertools.product(pairs, repeat=size):
            scores = [s for s, _ in rows]
            positive = [p for _, p in rows]
            for costs in ((0, 0), (0, 3), (3, 0), (1, 1), (1, 3), (0.25, 0.1)):
                check(scores, positive, *costs)


def test_seeded_scores_and_permutations():
    rng = random.Random("alarm-sweep-317")
    for size in range(100):
        rows = [(rng.choice([0.0, 1.0, 0.5, rng.random()]), rng.random() < 0.3) for _ in range(size)]
        costs = rng.random(), 3 * rng.random()
        for _ in range(3):
            rng.shuffle(rows)
            check([s for s, _ in rows], [p for _, p in rows], *costs)


@pytest.mark.parametrize(
    ("scores", "positive", "costs"),
    [
        ([0.5], [], {"false_alarm": 1, "miss": 1}),
        ([float("nan")], [True], {"false_alarm": 1, "miss": 1}),
        ([1.2], [True], {"false_alarm": 1, "miss": 1}),
        ([-0.1], [True], {"false_alarm": 1, "miss": 1}),
        ([0.5], [1], {"false_alarm": 1, "miss": 1}),
        ([0.5], [True], {"false_alarm": -1, "miss": 1}),
        ([0.5], [True], {"false_alarm": 1, "miss": float("inf")}),
        ([0.5], [True], {"miss": 1}),
    ],
)
def test_invalid_threshold_inputs(scores, positive, costs):
    with pytest.raises(DsiError, match="bad_alarm_"):
        best_threshold(scores, positive, costs)


def test_sweep_reads_each_input_once_and_never_rescans_at_a_threshold():
    class Scanned(list):
        reads = 0

        def __iter__(self):
            for value in super().__iter__():
                self.reads += 1
                yield value

    scores = Scanned(i / 1000 for i in range(1000))
    positive = Scanned(i % 9 == 0 for i in range(1000))
    with patch("dsi_intelligence.specialists.quant_lab.metrics.cost_at", side_effect=AssertionError("repeated scan")):
        assert best_threshold(scores, positive, {"false_alarm": 1, "miss": 3}) == 0.999
    assert scores.reads == positive.reads == len(scores)
