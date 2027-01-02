"""Point-in-time features. A value counts at a time only when it was known then, and a label only when its horizon has ended."""

from __future__ import annotations

import math
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Context, Decimal, localcontext
from itertools import pairwise
from typing import Any

from ...core.canonical import digest
from ...core.errors import fail
from ...core.jsre import js
from ...core.kit import has_exactly, is_digest, is_int
from ...core.times import iso, utc_ms
from ...datasets.facts import SCOPE, observation_id

Json = dict[str, Any]
#: The row format of the dataset package (#212).
ROW = ("schema", "id", "entity", "event_at", "known_at", "fetched_at", "values", "missing", "source_id", "source_digest", "correction_of", "group", "scope")
MANIFEST = ("schema", "id", "version", "purpose", "synthetic", "rights", "features", "label", "source_digests")
FEATURE = ("name", "value", "transform", "unit", "window_seconds", "max_age_seconds")
LABEL = ("value", "kind", "horizon_seconds", "classes", "unit", "coverage")
COVERAGE = ("mode", "cadence_seconds", "endpoint_tolerance_seconds", "max_delay_seconds")
OUTCOME_STATUS = {"confirmed", "outage", "reorg", "unconfirmed", "competing"}
DECIMAL_TEXT = re.compile(r"[+-]?(?:[0-9]{1,128}(?:\.[0-9]{0,128})?|\.[0-9]{1,128})(?:[eE][+-]?[0-9]{1,4})?")
# The admitted inputs span at most 456 decimal positions. Leave room for summing an entire window.
WINDOW_DECIMAL_CONTEXT = Context(prec=512)
TRANSFORMS = ("last", "change", "mean", "count")
_NAME = js(r"^[a-z][a-z0-9_]{0,63}$")


@dataclass(slots=True)
class Seen:
    """One row in the form that the lab computes with. Values are exact text until a feature needs an estimate."""

    id: str
    entity: str
    scope: tuple[str | None, ...]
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
    subject: str = ""
    label_sources: tuple[str, ...] = ()
    label_status: str = "pending"
    label_event: int | None = None
    feature_trace: dict[str, tuple[str | None, tuple[str, ...]]] | None = None

    @property
    def identity(self) -> str:
        return self.subject or self.entity

    @property
    def identity_at(self) -> tuple[str, int]:
        return self.identity, self.at

    @property
    def sources(self) -> tuple[str, ...]:
        return self.lineage or (self.group,)


def check_manifest(m: Any) -> Json:
    if not has_exactly(m, MANIFEST) or m["schema"] != "dsi.feature-manifest.v2" or not isinstance(m["synthetic"], bool):
        fail("usage", "bad_feature_manifest")
    if m["purpose"] != "research":
        fail("refused", "dataset_not_for_research")
    if not isinstance(m["features"], list) or not m["features"] or not isinstance(m["source_digests"], list) or not all(map(is_digest, m["source_digests"])):
        fail("usage", "bad_feature_manifest")
    for f in m["features"]:
        if not has_exactly(f, FEATURE) or not _NAME.search(str(f["name"])) or f["transform"] not in TRANSFORMS or not _NAME.search(str(f["unit"])):
            fail("usage", "bad_feature")
        if not is_int(f["window_seconds"], 1) or not is_int(f["max_age_seconds"], 1):
            fail("usage", "bad_feature")
    label = m["label"]
    if not has_exactly(label, LABEL) or label["kind"] not in ("class", "number") or not is_int(label["horizon_seconds"], 1):
        fail("usage", "bad_label")
    if not _NAME.search(str(label["unit"])):
        fail("usage", "bad_label_unit")
    classes = label["classes"]
    if label["kind"] == "class":
        if not isinstance(classes, list) or len(classes) < 2 or not all(isinstance(c, str) and c for c in classes) or len(set(classes)) != len(classes):
            fail("usage", "bad_label")
    elif classes is not None:
        fail("usage", "bad_label")
    coverage = label["coverage"]
    if not has_exactly(coverage, COVERAGE) or not is_int(coverage["max_delay_seconds"], 0):
        fail("usage", "bad_outcome_coverage")
    if label["kind"] == "class":
        cadence = coverage["cadence_seconds"]
        if (coverage["mode"] != "any_event" or not is_int(cadence, 1) or label["horizon_seconds"] % cadence
                or coverage["endpoint_tolerance_seconds"] is not None):
            fail("usage", "bad_outcome_coverage")
    elif (coverage["mode"] != "endpoint" or coverage["cadence_seconds"] is not None
          or not is_int(coverage["endpoint_tolerance_seconds"], 0)
          or coverage["endpoint_tolerance_seconds"] >= label["horizon_seconds"]):
        fail("usage", "bad_outcome_coverage")
    if len({f["name"] for f in m["features"]}) != len(m["features"]):
        fail("usage", "duplicate_feature")
    return dict(m)


def observation_scope(entity: object, scope: Any) -> tuple[str | None, ...]:
    def valid(value: Any) -> bool:
        return isinstance(value, str) and 0 < len(value) <= 200 and value.strip() == value

    if not valid(entity) or not has_exactly(scope, SCOPE) or not valid(scope["network"]):
        fail("refused", "observation_scope_missing")
    if any(v is not None and not valid(v) for v in scope.values()):
        fail("refused", "observation_scope_invalid")
    if scope["deployment"] is not None and (scope["protocol"] is None or scope["version"] is None):
        fail("refused", "observation_scope_ambiguous")
    if scope["market"] is not None and scope["deployment"] is None:
        fail("refused", "observation_scope_ambiguous")
    return tuple(scope[k] for k in SCOPE)


def scoped_subject(entity: str, scope: tuple[str | None, ...]) -> str:
    return digest([entity, *scope])


def read_rows(rows: Sequence[Mapping[str, Any]]) -> list[Seen]:
    out, by_id = [], {}
    for r in rows:
        if not has_exactly(r, ROW) or r["schema"] != "dsi.observation.v1" or not is_digest(r["source_digest"]):
            fail("usage", "bad_observation")
        scope = observation_scope(r["entity"], r["scope"])
        event, known, fetched = (utc_ms(r[k]) for k in ("event_at", "known_at", "fetched_at"))
        if event is None or known is None or known < event:
            fail("refused", "observation_known_before_it_happened")
        if fetched is None or fetched < known:
            fail("refused", "observation_fetched_before_known")
        if not isinstance(r["id"], str) or not isinstance(r["values"], dict) or not isinstance(r["missing"], dict):
            fail("usage", "bad_observation")
        if r["id"] in by_id:
            fail("refused", "duplicate_observation")
        for name, value in r["values"].items():
            if value is None and not r["missing"].get(name):
                fail("refused", "missing_value_without_reason")
            if value is not None and not isinstance(value, str):
                fail("refused", "value_not_exact_text")
        if r["id"] != observation_id(r):
            fail("refused", "observation_identity_mismatch")
        if r["correction_of"] is not None and not isinstance(r["correction_of"], str):
            fail("refused", "invalid_observation_correction")
        if r["group"] is not None and not isinstance(r["group"], str):
            fail("refused", "invalid_observation_group")
        seen = Seen(r["id"], r["entity"], scope, event, known, r["values"], r["group"], digest(r), r["correction_of"])
        out.append(seen)
        by_id[seen.id] = seen
    corrections = set()
    for r in out:
        if r.correction_of is None:
            continue
        old = by_id.get(r.correction_of)
        if (old is None or old.entity != r.entity or old.scope != r.scope or old.event != r.event or old.known >= r.known
                or old.id in corrections):
            fail("refused", "invalid_observation_correction")
        corrections.add(old.id)
    return out


def number_of(text: str | None) -> float | None:
    """Binary64 estimate, with at most 1e-15 relative narrowing error."""
    return None if text is None else _narrow(_decimal_of(text))


def _decimal_of(text: str) -> Decimal:
    if len(text) > 264 or DECIMAL_TEXT.fullmatch(text) is None:
        fail("refused", "value_not_a_number")
    return Decimal(text)


def _narrow(value: Decimal) -> float:
    if value.is_zero():
        return 0.0
    if value.adjusted() > 308:
        fail("refused", "numeric_overflow")
    if value.adjusted() < -324:
        fail("refused", "numeric_underflow")
    estimate = float(value)
    if not math.isfinite(estimate):
        fail("refused", "numeric_overflow")
    if estimate == 0:
        fail("refused", "numeric_underflow")
    # Normal binary64 conversion has relative error below the registered bound.
    # In the subnormal range the same number of bits is no longer available.
    if abs(estimate) < 2.0 ** -1022:
        exact_n, exact_d = value.as_integer_ratio()
        rounded_n, rounded_d = estimate.as_integer_ratio()
        if abs(rounded_n * exact_d - exact_n * rounded_d) * 10**15 > abs(exact_n * rounded_d):
            fail("refused", "numeric_precision_loss")
    return estimate


def model_number(text: str | None) -> float | None:
    return None if text is None else _lab_estimate(_decimal_of(text))


def _lab_estimate(value: Decimal, *, upper: float = 1e100) -> float:
    # The lab squares values and computes residuals, unlike the standalone converter.
    estimate = _narrow(value)
    if estimate != 0 and not 1e-100 <= abs(estimate) <= upper:
        fail("refused", "numeric_outside_lab_range")
    return estimate


def finite_result(value: float) -> float:
    if not math.isfinite(value):
        fail("refused", "nonfinite_lab_result")
    return value


class History:
    """All rows of one entity. view(at) shows what was known at that time, with the corrections of that time."""

    def __init__(self, rows: Sequence[Seen]) -> None:
        self._rows = sorted(rows, key=lambda r: (r.event, r.known, r.id))
        self._events = [r.event for r in self._rows]
        self.first_known = min((r.known for r in self._rows), default=None)
        self._first_known = {}
        for r in sorted(rows, key=lambda r: r.known):
            self._first_known[r.id] = self._first_known[r.correction_of] if r.correction_of else r.known

    def reported_in_time(self, r: Seen, max_delay: int) -> bool:
        return self._first_known[r.id] - r.event <= max_delay

    def view(self, at: int, *, since: int, until: int) -> list[Seen]:
        """Rows with since < event <= until that were known at `at`. Of one event the version known last counts."""
        lo, hi = bisect_right(self._events, since), bisect_right(self._events, until)
        known = [r for r in self._rows[lo:hi] if r.known <= at]
        replaced = {r.correction_of for r in known if r.correction_of}
        return [r for r in known if r.id not in replaced]


@dataclass(slots=True)
class FeatureValue:
    estimate: float | None
    observations: list[Seen]
    gap: str | None = None


def _feature(f: Json, history: History, at: int) -> FeatureValue:
    rows = history.view(at, since=at - f["window_seconds"] * 1000, until=at)
    if f["transform"] == "count":
        return FeatureValue(float(len(rows)), rows)
    given = []
    for r in rows:
        if (text := r.values.get(f["value"])) is not None:
            exact = _decimal_of(text)
            given.append((r, exact, _lab_estimate(exact)))
    if not given:
        declared = [r for r in rows if f["value"] in r.values]
        return FeatureValue(None, declared, "missing_value" if declared else "no_observation")
    if at - given[-1][0].event > f["max_age_seconds"] * 1000:
        return FeatureValue(None, [given[-1][0]], "stale")
    # A content-ID sort supplies a stable order, but cannot adjudicate conflicting observations.
    if f["transform"] == "last":
        latest_at = given[-1][0].event
        given = [entry for entry in given if entry[0].event == latest_at]
    if any(a[0].event == b[0].event and a[1] != b[1] for a, b in pairwise(given)):
        fail("refused", "conflicting_feature_observations")
    used = [r for r, _, _ in given]
    if f["transform"] == "last":
        return FeatureValue(given[-1][2], used)
    with localcontext(WINDOW_DECIMAL_CONTEXT):
        if f["transform"] == "change":
            if used[0].event == used[-1].event:
                return FeatureValue(None, used, "insufficient_history")
            return FeatureValue(_lab_estimate(given[-1][1] - given[0][1], upper=2e100), [used[0], used[-1]])
        return FeatureValue(_lab_estimate(sum(v for _, v, _ in given) / len(given)), used)


@dataclass(frozen=True, slots=True)
class Outcome:
    status: str
    known: int
    value: str | float | None = None
    rows: tuple[Seen, ...] = ()
    event: int | None = None
    reason: str | None = None


def _label(label: Json, history: History, at: int, until: int, exit_at: int | None, gap: str | None) -> Outcome:
    """Resolve the registered target from confirmed observations available at the cutoff."""
    end = at + label["horizon_seconds"] * 1000
    policy = label["coverage"]
    rows = history.view(until, since=at, until=end)
    available = [r for r in rows if label["value"] in r.values or "outcome_status" in r.values]
    covered, blockers, reasons = defaultdict(list), [], set()
    for r in available:
        status = r.values.get("outcome_status")
        if status not in OUTCOME_STATUS:
            fail("refused", "invalid_outcome_status")
        if status == "competing":
            exit_at = r.event if exit_at is None else min(r.event, exit_at)
        elif status != "confirmed" or not history.reported_in_time(r, policy["max_delay_seconds"] * 1000):
            blockers.append(r)
            reasons.add(status if status != "confirmed" else "late_report")
        elif r.values.get(label["value"]) is not None:
            covered[r.event].append(r)
    if exit_at is not None:
        covered = {t: rs for t, rs in covered.items() if t < exit_at}
    evidence = []
    blocked_times = {r.event for r in blockers}
    for t, rs in sorted(covered.items()):
        if t in blocked_times or len({r.values[label["value"]] for r in rs}) != 1:
            if t not in blocked_times:
                reasons.add("conflicting_outcomes")
            blockers.extend(rs)
        else:
            evidence.extend(rs)
    known = max(end, max((r.known for r in available), default=end))
    if label["kind"] == "class":
        if any(r.values[label["value"]] not in label["classes"] for r in evidence):
            fail("refused", "label_outside_its_classes")
        event = next((r for r in evidence if r.values[label["value"]] != label["classes"][0]), None)
        if event is not None:
            return Outcome("event", max(end, event.known), event.values[label["value"]], (event,), event.event)
    if exit_at is not None:
        return Outcome("competing", known, event=exit_at)
    if gap is not None:
        return Outcome("unknown", known, reason=gap)
    if label["kind"] == "class":
        step = policy["cadence_seconds"] * 1000
        schedule = [at, *(r.event for r in evidence), end]
        slots = {(event - at - 1) // step for event in schedule[1:-1]}
        if not blockers and len(slots) == (end - at) // step and all(b - a <= step for a, b in pairwise(schedule)):
            return Outcome("no_event", known, label["classes"][0], tuple(evidence), end)
    else:
        earliest = end - policy["endpoint_tolerance_seconds"] * 1000
        if evidence and evidence[-1].event >= earliest and all(r.event < earliest for r in blockers):
            endpoint = evidence[-1]
            return Outcome("endpoint", max(end, endpoint.known), model_number(endpoint.values[label["value"]]), (endpoint,), endpoint.event)
    return Outcome("unknown", known, reason=",".join(sorted(reasons))) if blockers else Outcome("censored", known, reason="incomplete_horizon")


def visible_rows(rows: Sequence[Mapping[str, Any]], until: int) -> list[Mapping[str, Any]]:
    # Keep malformed timestamps for normal validation. A valid future timestamp cannot disclose the payload early.
    return [r for r in rows if (known := utc_ms(r.get("known_at"))) is None or known <= until]


def build(
    manifest: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], times: Sequence[int], *, until: int,
    decisions_only: bool = False, exit_at: Callable[[str, int, int], int | None] | None = None,
    coverage_gap: Callable[[str, int, int], str | None] | None = None,
    eligible: Callable[[str, int], bool] | None = None,
    declared: Sequence[tuple[str, tuple[str | None, ...]]] = (), exclusions: dict[tuple[str, int], str] | None = None, trace_features: bool = False,
) -> tuple[list[Example], Json]:
    """Build scoped features as of each decision and score only observable outcomes."""
    m = check_manifest(manifest)
    rows = visible_rows(rows, until)
    if {r.get("source_digest") for r in rows if isinstance(r.get("source_digest"), str)} - set(m["source_digests"]):
        fail("refused", "source_not_in_manifest")
    by: dict[tuple[str, tuple[str | None, ...]], list[Seen]] = defaultdict(list)
    for r in read_rows(rows):
        by[r.entity, r.scope].append(r)
    out, counts, audit = [], Counter(), Counter()
    span = m["label"]["horizon_seconds"] * 1000
    dates = sorted(set(times))
    for entity, scope in set(by).union(declared):
        own = by.get((entity, scope), [])
        subject = scoped_subject(entity, scope)
        history = History(own)
        for at in dates:
            in_cohort = eligible is None or eligible(subject, at)
            known_subject = history.first_known is not None and history.first_known <= at
            if not known_subject and (eligible is None or not in_cohort):
                continue
            if decisions_only:
                outcome = Outcome("pending", at)
            elif at + span > until:
                outcome = Outcome("pending", at + span)
            else:
                ending = exit_at(subject, at, until) if exit_at is not None else None
                gap = coverage_gap(subject, at, until) if coverage_gap is not None else None
                if not own and ending is None and gap is None:
                    # The cohort must reject a wholly absent market without an independently recorded cause.
                    continue
                outcome = _label(m["label"], history, at, until, ending, gap)
            if in_cohort:
                audit[scope[0], at, outcome.status, outcome.reason or ""] += 1
            if outcome.value is None and not decisions_only:
                if in_cohort:
                    counts[outcome.status] += 1
                if exclusions is not None:
                    exclusions[subject, at] = outcome.status
                continue
            made = {f["name"]: _feature(f, history, at) for f in m["features"]}
            used = [r for value in made.values() if value.estimate is not None for r in value.observations]
            x = {name: value.estimate for name, value in made.items()}
            trace = ({name: (value.gap, tuple(sorted(r.id for r in value.observations))) for name, value in made.items()} if trace_features else None)
            before = history.view(at, since=at - 10 * span, until=at)
            # Keep source lineage global: a verified shared source may link distinct markets.
            last_row = next((r for r in reversed(before) if r.values.get("outcome_status") == "confirmed"
                             and r.values.get(m["label"]["value"]) is not None), None)
            lineage = {r.group for r in used if r.group}
            lineage.update(r.group for r in before if r.event == before[-1].event and r.group)
            if last_row is not None and last_row.group:
                lineage.add(last_row.group)
            sources = tuple(sorted(lineage))
            group = sources[0] if sources else f"{subject}/{at}"
            last = None if last_row is None else last_row.values[m["label"]["value"]]
            key = digest([[k, None if v is None else repr(v)] for k, v in sorted(x.items())])
            out.append(Example(
                entity, at, group, x, outcome.value, outcome.known, tuple(sorted({r.digest for r in used})),
                max((r.known for r in used), default=at), model_number(last) if m["label"]["kind"] == "number" else last, key,
                sources, subject, tuple(sorted(r.digest for r in outcome.rows)), outcome.status, outcome.event, trace))
    left = {"label_not_known_yet": counts["pending"], "label_missing": sum(counts.values()) - counts["pending"],
            "by_network_and_time": [{"network": net, "at": iso(at), "status": status, "reason": reason or None, "count": n}
                                    for (net, at, status, reason), n in sorted(audit.items())]}
    return sorted(out, key=lambda e: (e.at, e.entity, e.identity)), left
