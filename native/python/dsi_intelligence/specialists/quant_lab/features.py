"""Point-in-time features. A value counts at a time only when it was known then, and a label only when its horizon has ended."""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from ...core.canonical import digest
from ...core.errors import fail
from ...core.jsre import js
from ...core.kit import has_exactly, is_digest, is_int
from ...core.times import utc_ms

Json = dict[str, Any]
#: The row format of the dataset package (#212).
ROW = ("schema", "id", "entity", "event_at", "known_at", "fetched_at", "values", "missing", "source_id", "source_digest", "correction_of", "group", "scope")
MANIFEST = ("schema", "id", "version", "purpose", "synthetic", "rights", "features", "label", "source_digests")
FEATURE = ("name", "value", "transform", "window_seconds", "max_age_seconds")
LABEL = ("value", "kind", "horizon_seconds", "classes")
TRANSFORMS = ("last", "change", "mean", "count")
_NAME = js(r"^[a-z][a-z0-9_]{0,63}$")


@dataclass(slots=True)
class Seen:
    """One row in the form that the lab computes with. Values are exact text until a feature needs an estimate."""

    id: str
    entity: str
    event: int
    known: int
    values: Mapping[str, str | None]
    group: str | None
    digest: str
    correction_of: str | None


@dataclass(slots=True)
class Example:
    entity: str
    at: int
    group: str
    x: dict[str, float | None]
    y: Any
    label_known: int
    used: tuple[str, ...]
    #: Newest known_at among the rows of the features. The leakage check compares it with `at`.
    newest: int
    last_label: Any = None
    key: str = field(default="")
    lineage: tuple[str, ...] = ()

    @property
    def sources(self) -> tuple[str, ...]:
        return self.lineage or (self.group,)


def check_manifest(m: Any) -> Json:
    if not has_exactly(m, MANIFEST) or m["schema"] != "dsi.feature-manifest.v1" or not isinstance(m["synthetic"], bool):
        fail("usage", "bad_feature_manifest")
    if m["purpose"] != "research":
        fail("refused", "dataset_not_for_research")
    if not isinstance(m["features"], list) or not m["features"] or not isinstance(m["source_digests"], list) or not all(map(is_digest, m["source_digests"])):
        fail("usage", "bad_feature_manifest")
    for f in m["features"]:
        if not has_exactly(f, FEATURE) or not _NAME.search(str(f["name"])) or f["transform"] not in TRANSFORMS:
            fail("usage", "bad_feature")
        if not is_int(f["window_seconds"], 1) or not is_int(f["max_age_seconds"], 1):
            fail("usage", "bad_feature")
    label = m["label"]
    if not has_exactly(label, LABEL) or label["kind"] not in ("class", "number") or not is_int(label["horizon_seconds"], 1):
        fail("usage", "bad_label")
    if (label["kind"] == "class") != (isinstance(label["classes"], list) and len(label["classes"]) > 1):
        fail("usage", "bad_label")
    if len({f["name"] for f in m["features"]}) != len(m["features"]):
        fail("usage", "duplicate_feature")
    return dict(m)


def read_rows(rows: Sequence[Mapping[str, Any]]) -> list[Seen]:
    out, ids = [], set()
    for r in rows:
        if not has_exactly(r, ROW) or r["schema"] != "dsi.observation.v1" or not is_digest(r["source_digest"]):
            fail("usage", "bad_observation")
        event, known = utc_ms(r["event_at"]), utc_ms(r["known_at"])
        if event is None or known is None or known < event:
            fail("refused", "observation_known_before_it_happened")
        if r["id"] in ids:
            fail("refused", "duplicate_observation")
        ids.add(r["id"])
        for name, value in r["values"].items():
            # A gap needs a reason, so that nobody reads it as zero.
            if value is None and not r["missing"].get(name):
                fail("refused", "missing_value_without_reason")
            if value is not None and not isinstance(value, str):
                fail("refused", "value_not_exact_text")
        out.append(Seen(r["id"], r["entity"], event, known, r["values"], r["group"], digest(r), r["correction_of"]))
    return out


def number_of(text: str | None) -> float | None:
    """An estimate of an exact value. Good for statistics and never for an amount."""
    if text is None:
        return None
    try:
        d = Decimal(text)
    except InvalidOperation:
        fail("refused", "value_not_a_number")
    if not d.is_finite():
        fail("refused", "value_not_a_number")
    return float(d)


class History:
    """All rows of one entity. view(at) shows what was known at that time, with the corrections of that time."""

    def __init__(self, rows: Sequence[Seen]) -> None:
        self._rows = sorted(rows, key=lambda r: (r.event, r.known, r.id))
        self._events = [r.event for r in self._rows]

    def view(self, at: int, *, since: int, until: int) -> list[Seen]:
        """Rows with since < event <= until that were known at `at`. Of one event the version known last counts."""
        lo, hi = bisect_right(self._events, since), bisect_right(self._events, until)
        known = [r for r in self._rows[lo:hi] if r.known <= at]
        replaced = {r.correction_of for r in known if r.correction_of}
        return [r for r in known if r.id not in replaced]


def _feature(f: Json, history: History, at: int) -> tuple[float | None, list[Seen]]:
    rows = history.view(at, since=at - f["window_seconds"] * 1000, until=at)
    if f["transform"] == "count":
        return float(len(rows)), rows
    given = [(r, v) for r in rows if (v := number_of(r.values.get(f["value"]))) is not None]
    # An old value is a gap. Carrying it on without a limit would hide that a source has stopped.
    if not given or at - given[-1][0].event > f["max_age_seconds"] * 1000:
        return None, []
    used = [r for r, _ in given]
    match f["transform"]:
        case "last":
            return given[-1][1], used[-1:]
        case "change":
            return (given[-1][1] - given[0][1], [used[0], used[-1]]) if len(given) > 1 else (None, [])
        case _:
            return sum(v for _, v in given) / len(given), used


def _label(label: Json, history: History, at: int, until: int) -> tuple[Any, int, list[Seen]]:
    """(value, time at which it was known, rows). The final version of each row counts, and the horizon has to be over."""
    end = at + label["horizon_seconds"] * 1000
    rows = [r for r in history.view(until, since=at, until=end) if r.values.get(label["value"]) is not None]
    if not rows:
        return None, end, []
    known = max(end, *(r.known for r in rows))
    if label["kind"] == "number":
        return number_of(rows[-1].values[label["value"]]), known, rows
    said = [r.values[label["value"]] for r in rows]
    if any(s not in label["classes"] for s in said):
        fail("refused", "label_outside_its_classes")
    # The first class is "nothing happened". Any other one within the horizon wins, and the earliest of them.
    return next((s for s in said if s != label["classes"][0]), label["classes"][0]), known, rows


def visible_rows(rows: Sequence[Mapping[str, Any]], until: int) -> list[Mapping[str, Any]]:
    # Keep malformed timestamps for normal validation. A valid future timestamp cannot disclose the payload early.
    return [r for r in rows if (known := utc_ms(r.get("known_at"))) is None or known <= until]


def build(
    manifest: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], times: Sequence[int], *, until: int,
    decisions_only: bool = False, entities: Sequence[str] = (),
) -> tuple[list[Example], Json]:
    """Build features at each decision time and resolve labels as of `until`. Optionally retain decisions awaiting an outcome."""
    m = check_manifest(manifest)
    rows = visible_rows(rows, until)
    seen = read_rows(rows)
    if {r["source_digest"] for r in rows} - set(m["source_digests"]):
        fail("refused", "source_not_in_manifest")
    by: dict[str, list[Seen]] = defaultdict(list)
    for r in seen:
        by[r.entity].append(r)
    out, left = [], {"label_not_known_yet": 0, "label_missing": 0}
    span = m["label"]["horizon_seconds"] * 1000
    dates = sorted(set(times))
    for entity in sorted(set(by) | set(entities)):
        history = History(by[entity])
        for at in dates:
            if decisions_only:
                y, known = None, at
            elif at + span > until:
                left["label_not_known_yet"] += 1
                y, known = None, at + span
            else:
                y, known, _ = _label(m["label"], history, at, until)
                if y is None:
                    left["label_missing"] += 1
            if y is None and not decisions_only:
                continue
            made = {f["name"]: _feature(f, history, at) for f in m["features"]}
            used = [r for _, rs in made.values() for r in rs]
            x = {k: v for k, (v, _) in made.items()}
            before = history.view(at, since=at - 10 * span, until=at)
            # Only the decision's latest visible event can declare its source lineage.
            # Sharing a feature value or reusing an older lookback row is normal.
            lineage = tuple(sorted({r.group for r in before if r.event == before[-1].event and r.group}))
            group = lineage[0] if lineage else f"{entity}/{at}"
            last = next((r.values[m["label"]["value"]] for r in reversed(before) if r.values.get(m["label"]["value"]) is not None), None)
            key = digest([[k, None if v is None else repr(v)] for k, v in sorted(x.items())])
            out.append(Example(
                entity, at, group, x, y, known, tuple(sorted({r.digest for r in used})), max((r.known for r in used), default=at),
                number_of(last) if m["label"]["kind"] == "number" else last, key, lineage))
    return sorted(out, key=lambda e: (e.at, e.entity)), left
