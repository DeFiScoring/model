"""Walk-forward evaluation with a label embargo.

A fold trains on a row only when its label was known before the test window opened, less the embargo. Features must
have been known when the prediction was made.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from ..core.canonical import digest, order, seal
from ..core.exact import exact, fixed, is_exact, text
from ..core.times import utc_ms
from .point_in_time import cohort_problems, eligible_at
from .values import MISSING, get, known, total, whole

Row = Mapping[str, Any]
Predictor = Callable[[list[dict[str, Any]], dict[str, Any]], Any]  # (training rows, test row) -> probability as text


def _is_label(v: Any) -> bool:
    return whole(v) and v in (0, 1)


def _label_problem(r: Any, at: int, now: int | None, horizon_ms: int | None) -> str | None:
    due, label = utc_ms(get(r, "label_known_at")), get(r, "label")
    if due is None or due <= at:
        return "label_time_invalid"
    if horizon_ms is not None and due > at + horizon_ms:
        return "label_after_horizon"
    if label is None and due <= (now or 0):
        return "label_overdue"
    return "label_from_the_future" if label is not None and due > (now or 0) else None


def row_problems(rows: Sequence[Any], evaluated_at: Any, label_horizon_s: Any) -> list[str]:
    """rows: {entity, as_of, features_known_at, label_known_at, label: 0, 1 or null, features, window?}.

    `evaluated_at` is when the study is run, and `label_known_at` when a label is due. A label that is due but absent
    is an error, since the missing ones may not be random. No label may be due later than `label_horizon_s` after its
    row, so an absent one cannot be postponed.
    """
    out, seen, now = [], set(), utc_ms(evaluated_at)
    horizon = label_horizon_s * 1000 if whole(label_horizon_s, 1) else None
    if now is None:
        out.append("evaluated_at_undeclared")
    if horizon is None:
        out.append("label_horizon_undeclared")
    for r in rows:
        name = "@".join("undefined" if (v := get(r, k)) is MISSING else str(v) for k in ("entity", "as_of"))
        if name in seen:
            out.append(f"duplicate_row:{name}")
        seen.add(name)
        at, features_at, label = utc_ms(get(r, "as_of")), utc_ms(get(r, "features_known_at")), get(r, "label")
        if at is None or features_at is None:
            out.append(f"time_invalid:{name}")
            continue
        if features_at > at:
            out.append(f"future_feature:{name}")
        if label is not None and not _is_label(label):
            out.append(f"label_invalid:{name}")
        if problem := _label_problem(r, at, now, horizon):
            out.append(f"{problem}:{name}")
        if not isinstance(get(r, "features"), Mapping):
            out.append(f"features_missing:{name}")
    return sorted(out, key=order)


def survivorship_gaps(rows: Sequence[Row], cohort: Any, dates: Any) -> list[str]:
    """Compares the rows with the declared dates and the cohort.

    Leaving out delisted names or whole dates flatters a model, and a row for an entity that was not listed then is
    another population.
    """
    bad = cohort_problems(cohort)
    if bad:
        return bad
    if not isinstance(dates, list) or not dates or any(utc_ms(d) is None for d in dates):
        return ["dates_undeclared"]
    by_date: dict[Any, set[Any]] = {}
    for r in rows:
        by_date.setdefault(known(r, "as_of"), set()).add(known(r, "entity"))
    out = [f"undeclared_date:{d}" for d in sorted(map(str, by_date), key=order) if d not in dates]
    for d in dates:
        have, want = by_date.get(d, set()), eligible_at(cohort, d)
        out += [f"missing:{e}@{d}" for e in want if e not in have]
        out += [f"not_in_cohort:{e}@{d}" for e in sorted(map(str, have), key=order) if e not in want]
    return out


@dataclass(frozen=True)
class Fold:
    start: str
    train: list[Row]
    test: list[Row]
    embargoed: int
    usable: bool


def folds(rows: Sequence[Row], *, test_starts: Any, test_length_s: Any, embargo_s: Any, min_train: int = 1) -> list[Fold]:
    if not whole(embargo_s) or not (isinstance(test_length_s, int | float) and test_length_s > 0) or not test_starts:
        raise TypeError("declare test_starts, test_length_s and embargo_s")
    starts, length = [utc_ms(s) for s in test_starts], test_length_s * 1000
    if any(s is None for s in starts) or any((b or 0) < (a or 0) + length for a, b in zip(starts, starts[1:], strict=False)):
        raise TypeError("test windows must be valid, ordered and disjoint")
    timed = [(r, utc_ms(r["as_of"]) or 0, (utc_ms(r["label_known_at"]) or 0) + embargo_s * 1000) for r in rows]
    out = []
    for name, start in zip(test_starts, (s or 0 for s in starts), strict=True):
        before = [(r, ready) for r, at, ready in timed if at < start and r["label"] is not None]
        train = [r for r, ready in before if ready <= start]
        test = [r for r, at, _ in timed if start <= at < start + length]
        out.append(Fold(name, train, test, len(before) - len(train), len(train) >= min_train and any(r["label"] is not None for r in test)))
    return out


def brier(pairs: Sequence[Sequence[Any]]) -> Fraction:
    return total((exact(p[0]) - p[1]) ** 2 for p in pairs) / len(pairs)


def auc(pairs: Sequence[Sequence[Any]]) -> Fraction | None:
    """Chance that a random event outranks a random other row of the same fold; a tie counts half.

    Pairs are never formed across folds, because each fold has its own fitted predictor. None when no fold has both.
    """
    twice = n = 0
    groups: dict[Any, tuple[list[Fraction], list[Fraction]]] = {}
    for p in pairs:
        groups.setdefault(p[2] if len(p) > 2 else None, ([], []))[p[1]].append(exact(p[0]))
    for others, events in groups.values():
        n += len(events) * len(others)
        twice += sum(2 if a > b else a == b for a in events for b in others)
    return Fraction(twice, 2 * n) if n else None


def _naive(train: list[dict[str, Any]], _: Any) -> str:
    """The event rate of the training rows."""
    return text(total(r["label"] for r in train) / len(train))


def _measured(xs: Sequence[dict[str, Any]], names: Sequence[str], min_events: int) -> dict[str, Any]:
    events = sum(x["label"] == 1 for x in xs)
    base = {"rows": len(xs), "events": events, "non_events": len(xs) - events}
    if min(events, len(xs) - events) < min_events:
        return {**base, "status": "insufficient_events", "metrics": None}
    metrics = {}
    for k in names:
        pairs = [(x["p"][k], x["label"], x["fold"]) for x in xs]
        ranked = auc(pairs)
        metrics[k] = {"brier": fixed(brier(pairs), 6), "auc": None if ranked is None else fixed(ranked, 6)}
    return {**base, "status": "measured", "metrics": metrics}


def _plan_problems(rows: Sequence[Any], cohort: Any, plan: Any, predictors: Mapping[str, Predictor], min_events: Any) -> list[str]:
    out = row_problems(rows, get(plan, "evaluated_at"), get(plan, "label_horizon_s"))
    out += [f"survivorship:{x}" for x in survivorship_gaps(rows, cohort, get(plan, "dates"))]
    features = get(plan, "features")
    if not isinstance(features, list) or not features:
        out.append("features_undeclared")
    else:
        out += [f"feature_missing:{f}" for f in features if any(isinstance(x := get(r, "features"), Mapping) and f not in x for r in rows)]
    if "naive" in predictors:
        out.append("reserved_predictor_name:naive")
    if not whole(min_events, 1):
        out.append("min_events_undeclared")
    if "incumbent" not in predictors:
        out.append("incumbent_baseline_missing")
    return out


def _blocked(problems: list[str]) -> dict[str, Any]:
    return seal({"schema": "dsi.walk-forward/1", "status": "blocked", "problems": problems, "folds": [], "windows": {}})


def _predictions(found: Sequence[Fold], features: Sequence[str], everyone: Mapping[str, Predictor]) -> tuple[list[dict[str, Any]], list[str]]:
    invalid, scored = set(), []

    def see(r: Row) -> dict[str, Any]:
        """A predictor gets these three and nothing else: even the time a label becomes known can give it away."""
        return deepcopy({"entity": r["entity"], "as_of": r["as_of"], "features": {f: r["features"][f] for f in features}})

    for i, fold in enumerate(found):
        for r in fold.test if fold.usable else []:
            if r["label"] is None:
                continue
            p = {}
            for name, predict in everyone.items():
                p[name] = predict([{**see(t), "label": t["label"]} for t in fold.train], see(r))
                if not is_exact(p[name]) or not 0 <= exact(p[name]) <= 1:
                    invalid.add(f"probability_invalid:{name}")
            window = known(r, "window")
            scored.append({"fold": i, "window": "unlabelled" if window is None else window, "label": r["label"], "p": p})
    return scored, sorted(invalid, key=order)


def walk_forward(*, rows: Sequence[Any], cohort: Any, plan: Any, predictors: Mapping[str, Predictor], min_events: Any = None, subject: Any = None) -> dict[str, Any]:
    """plan: {dates, features, evaluated_at, label_horizon_s, test_starts, test_length_s, embargo_s}.

    `subject` names the candidate, from `subject_of()`. Every predictor is scored beside `naive`, the event rate of the
    training rows. Quiet and stress windows are reported apart. Too few events, or a missing class, gives no number.
    """
    problems = _plan_problems(rows, cohort, plan, predictors, min_events)
    if problems:
        return _blocked(problems)
    timing = {k: plan.get(k) for k in ("test_starts", "test_length_s", "embargo_s")}
    found = folds(rows, **timing, **({"min_train": plan["min_train"]} if "min_train" in plan else {}))
    scored, invalid = _predictions(found, plan["features"], {"naive": _naive, **predictors})
    if invalid:
        return _blocked(invalid)
    names, members = sorted({"naive", *predictors}, key=order), cohort["members"]
    windows = sorted({x["window"] for x in scored}, key=order)
    return seal(
        {
            "schema": "dsi.walk-forward/1",
            "status": "completed" if scored else "no_usable_fold",
            "problems": [],
            "subject": subject,
            "cohort_digest": digest(cohort),
            "plan_digest": digest(plan),
            "rows_digest": digest(rows),
            "members": len(members),
            "delisted": sum(m["delisted_at"] is not None for m in members),
            "predictors": names,
            "embargo_s": plan["embargo_s"],
            "folds": [
                {"start": f.start, "train": len(f.train), "test": len(f.test), "embargoed": f.embargoed, "unlabelled": sum(r["label"] is None for r in f.test), "usable": f.usable}
                for f in found
            ],
            "overall": _measured(scored, names, min_events),
            "windows": {w: _measured([x for x in scored if x["window"] == w], names, min_events) for w in windows},
        }
    )
