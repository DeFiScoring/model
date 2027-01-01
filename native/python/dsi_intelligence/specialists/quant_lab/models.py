"""Baselines and one small statistical model of each kind, in plain Python with a fixed amount of work.

A candidate has to beat the simple ones on the same rows, features and steps. All results are estimates for research.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Protocol

from .features import Example, finite_result

Probabilities = dict[str, float]
STEPS = 120


class Classifier(Protocol):
    name: str
    steps: int

    def fit(self, train: Sequence[Example], classes: Sequence[str]) -> None: ...
    def predict(self, e: Example) -> Probabilities: ...


class Regressor(Protocol):
    name: str
    steps: int

    def fit(self, train: Sequence[Example]) -> None: ...
    def predict(self, e: Example) -> float: ...


class Scale:
    """Mean and spread of the training rows only. A gap becomes the mean and sets a flag of its own."""

    def __init__(self, train: Sequence[Example]) -> None:
        self.names = sorted(train[0].x)
        self._of: dict[str, tuple[float, float]] = {}
        for n in self.names:
            v = [finite_result(x) for e in train if (x := e.x[n]) is not None]
            mean = math.fsum(v) / len(v) if v else 0.0
            spread = math.sqrt(math.fsum((x - mean) ** 2 for x in v) / len(v)) if v else 0.0
            self._of[n] = (mean, spread or 1.0)

    def row(self, e: Example) -> list[float]:
        out = [1.0]
        for n in self.names:
            x, (mean, spread) = e.x[n], self._of[n]
            # Far outside the training range a linear model says nothing, so the input is capped.
            if x is None:
                out.extend((0.0, 1.0))
            else:
                standard = finite_result((x - mean) / spread)
                out.extend((max(-6.0, min(6.0, standard)), 0.0))
        return out


# --- classes --------------------------------------------------------------------------------------------------------------


class PriorRate:
    """The share of each class in the training rows."""

    name, steps = "prior-rate", 0

    def fit(self, train: Sequence[Example], classes: Sequence[str]) -> None:
        n = Counter(e.y for e in train)
        self._p = {c: (n[c] + 1) / (len(train) + len(classes)) for c in classes}

    def predict(self, e: Example) -> Probabilities:
        return dict(self._p)


class LastState:
    """What followed the last state that was known, in the training rows."""

    name, steps = "last-observation", 0

    def fit(self, train: Sequence[Example], classes: Sequence[str]) -> None:
        self._classes, self._after = list(classes), {}
        self._prior = PriorRate()
        self._prior.fit(train, classes)
        for state in {e.last_label for e in train}:
            rows = [e for e in train if e.last_label == state]
            n = Counter(e.y for e in rows)
            self._after[state] = {c: (n[c] + 1) / (len(rows) + len(classes)) for c in classes}

    def predict(self, e: Example) -> Probabilities:
        return dict(self._after.get(e.last_label) or self._prior.predict(e))


class Rule:
    """The best single threshold on one feature, chosen on the training rows. It is what an operator could write down."""

    name, steps = "single-threshold", 0

    def fit(self, train: Sequence[Example], classes: Sequence[str]) -> None:
        self._sides = [PriorRate(), PriorRate()]
        self._name, self._cut = sorted(train[0].x)[0], math.inf
        best = math.inf
        for name in sorted(train[0].x):
            values = sorted({x for e in train if (x := e.x[name]) is not None})
            for cut in {values[len(values) * q // 10] for q in range(1, 10)} if values else ():
                low, high = [[e for e in train if (self._above(e, name, cut)) is side] for side in (False, True)]
                if not low or not high:
                    continue
                loss = sum(_impurity(part) for part in (low, high))
                if (loss, name, cut) < (best, self._name, self._cut):
                    best, self._name, self._cut = loss, name, cut
        for side, part in zip((False, True), self._sides, strict=True):
            part.fit([e for e in train if self._above(e, self._name, self._cut) is side] or train, classes)

    @staticmethod
    def _above(e: Example, name: str, cut: float) -> bool:
        x = e.x[name]
        return x is not None and x > cut

    def predict(self, e: Example) -> Probabilities:
        return self._sides[self._above(e, self._name, self._cut)].predict(e)


def _impurity(rows: Sequence[Example]) -> float:
    return len(rows) - sum(n * n for n in Counter(e.y for e in rows).values()) / len(rows)


class Logistic:
    """Softmax regression with an L2 penalty and a fixed number of full gradient steps. No random start, so a fit repeats."""

    name = "logistic"

    def __init__(self, *, steps: int = STEPS, rate: float = 0.5, penalty: float = 0.01) -> None:
        self.steps, self._rate, self._penalty = steps, rate, penalty

    def fit(self, train: Sequence[Example], classes: Sequence[str]) -> None:
        self._classes, self._scale = list(classes), Scale(train)
        rows = [self._scale.row(e) for e in train]
        width, n = len(rows[0]), len(rows)
        self._w = [[0.0] * width for _ in classes]
        want = [[float(e.y == c) for c in classes] for e in train]
        for _ in range(self.steps):
            grad = [[0.0] * width for _ in classes]
            for row, target in zip(rows, want, strict=True):
                for g, p, t in zip(grad, self._of(row), target, strict=True):
                    d = p - t
                    for j, x in enumerate(row):
                        g[j] += d * x
            for w, g in zip(self._w, grad, strict=True):
                for j in range(width):
                    w[j] -= self._rate * (g[j] / n + (self._penalty * w[j] if j else 0.0))

    def _of(self, row: Sequence[float]) -> list[float]:
        z = [sum(a * b for a, b in zip(w, row, strict=True)) for w in self._w]
        top = max(z)
        e = [math.exp(x - top) for x in z]
        total = sum(e)
        return [x / total for x in e]

    def predict(self, e: Example) -> Probabilities:
        return dict(zip(self._classes, self._of(self._scale.row(e)), strict=True))


# --- numbers --------------------------------------------------------------------------------------------------------------


class MeanValue:
    name, steps = "training-mean", 0

    def fit(self, train: Sequence[Example]) -> None:
        self._mean = math.fsum(e.y for e in train) / len(train)

    def predict(self, e: Example) -> float:
        return self._mean


class LastValue:
    """Nothing changes. A hard baseline for most financial series."""

    name, steps = "last-observation", 0

    def fit(self, train: Sequence[Example]) -> None:
        self._or = MeanValue()
        self._or.fit(train)

    def predict(self, e: Example) -> float:
        return self._or.predict(e) if e.last_label is None else e.last_label


class Ridge:
    """Linear model of the change since the last value, solved exactly for its penalty."""

    name, steps = "ridge", 1

    def __init__(self, *, penalty: float = 1.0) -> None:
        self._penalty = penalty

    def fit(self, train: Sequence[Example]) -> None:
        self._scale, self._base = Scale(train), LastValue()
        self._base.fit(train)
        rows, want = [self._scale.row(e) for e in train], [e.y - self._base.predict(e) for e in train]
        width = len(rows[0])
        a = [[math.fsum(r[i] * r[j] for r in rows) + (self._penalty if i == j else 0.0) for j in range(width)] for i in range(width)]
        self._w = solve(a, [math.fsum(r[i] * y for r, y in zip(rows, want, strict=True)) for i in range(width)])

    def predict(self, e: Example) -> float:
        return self._base.predict(e) + sum(a * b for a, b in zip(self._w, self._scale.row(e), strict=True))


def solve(a: Sequence[Sequence[float]], b: Sequence[float]) -> list[float]:
    """Gaussian elimination with row exchange. The penalty keeps the matrix regular."""
    n, m = len(b), [[*row, y] for row, y in zip(a, b, strict=True)]
    for i in range(n):
        best = max(range(i, n), key=lambda r: abs(m[r][i]))
        m[i], m[best] = m[best], m[i]
        for r in range(i + 1, n):
            f = m[r][i] / m[i][i]
            for c in range(i, n + 1):
                m[r][c] -= f * m[i][c]
    out = [0.0] * n
    for i in reversed(range(n)):
        out[i] = (m[i][n] - sum(m[i][c] * out[c] for c in range(i + 1, n))) / m[i][i]
    return out


def classifiers() -> list[Classifier]:
    return [PriorRate(), LastState(), Rule(), Logistic()]


def regressors() -> list[Regressor]:
    return [MeanValue(), LastValue(), Ridge()]


ABOUT: Mapping[str, str] = {
    "prior-rate": "baseline", "last-observation": "baseline", "single-threshold": "baseline", "training-mean": "baseline", "logistic": "candidate",
    "ridge": "candidate"}
