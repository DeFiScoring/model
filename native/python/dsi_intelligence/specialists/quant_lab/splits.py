"""Splits in time order, and the checks that find what a split lets through."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from ...core.canonical import digest
from ...core.errors import fail
from .features import Example

Json = dict[str, Any]


@dataclass(slots=True)
class Fold:
    train: list[Example]
    test: list[Example]
    start: int
    #: Examples that are in neither part, by reason.
    dropped: Json
    embargo_ms: int = 0
    predictions: list[Example] = field(default_factory=list)

    @property
    def known_at(self) -> int:
        return self.start - self.embargo_ms

    @property
    def training_digest(self) -> str:
        return digest({"known_at": self.known_at, "examples": [
            [e.identity, e.at, e.sources, e.key, e.used, repr(e.last_label), repr(e.y), e.label_known, e.label_sources] for e in self.train
        ]})


def known_before(examples: Sequence[Example], time: int, *, embargo_ms: int = 0) -> list[Example]:
    """Examples whose label was known at that time. An example from before it whose horizon reaches past it is not one of them."""
    return [e for e in examples if e.at < time and e.y is not None and e.label_known <= time - embargo_ms]


def walk_forward(
    examples: Sequence[Example], *, folds: int, min_train: int, embargo_ms: int = 0,
    times: Sequence[int] | None = None, training_at: Callable[[int], Sequence[Example]] | None = None, decisions_only: bool = False,
) -> list[Fold]:
    """Freeze training and quarantine overlapping predictions. Without a resolver, past examples must be immutable."""
    times = sorted(set(times) if times is not None else {e.at for e in examples})
    if folds < 2 or len(times) < 2 * (folds + 1):
        fail("usage", "too_few_times_for_folds")
    if type(embargo_ms) is not int or embargo_ms < 0 or min_train < 1:
        fail("usage", "bad_split_limits")
    allowed = set(times)
    if any(e.at not in allowed for e in examples):
        fail("usage", "example_outside_split_calendar")
    size, out = len(times) // (folds + 1), []
    for n in range(1, folds + 1):
        start = times[n * size]
        end = times[(n + 1) * size] if n < folds else times[-1] + 1
        known_at = start - embargo_ms
        available = examples if training_at is None else training_at(known_at)
        train = sorted(known_before(available, start, embargo_ms=embargo_ms), key=lambda e: (e.at, e.identity))
        if len(train) < min_train:
            fail("abstained", "too_few_examples_to_train")
        predictions = sorted((e for e in examples if start <= e.at < end), key=lambda e: (e.at, e.identity))
        groups = {g for e in train for g in e.sources}
        apart = [e for e in predictions if groups.isdisjoint(e.sources)]
        test = [e for e in apart if e.y is not None]
        if not test and not decisions_only:
            fail("abstained", "no_test_outcomes")
        dropped = {
            "label_not_known": sum(e.at < start for e in examples) - len(train), "test_source_overlap": len(predictions) - len(apart),
            "test_label_unavailable": len(apart) - len(test)}
        out.append(Fold(train, test, start, dropped, embargo_ms, apart))
    return out


def scoreable_folds(folds: Sequence[Fold], labelled: Sequence[Example]) -> list[Fold]:
    """Attach observed outcomes after the calendar, membership and quarantine are fixed."""
    outcomes = {(e.identity, e.at): e for e in labelled}
    if len(outcomes) != len(labelled):
        fail("refused", "duplicate_loss_observation")
    out = []
    for f in folds:
        test = []
        for decision in f.predictions:
            outcome = outcomes.get(decision.identity_at)
            if outcome is None:
                continue
            scored = replace(decision, y=outcome.y, label_known=outcome.label_known,
                             label_sources=outcome.label_sources, label_status=outcome.label_status, label_event=outcome.label_event)
            if scored != outcome:
                fail("refused", "outcome_decision_inputs_mismatch")
            test.append(scored)
        if not test:
            fail("abstained", "no_test_outcomes")
        out.append(replace(f, test=test, dropped={**f.dropped, "test_label_unavailable": len(f.predictions) - len(test)}))
    return out


def leaks(folds: Sequence[Fold], *, proxy_limit: float = 0.98) -> list[Json]:
    """What must not happen, looked for again in the finished folds, so that a mistake in build() or walk_forward() shows."""
    out: list[Json] = []

    def add(n: int, code: str, count: int) -> None:
        if count:
            out.append({"fold": n, "code": code, "count": count})

    for n, f in enumerate(folds):
        held = f.predictions or f.test
        both = [*f.train, *held]
        add(n, "feature_known_after_its_time", sum(e.newest > e.at for e in both))
        add(n, "training_label_known_after_the_test_starts", sum(e.label_known > f.known_at for e in f.train))
        add(n, "training_example_from_the_test_time", sum(e.at >= f.start for e in f.train))
        add(n, "group_on_both_sides", len({g for e in f.train for g in e.sources} & {g for e in held for g in e.sources}))
        add(n, "example_twice", len(both) - len({(e.identity, e.at) for e in both}))
        for name in sorted(f.train[0].x):
            if separation(f.train, name) >= proxy_limit:
                out.append({"fold": n, "code": "feature_gives_the_label_away", "count": 1, "feature": name})
    return out


def separation(examples: Sequence[Example], name: str) -> float:
    """How well one feature alone orders the two sides of the label, from 0.5 (not at all) to 1. One this good is nearly always the label itself.

    For a number, the sides are a rise and a fall since the last value. Its level would say nothing: an entity that is always
    high has a high last value and a high label, and no leak.
    """
    given = [(x, e) for e in examples if (x := e.x[name]) is not None]
    if given and isinstance(given[0][1].y, str):
        usual = max(sorted({e.y for _, e in given}), key=lambda c: sum(e.y == c for _, e in given))
        return _apart([x for x, _ in given], [e.y != usual for _, e in given])
    moved = [(x, e) for x, e in given if e.last_label is not None and e.y != e.last_label]
    rises = [e.y > e.last_label for _, e in moved]
    # The feature can hold the later value or the later change.
    return max(_apart([x for x, _ in moved], rises), _apart([x - e.last_label for x, e in moved], rises))


def _apart(values: Sequence[float], side: Sequence[bool]) -> float:
    a = auc(values, side) if len(values) >= 20 else None
    return 0.5 if a is None else max(a, 1 - a)


def auc(scores: Sequence[Any], positive: Sequence[bool]) -> float | None:
    """Share of pairs in the right order, a tie counting half. None without both sides."""
    ranked = sorted(zip(scores, positive, strict=True), key=lambda p: p[0])
    pos = sum(positive)
    neg = len(ranked) - pos
    if not pos or not neg:
        return None
    total, i = 0.0, 0
    while i < len(ranked):
        j = i
        while j < len(ranked) and ranked[j][0] == ranked[i][0]:
            j += 1
        # Ranks i+1..j share their mean.
        total += sum(p for _, p in ranked[i:j]) * (i + 1 + j) / 2
        i = j
    return (total - pos * (pos + 1) / 2) / (pos * neg)
