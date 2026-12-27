"""Checks of a point-in-time dataset and its folds, for research estimates (#217). It trains nothing.

A row: {"id", "entity", "as_of", "resolved_at", "label", "features": {name: {"value", "event_at", "observed_at"}}}.
`resolved_at` is when the label became known. A fold: {"train": [id], "test": [id]}.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import digest, seal
from ..core.times import utc_ms
from ..protocol.values import exactly, in_order, is_count, is_list, is_number, text

Json = dict[str, Any]
_ROW = ("id", "entity", "as_of", "resolved_at", "label", "features")
_FEATURE = ("value", "event_at", "observed_at")
HOUR_MS = 3_600_000


def _row_problems(row: Json) -> list[str]:
    at, resolved, found = utc_ms(row["as_of"]), utc_ms(row["resolved_at"]), []
    if at is None or resolved is None:
        return ["time_invalid"]
    if resolved <= at:
        found.append("label_known_before_the_forecast")
    for name, f in row["features"].items():
        event, seen = utc_ms(f["event_at"]), utc_ms(f["observed_at"])
        if event is None or seen is None:
            found.append(f"feature_time_invalid:{name}")
        elif seen < event:
            found.append(f"observed_before_it_happened:{name}")
        elif seen > at:  # the event may be old: what counts is when it could be known
            found.append(f"feature_from_the_future:{name}")
    return found


def _copies_of_label(rows: Sequence[Json]) -> list[str]:
    """A feature that equals the label in every row is the label under another name."""
    names = set.intersection(*(set(r["features"]) for r in rows)) if rows else set()
    varied = len({digest(r["label"]) for r in rows}) > 1
    return [f"feature_is_the_label:{n}" for n in in_order(names) if varied and all(digest(r["features"][n]["value"]) == digest(r["label"]) for r in rows)]


def dataset_problems(rows: Any) -> list[str]:
    def readable(r: Any) -> bool:
        return exactly(r, _ROW) and text(r["id"]) and text(r["entity"]) and isinstance(r["features"], Mapping) and all(exactly(f, _FEATURE) for f in r["features"].values())

    if not is_list(rows) or not rows or not all(map(readable, rows)):
        return ["structure"]
    found = [] if len({r["id"] for r in rows}) == len(rows) else ["duplicate_id"]
    seen: dict[str, str] = {}
    for r in rows:
        found += [f"{p}:{r['id']}" for p in _row_problems(r)]
        twin = seen.setdefault(digest([r["entity"], r["as_of"], {k: f["value"] for k, f in r["features"].items()}]), r["id"])
        if twin != r["id"]:
            found.append(f"duplicate_row:{twin}:{r['id']}")
    return found + _copies_of_label(rows)


def fold_problems(rows: Sequence[Json], folds: Any, *, embargo_hours: int, grouped: bool) -> list[str]:
    """Walk-forward folds: every label of the training part was known before the test part began, with a gap.

    `grouped` also keeps an entity out of the training part when it is tested. It answers another question (new entities) and
    is not needed for a forecast about known ones.
    """
    if not is_list(folds) or not folds or not is_count(embargo_hours) or not all(exactly(f, ("train", "test")) and f["train"] and f["test"] for f in folds):
        return ["folds"]
    by_id, found = {r["id"]: r for r in rows}, []
    tested: set[str] = set()
    last_start = None
    for i, fold in enumerate(folds):
        if any(n not in by_id for n in (*fold["train"], *fold["test"])):
            return ["fold_with_unknown_row"]
        train, test = ([by_id[n] for n in fold[k]] for k in ("train", "test"))
        start = min(utc_ms(r["as_of"]) or 0 for r in test)
        if set(fold["train"]) & set(fold["test"]):
            found.append(f"row_in_both_parts:{i}")
        late = sum((utc_ms(r["resolved_at"]) or 0) + embargo_hours * HOUR_MS > start for r in train)
        if late:
            found.append(f"label_not_known_at_test_start:{i}:{late}")
        if grouped and {r["entity"] for r in train} & {r["entity"] for r in test}:
            found.append(f"entity_in_both_parts:{i}")
        if tested & set(fold["test"]):
            found.append(f"tested_twice:{i}")
        if last_start is not None and start <= last_start:
            found.append(f"folds_not_in_time_order:{i}")
        tested |= set(fold["test"])
        last_start = start
    return found


def walk_forward(rows: Sequence[Json], *, starts: Sequence[str], embargo_hours: int) -> list[Json]:
    """Reference folds with a growing training part. The last start only ends the fold before it."""
    marks = [utc_ms(s) for s in starts]
    if len(marks) < 2 or None in marks or marks != sorted(set(marks), key=lambda m: m or 0):
        raise TypeError("starts")
    folds = []
    for start, end in zip(marks, marks[1:], strict=False):
        assert start is not None and end is not None  # noqa: S101
        test = [r["id"] for r in rows if start <= (utc_ms(r["as_of"]) or 0) < end]
        train = [
            r["id"]
            for r in rows
            if (utc_ms(r["resolved_at"]) or 0) + embargo_hours * HOUR_MS <= min((utc_ms(r2["as_of"]) or 0 for r2 in rows if r2["id"] in set(test)), default=start)
        ]
        if train and test:
            folds.append({"train": train, "test": test})
    return folds


def forecast_problems(rows: Sequence[Json], folds: Sequence[Json], forecasts: Any) -> list[str]:
    """Every tested row has one forecast per system, made between `as_of` and the moment the answer was known."""
    if not is_list(forecasts) or not all(exactly(f, ("row", "p", "made_at")) for f in forecasts):
        return ["structure"]
    tested = {n for f in folds for n in f["test"]}
    by_id, given, found = {r["id"]: r for r in rows}, [f["row"] for f in forecasts], []
    if len(set(given)) != len(given):
        found.append("forecast_twice")
    if set(given) - tested:
        found.append("forecast_for_untested_row")
    if tested - set(given):
        found.append(f"forecast_missing:{len(tested - set(given))}")
    for f in forecasts:
        if f["p"] is not None and (not is_number(f["p"]) or not 0 <= f["p"] <= 1):
            found.append(f"not_a_probability:{f['row']}")
        row, made = by_id.get(f["row"]), utc_ms(f["made_at"])
        if row and (made is None or not (utc_ms(row["as_of"]) or 0) <= made < (utc_ms(row["resolved_at"]) or 0)):
            found.append(f"made_at_the_wrong_time:{f['row']}")
    return found


def dataset_report(rows: Any, folds: Any, *, embargo_hours: int, grouped: bool) -> Json:
    found = dataset_problems(rows)
    if "structure" not in found and "time_invalid" not in {p.split(":")[0] for p in found}:
        found += fold_problems(rows, folds, embargo_hours=embargo_hours, grouped=grouped)
    return seal({"schema": "dsi.portfolio-dataset/1", "clean": not found, "problems": found, "rows_digest": digest(rows), "folds_digest": digest(folds)})
