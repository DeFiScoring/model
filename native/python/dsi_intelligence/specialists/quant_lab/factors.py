"""A factor study: does one value that was known at a date put the entities in the order of a later outcome?

The study is frozen first. freeze() gets no rows, so it cannot depend on an outcome. The run then refuses other data, another
cohort and a factor that is not in the frozen study, and it corrects for every factor that was tried, also for the dropped ones.

The test gives each entity the whole factor history of another one. Entities and factors that move slowly agree by chance on every
date in the same way, so many dates are no many proofs. Drawing dates again would miss that.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from ...core.canonical import digest
from ...core.errors import fail
from ...core.kit import has_exactly, is_int
from ...core.times import iso, utc_ms
from .cohort import compare, read_cohort
from .experiment import refuse_real_run
from .features import Example, build, check_manifest, observation_scope, scoped_subject, visible_rows
from .metrics import rounded
from .models import solve

Json = dict[str, Any]
STUDY, RESULT = "dsi.lab-factor-study.v2", "dsi.lab-factor-result.v2"
PLAN = ("id", "factors", "dropped", "min_entities", "min_dates", "block_dates", "draws", "seed", "regimes", "frozen_at")
ALPHA, ROUNDS = 0.05, 400
#: Shares of the entities on which a relation that was shown is looked for again.
SHARES = (0.8, 0.6, 0.4, 0.2)
NOTICE = "Research only. Rank relations in made-up data: no return, score, advice or probability of record."
CORRECTION = "Holm, over all factors that were tried. A dropped one counts as a test without a relation."


# --- the frozen study -----------------------------------------------------------------------------------------------------


def _plan_problem(p: Any) -> str | None:
    if not has_exactly(p, PLAN) or not isinstance(p["id"], str) or not isinstance(p["seed"], str) or utc_ms(p["frozen_at"]) is None:
        return "fields"
    if not all(isinstance(p[k], list) for k in ("factors", "dropped", "regimes")) or not p["factors"]:
        return "fields"
    if not all(has_exactly(f, ("name", "sign", "why")) and f["sign"] in (1, -1) and f["why"] for f in p["factors"]):
        return "factors"
    if not all(has_exactly(d, ("name", "reason")) and d["reason"] for d in p["dropped"]):
        return "dropped"
    starts = [utc_ms(r["from"]) if has_exactly(r, ("name", "from")) else None for r in p["regimes"]]
    if None in starts or starts != sorted(set(starts)):  # type: ignore[type-var]
        return "regimes"
    if not is_int(p["min_entities"], 5) or not is_int(p["min_dates"], 2) or not is_int(p["block_dates"], 1) or not is_int(p["draws"], 99):
        return "limits"
    return None


def _overlap(times: Sequence[int], span: int) -> int:
    """The most dates whose horizons share a moment. The outcomes of so many dates are partly the same."""
    return max(sum(t <= u < t + span for u in times) for t in times)


def freeze(plan: Mapping[str, Any], *, manifest: Mapping[str, Any], cohort: Mapping[str, Any], times: Sequence[int], until: int) -> Json:
    """The study with its digest. Keep the digest where the person who runs it cannot change it."""
    if why := _plan_problem(plan):
        fail("usage", "bad_factor_plan", why)
    m, dates = check_manifest(manifest), sorted(set(times))
    names = [f["name"] for f in plan["factors"]]
    tried = [*names, *(d["name"] for d in plan["dropped"])]
    if len(set(tried)) != len(tried):
        fail("usage", "factor_twice")
    here = {f["name"] for f in m["features"]}
    if set(names) - here:
        fail("usage", "factor_without_a_feature")
    if here - set(tried):
        # A value that lies there untested today is the finding of tomorrow.
        fail("refused", "feature_not_in_the_study", ", ".join(sorted(here - set(tried))))
    if not dates or plan["block_dates"] < _overlap(dates, m["label"]["horizon_seconds"] * 1000):
        fail("refused", "block_shorter_than_the_horizon")
    if len(tried) / (plan["draws"] + 1) > ALPHA:
        fail("refused", "too_few_draws_for_so_many_tests")
    read_cohort(cohort, require_scoped=True)
    body = {
        "schema": STUDY, **{k: plan[k] for k in PLAN}, "tests": len(tried), "error_rate": ALPHA, "correction": CORRECTION,
        "horizon_seconds": m["label"]["horizon_seconds"],
        "manifest_digest": digest(m), "cohort_digest": digest(cohort), "dates": [iso(t) for t in dates], "until": iso(until)}
    return {**body, "digest": digest(body)}


# --- ranks ----------------------------------------------------------------------------------------------------------------


def _ranks(values: Sequence[float | None]) -> list[float] | None:
    """Ranks around 0 with length 1, ties sharing their mean. A missing value gets the middle. None when all are equal."""
    given = sorted((v, i) for i, v in enumerate(values) if v is not None)
    out, i, middle = [0.0] * len(values), 0, (len(given) - 1) / 2
    while i < len(given):
        j = i
        while j < len(given) and given[j][0] == given[i][0]:
            j += 1
        for _, k in given[i:j]:
            out[k] = (i + j - 1) / 2 - middle
        i = j
    size = math.sqrt(math.fsum(r * r for r in out))
    return [r / size for r in out] if size else None


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return math.fsum(x * y for x, y in zip(a, b, strict=True))


def outcome_of(e: Example, normal: str | None) -> float:
    return float(e.y) if normal is None else float(e.y != normal)


def _last(e: Example, normal: str | None) -> float | None:
    return None if e.last_label is None else float(e.last_label) if normal is None else float(e.last_label != normal)


class _Table:
    """One factor over all dates: (date, entities, ranks of the factor, ranks of the outcome)."""

    def __init__(self, days: Mapping[int, Sequence[Example]], value: Any, normal: str | None, least: int) -> None:
        self.rows: list[tuple[int, tuple[str, ...], list[float], list[float]]] = []
        self.skipped = {"too_few_entities": 0, "factor_equal_or_missing": 0, "outcome_equal": 0}
        for at, es in sorted(days.items()):
            xs = [value(e) for e in es]
            if sum(x is not None for x in xs) < least:
                self.skipped["too_few_entities"] += 1
                continue
            x, y = _ranks(xs), _ranks([outcome_of(e, normal) for e in es])
            if x is None or y is None:
                self.skipped["outcome_equal" if y is None else "factor_equal_or_missing"] += 1
                continue
            self.rows.append((at, tuple(e.identity for e in es), x, y))
        self.each = [(at, _dot(x, y)) for at, _, x, y in self.rows]

    def mean(self) -> float:
        return math.fsum(v for _, v in self.each) / len(self.each)

    def swapped(self, orders: Sequence[Mapping[str, str]]) -> list[float]:
        """The mean after each entity has got the factor history of another one, for each order."""
        parts: dict[tuple[str, ...], list[list[float]]] = {}
        for _, who, x, y in self.rows:
            sums = parts.setdefault(who, [[0.0] * len(who) for _ in who])
            for row, a in zip(sums, x, strict=True):
                for j, b in enumerate(y):
                    row[j] += a * b
        out = []
        for order in orders:
            total = []
            for who, sums in parts.items():
                place = {e: j for j, e in enumerate(who)}
                for i, e in enumerate(who):
                    to = order[e]
                    # An entity that is not there on this date is stepped over, so the others keep their partners.
                    while to not in place:
                        to = order[to]
                    total.append(sums[i][place[to]])
            out.append(math.fsum(total) / len(self.rows))
        return out


def _orders(entities: Sequence[str], draws: int, seed: str) -> list[dict[str, str]]:
    r, out = random.Random(seed), []
    for _ in range(draws):
        to = list(entities)
        r.shuffle(to)
        out.append(dict(zip(entities, to, strict=True)))
    return out


def _chance(seen: float, drawn: Sequence[float]) -> float:
    return (1 + sum(abs(d) >= abs(seen) - 1e-12 for d in drawn)) / (len(drawn) + 1)


def _interval(values: Sequence[float], block: int, seed: str) -> Json:
    """95% interval of the mean. Blocks of dates that follow each other are drawn again, because their horizons overlap."""
    n, r, means = len(values), random.Random(seed), []
    for _ in range(ROUNDS):
        drawn: list[float] = []
        while len(drawn) < n:
            start = r.randrange(n)
            drawn += [values[(start + k) % n] for k in range(block)]
        means.append(math.fsum(drawn[:n]) / n)
    means.sort()
    return {"low": means[int(ROUNDS * 0.025)], "high": means[int(ROUNDS * 0.975) - 1], "block_dates": block}


def holm(chances: Sequence[float], tests: int) -> list[float]:
    """Chances corrected for `tests` tries. Those without a chance here are the largest, so they only raise the factor of the others."""
    out, most = [0.0] * len(chances), 0.0
    for rank, i in enumerate(sorted(range(len(chances)), key=lambda i: (chances[i], i))):
        most = max(most, min(1.0, (tests - rank) * chances[i]))
        out[i] = most
    return out


# --- the study ------------------------------------------------------------------------------------------------------------


def assess(examples: Sequence[Example], study: Mapping[str, Any], *, normal: str | None) -> Json:
    """{factor: what was found}. Each factor has the same dates, entities and orders."""
    days: dict[int, list[Example]] = defaultdict(list)
    for e in examples:
        if e.newest > e.at:
            fail("refused", "leakage_found", "feature_known_after_its_time")
        days[e.at].append(e)
    for es in days.values():
        es.sort(key=lambda e: e.identity)
    names, least = [f["name"] for f in study["factors"]], study["min_entities"]
    everyone = sorted({e.identity for e in examples})
    orders = _orders(everyone, study["draws"], f"{study['seed']}/orders")
    tables = {n: _Table(days, lambda e, n=n: e.x[n], normal, least) for n in names}
    last = _Table(days, lambda e: _last(e, normal), normal, least)
    out, chances = {}, []
    for f in study["factors"]:
        t = tables[f["name"]]
        if len(t.each) < study["min_dates"]:
            out[f["name"]] = {"expected_sign": f["sign"], "dates": len(t.each), "skipped": t.skipped, "verdict": "too_few_dates"}
            chances.append(1.0)
            continue
        drawn = sorted(t.swapped(orders))
        chances.append(_chance(t.mean(), drawn))
        out[f["name"]] = {
            "expected_sign": f["sign"], "dates": len(t.each), "skipped": t.skipped, "mean": t.mean(),
            "interval": _interval([v for _, v in t.each], study["block_dates"], f"{study['seed']}/{f['name']}"),
            "each_date": [{"at": iso(at), "relation": v} for at, v in t.each], "chance": chances[-1],
            "swapped_histories": {"low": drawn[int(len(drawn) * 0.025)], "high": drawn[math.ceil(len(drawn) * 0.975) - 1]},
            "last_outcome": last.mean() if last.each else None, "beyond_the_last_outcome": _beyond(days, f["name"], normal, least),
            "explained_by_the_others": _explained(days, f["name"], [n for n in names if n != f["name"]]), "regimes": _regimes(t, study["regimes"])}
    for f, c in zip(study["factors"], holm(chances, study["tests"]), strict=True):
        r = out[f["name"]]
        if "verdict" in r:
            continue
        r["corrected_chance"] = c
        r["verdict"] = _verdict(r["mean"], r["interval"], c, f["sign"])
        if r["verdict"] == "relation_shown":
            r["fewer_entities"] = _fewer(days, everyone, f, study, normal)
    return out


def _verdict(mean: float, interval: Json, chance: float, sign: int) -> str:
    if chance > ALPHA or interval["low"] <= 0 <= interval["high"]:
        return "no_relation_shown"
    return "relation_shown" if mean * sign > 0 else "relation_against_the_expected_sign"


def _beyond(days: Mapping[int, Sequence[Example]], name: str, normal: str | None, least: int) -> float | None:
    """Mean relation that is left when the last known outcome is held equal."""
    left = []
    for es in days.values():
        both = [e for e in es if e.x[name] is not None and e.last_label is not None]
        x, z, y = _ranks([e.x[name] for e in both]), _ranks([_last(e, normal) for e in both]), _ranks([outcome_of(e, normal) for e in both])
        if len(both) < least or x is None or y is None or z is None:
            continue
        xz, zy = _dot(x, z), _dot(z, y)
        rest = (1 - xz * xz) * (1 - zy * zy)
        if rest > 1e-9:
            left.append((_dot(x, y) - xz * zy) / math.sqrt(rest))
    return math.fsum(left) / len(left) if left else None


def _explained(days: Mapping[int, Sequence[Example]], name: str, others: Sequence[str]) -> float | None:
    """Share of the ranks of this factor that a straight line through the ranks of the others gives. It reads no outcome."""
    if not others:
        return None
    rows: list[tuple[list[float], float]] = []
    for es in days.values():
        mine = _ranks([e.x[name] for e in es])
        if mine is not None:
            theirs = [_ranks([e.x[n] for e in es]) or [0.0] * len(es) for n in others]
            rows += [([t[i] for t in theirs], v) for i, v in enumerate(mine)]
    if not rows:
        return None
    size = range(len(others))
    a = [[math.fsum(x[i] * x[j] for x, _ in rows) + (1e-6 if i == j else 0.0) for j in size] for i in size]
    w = solve(a, [math.fsum(x[i] * y for x, y in rows) for i in size])
    return 1 - math.fsum((y - _dot(w, x)) ** 2 for x, y in rows) / math.fsum(y * y for _, y in rows)


def _regimes(t: _Table, regimes: Sequence[Json]) -> list[Json]:
    starts = [*(utc_ms(r["from"]) or 0 for r in regimes)]
    out = []
    for r, a, b in zip(regimes, starts, [*starts[1:], None][: len(starts)], strict=True):
        part = [v for at, v in t.each if at >= a and (b is None or at < b)]
        out.append({"name": r["name"], "dates": len(part), "mean": math.fsum(part) / len(part) if part else None})
    return out


def _fewer(days: Mapping[int, Sequence[Example]], everyone: Sequence[str], factor: Json, study: Mapping[str, Any], normal: str | None) -> Json:
    """The same test on ever fewer entities, drawn once and before looking. It says how much data the finding needs."""
    mixed = list(everyone)
    random.Random(f"{study['seed']}/fewer").shuffle(mixed)
    steps: list[Json] = []
    for share in SHARES:
        kept = sorted(mixed[: math.ceil(len(mixed) * share)])
        t = _Table({at: [e for e in es if e.identity in set(kept)] for at, es in days.items()}, lambda e: e.x[factor["name"]], normal, study["min_entities"])
        shown = False
        if len(t.each) >= study["min_dates"]:
            # The strictest factor of the correction, because the other factors are not tested again.
            c = min(1.0, study["tests"] * _chance(t.mean(), t.swapped(_orders(kept, study["draws"], f"{study['seed']}/{share}"))))
            between = _interval([v for _, v in t.each], study["block_dates"], f"{study['seed']}/{share}")
            shown = _verdict(t.mean(), between, c, factor["sign"]) == "relation_shown"
        steps.append({"entities": len(kept), "shown": shown})
    return {"steps": steps, "lost_at": next((s["entities"] for s in steps if not s["shown"]), None)}


def run_study(data: Mapping[str, Any], study: Mapping[str, Any], *, frozen_digest: str, only: Sequence[str] = ()) -> Json:
    """data: as synthetic.dataset() gives it. frozen_digest: what was written down at the freeze. only: factors to show, all tested anyway."""
    body = {k: v for k, v in study.items() if k != "digest"}
    if study.get("digest") != frozen_digest or digest(body) != frozen_digest:
        fail("refused", "study_changed_after_the_freeze")
    if set(only) - {f["name"] for f in study["factors"]}:
        fail("refused", "factor_not_in_the_frozen_study")
    refuse_real_run(check_manifest(data["manifest"]))
    now = freeze({k: study[k] for k in PLAN}, manifest=data["manifest"], cohort=data["cohort"], times=data["times"], until=data["until"])
    if now["digest"] != frozen_digest:
        fail("refused", "data_differs_from_the_frozen_study")
    label = data["manifest"]["label"]
    span = label["horizon_seconds"] * 1000
    cohort = read_cohort(data["cohort"], require_scoped=True)
    rows = visible_rows(data["rows"], data["until"])
    exclusions: dict[tuple[str, int], str] = {}
    eligibility = {t: cohort.at(t) for t in data["times"]}
    examples, left_out = build(data["manifest"], rows, data["times"], until=data["until"], exclusions=exclusions,
                               exit_at=lambda identity, at, cutoff: cohort.outcome_exit(identity, at, cutoff, span),
                               coverage_gap=lambda identity, at, cutoff: cohort.coverage_gap(identity, at, cutoff, span),
                               eligible=lambda identity, at: identity in eligibility[at], declared=cohort.subjects)
    subjects = {scoped_subject(r["entity"], observation_scope(r["entity"], r["scope"])) for r in rows}
    examples, survivorship = compare(
        cohort, examples, subjects, data["times"], span=span, until=data["until"], exclusions=exclusions)

    if not examples:
        fail("abstained", "no_examples")
    found = assess(examples, study, normal=label["classes"][0] if label["kind"] == "class" else None)
    out = rounded({
        "schema": RESULT, "id": study["id"], "use": "research_only", "qualification": "unqualified", "notice": NOTICE, "synthetic": True,
        "study_digest": frozen_digest,
        "rows_digest": digest(sorted(rows, key=lambda r: r["id"])), "tests": study["tests"], "dropped": study["dropped"],
        "error_rate": ALPHA, "correction": CORRECTION,
        "examples": len(examples), "left_out": left_out, "survivorship": survivorship, "factors": {n: r for n, r in found.items() if not only or n in only}})
    return {**out, "digest": digest(out)}
