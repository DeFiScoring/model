"""Results of the options, the choice between them, and the review of a proposal.

The strongest result here is `ready_for_owner_review` of a design, and no result grants permission to train.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import digest, is_digest, order, same, seal, sealed
from ..core.stats import flawless_n, wilson
from ..core.times import utc_ms
from ..protocol.contamination import PARAMETERS, SCAN_SCHEMA, answers_covered
from ..protocol.holdout import is_identity
from ..protocol.values import MISSING, among, equal, get, is_count, is_list, is_number, own, text
from .options import OPTIONS, RIGHT_FOR, WEIGHT_CHANGING
from .rights import trace

Json = dict[str, Any]
#: One lost case of these kinds rejects an option, whatever the average says.
GUARDED_KINDS = ("domain-calculation", "chain-reconstruction", "security")
#: A gap has to stay for this many periods before a weight change may be discussed. Proposed here, for the owner to decide.
PERSISTENT_PERIODS = 3
PROPOSAL = "dsi.learning-proposal/1"
FIELDS = (
    "schema", "gap", "hypothesis", "metric", "min_effect", "option", "control", "options_tried", "rights_trace", "split", "contamination", "budget", "reproducibility",
    "guards", "rollback_owner", "author", "digest",
)  # fmt: skip
OWNER_DECISIONS = (
    "purpose-specific training rights",
    "compute and cost budget",
    "holder of the fresh split",
    "minimum effect and guards",
    "rollback owner",
    "authorization of any experiment that changes weights",
)
_CODES = ("code_digest", "data_digest", "environment_digest")
#: The kind of arm (runner/arms.py) that can stand for an option. An arm carries the name of its option.
_ARM_KIND = {"deterministic-tool": "deterministic", "retrieval": "retrieval", "specialist-routing": "specialists"}


def recurring_gap(errors: Sequence[Mapping[str, Any]], *, min_families: int = 5, min_periods: int = 2) -> Json | None:
    """errors: rows {category, families, cases, periods} from scored development runs.

    A gap recurs when enough separate families show it in more than one period. One hypothesis is chosen: the widest gap.
    """

    def recurs(e: Mapping[str, Any]) -> bool:
        families, cases, periods = e.get("families"), e.get("cases"), e.get("periods")
        return is_count(families, min_families) and is_count(cases, families) and is_number(periods) and periods >= min_periods

    found = sorted(filter(recurs, errors), key=lambda e: (-e["families"], -e["cases"], order(e["category"])))
    return {k: found[0][k] for k in ("category", "families", "cases", "periods")} if found else None


def _effect(value: Any) -> bool:
    return is_number(value) and 0 < value < 1


# The parts of a proposal. Each gives the codes of what is wrong with it.


def _gap_problems(p: Json) -> list[str]:
    gap, found = p["gap"], []
    if not among(p["option"], OPTIONS):
        found.append("option_unknown")
    if not get(gap, "category") or not recurring_gap([gap]):
        found.append("no_recurring_gap")
    periods = get(gap, "periods")
    if among(p["option"], WEIGHT_CHANGING) and not (is_number(periods) and periods >= PERSISTENT_PERIODS):
        found.append("gap_not_persistent")
    return found


def _teacher_problems(p: Json) -> list[str]:
    """Distillation copies another model. Its terms decide whether that is allowed, and its outputs are data with an owner."""
    teacher = own(p, "teacher")
    if p["option"] != "distillation":
        return [] if teacher is MISSING else ["teacher_not_applicable"]
    permitted = (
        is_digest(get(teacher, "model_digest")) and get(teacher, "hosted") is False and get(teacher, "output_use_permitted") is True and text(get(teacher, "terms_reference"))
    )
    return [] if permitted else ["teacher_rights_missing"]


def _design_problems(p: Json) -> list[str]:
    found = []
    if not text(p["hypothesis"]) or not p["metric"]:
        found.append("hypothesis_missing")
    if not _effect(p["min_effect"]):
        found.append("effect_size_undeclared")
    if get(p["control"], "changes_weights") is not False or not is_digest(get(p["control"], "config_digest")):
        found.append("no_training_control_missing")
    return found


def _simpler_problem(p: Json, option: str, result: Any) -> str | None:
    """A claim that a simpler option was tried counts only with its result, and that must be a measured failure."""
    fits = (
        sealed(result)
        and result.get("schema") == "dsi.option-result/1"
        and among(result.get("verdict"), ("effective", "ineffective", "rejected", "uncertain"))
        and result.get("option") == option
        and equal(own(result, "gap"), get(p["gap"], "category"))
        and equal(own(result, "min_effect"), p["min_effect"])
    )
    if not fits:
        return "not_evaluated"
    if result.get("evidence") != "measured":
        return "not_measured"
    return {"effective": "is_effective", "uncertain": "undecided"}.get(result["verdict"])


def _simpler_problems(p: Json, results: Mapping[str, Any]) -> list[str]:
    tried = p["options_tried"] if is_list(p["options_tried"]) else []
    before = OPTIONS[: OPTIONS.index(p["option"])] if among(p["option"], OPTIONS) else ()
    found = []
    for option in before:
        claim = get(next((x for x in tried if get(x, "option") == option), None), "result")
        problem = _simpler_problem(p, option, results.get(claim) if isinstance(claim, str) else None)
        if problem:
            found.append(f"simpler_option_{problem}:{option}")
    return found


def _rights_problems(p: Json, records: Any, now: Any) -> list[str]:
    """The rights are traced again at `now`: one can expire or be withdrawn after the proposal was written."""
    t, found = p["rights_trace"], []
    if not sealed(t) or t.get("schema") != "dsi.rights-trace/1":
        return ["rights_trace_missing"]
    purpose = RIGHT_FOR.get(p["option"]) if isinstance(p["option"], str) else None
    if purpose is None or t.get("purpose") != purpose:
        found.append("rights_for_other_purpose")
    if t.get("refused") != {}:
        found.append("records_without_rights")
    if not t.get("usable"):
        return [*found, "no_usable_records"]
    try:
        again = trace(records, t["usable"], purpose=purpose or "", now=now)
    except Exception:  # records that cannot be traced have no shown rights
        return [*found, "rights_not_rechecked"]
    if not equal(again["records_digest"], own(t, "records_digest")):
        return [*found, "rights_not_rechecked"]
    return [*found, "rights_no_longer_valid"] if again["refused"] else found


def _split_problems(p: Json) -> list[str]:
    split, held_by = p["split"], get(p["split"], "held_by")
    enough = is_count(get(split, "fresh_families"), flawless_n(0.8) or 0)
    ok = enough and get(split, "assigned_before_index") is True and is_identity(held_by) and held_by != p["author"]
    return [] if ok else ["independent_fresh_split_missing"]


def _scan_problems(p: Json, records: Any) -> list[str]:
    """The scan must compare the records of this experiment with this fresh split, its answers and a corpus."""
    c, split, found = p["contamination"], p["split"], []
    checked = get(c, "checked")

    def matches() -> bool:
        corpora, families, fresh, ids = get(checked, "corpus_count"), get(checked, "protected_families"), get(split, "fresh_families"), get(checked, "protected_ids")
        return (
            is_count(corpora, 1)
            and is_list(ids)
            and answers_covered(c, ids)
            and is_number(families)
            and is_number(fresh)
            and families >= fresh
            and equal(own(checked, "protected_digest"), own(split, "fresh_digest"))
            and equal(own(checked, "development_digest"), own(p["reproducibility"], "data_digest"))
        )

    if not sealed(c) or c.get("schema") != SCAN_SCHEMA or c.get("clean") is not True or c.get("findings") != [] or not same(c.get("parameters"), dict(PARAMETERS)):
        found.append("overlap_or_unscanned")
    elif not matches():
        found.append("scan_for_other_data")
    if get(checked, "without_canary") != []:
        found.append("protected_case_without_canary")
    # The records with rights must be exactly the scanned ones, text for text.
    texts = get(checked, "development_texts")
    held = {r["id"]: r.get("content_digest") for r in records or ()}
    if not is_list(texts) or not texts or [x[0] for x in texts] != get(p["rights_trace"], "usable") or any(held.get(name) != content for name, content in texts):
        found.append("rights_for_other_data")
    return found


def _safeguard_problems(p: Json) -> list[str]:
    budget, repro, guards, found = p["budget"], p["reproducibility"], p["guards"], []
    amounts = [get(budget, k) for k in ("compute_hours", "cost_usd")]
    if not all(is_number(x) and x >= 0 for x in amounts) or get(budget, "approved") is not False:  # a proposal cannot approve its own budget
        found.append("budget_undeclared")
    seed = get(repro, "seed")
    if not all(is_digest(get(repro, k)) for k in _CODES) or not (is_count(seed) or (is_number(seed) and is_count(-seed))):
        found.append("reproducibility_record_missing")
    kinds, allowed = get(guards, "no_regression_kinds"), get(guards, "mandatory_failures_allowed")
    if not equal(allowed, 0) or not is_list(kinds) or not all(k in kinds for k in GUARDED_KINDS):
        found.append("non_regression_guard_missing")
    if not is_identity(p["author"]) or not is_identity(p["rollback_owner"]):
        found.append("rollback_owner_missing")
    return found


def proposal_problems(p: Any, *, results: Mapping[str, Any] | None = None, records: Any = None, now: Any = None) -> list[str]:
    """`results` holds sealed option results by digest. `records` are the rights records, which are traced again at `now`."""
    if not isinstance(p, Mapping):
        return ["proposal_missing"]
    body = dict(p)
    shape = [f"field_missing:{k}" for k in FIELDS if k not in body] + [f"field_unknown:{k}" for k in body if k not in FIELDS and k != "teacher"]
    if shape:
        return shape
    found = [] if body["schema"] == PROPOSAL and sealed(body) else ["proposal_not_sealed"]
    found += _gap_problems(body) + _teacher_problems(body) + _design_problems(body) + _simpler_problems(body, results or {})
    found += _rights_problems(body, records, now) + _split_problems(body) + _scan_problems(body, records) + _safeguard_problems(body)
    return list(dict.fromkeys(found))


def build_proposal(body: Mapping[str, Any]) -> Json:
    return seal({"schema": PROPOSAL, **body})


# The verdict on one option.


def _arm(report: Any, name: Any) -> Any:
    return next((a for a in report["arms"] if equal(own(a, "arm"), name)), None)


def _measured_in(report: Any, comparison: Any) -> bool:
    """A result may call itself measured only with the sealed report that holds this comparison between two measured arms."""
    if not comparison or not sealed(report) or report.get("schema") != "dsi.comparison-report/1" or not is_list(report.get("comparisons")) or not is_list(report.get("arms")):
        return False
    if not any(same(x, comparison) for x in report["comparisons"]):
        return False
    return all(get(_arm(report, own(comparison, k)), "evidence") == "measured" for k in ("arm", "baseline"))


def _stands_for(option: str, report: Any, comparison: Any) -> bool:
    return get(comparison, "arm") == option and get(_arm(report, option), "kind") == _ARM_KIND.get(option, "local-model")


def _losses(report: Json, option: str, runs: Any) -> tuple[int, Json] | None:
    """What the option lost against the control, counted from the two scored runs of the report. None when they do not belong to it."""
    mine, control = get(runs, "option"), get(runs, "control")
    for run, name in ((mine, option), (control, "control")):
        if not sealed(run) or run.get("arm") != name or run.get("status") != "completed" or get(_arm(report, name), "scored_digest") != run["digest"]:
            return None
    # A chosen part of the set could leave out exactly the cases that were lost.
    blockers = get(report, "qualification", "blockers")
    if not is_list(blockers) or "not_the_full_registered_set" in blockers or not set(GUARDED_KINDS) <= {r["kind"] for r in control["rows"]}:
        return None
    now = {r["task"]: r["outcome"] for r in mine["rows"]}
    lost = [r for r in control["rows"] if r["outcome"] == "pass" and now.get(r["task"]) != "pass"]
    return sum(bool(r["mandatory"]) for r in lost), {k: {"lost": sum(r["kind"] == k for r in lost)} for k in GUARDED_KINDS}


def _finite(value: Any) -> bool:
    return is_number(value) and math.isfinite(value)


def _usable_accuracy(comparison: Any) -> bool:
    accuracy, interval = get(comparison, "accuracy"), own(get(comparison, "accuracy"), "ci95")
    if get(comparison, "baseline") != "control" or not _finite(get(accuracy, "difference")) or not is_count(get(accuracy, "families")):
        return False
    return interval is None or (is_list(interval) and len(interval) == 2 and all(map(_finite, interval)) and interval[0] <= interval[1])


def _effect_verdict(accuracy: Json, min_effect: float) -> tuple[str, list[str]]:
    """`ineffective` also needs enough families: if none of n differ, a gain in up to wilson(0, n) of them is still possible."""
    interval, families = accuracy["ci95"], accuracy["families"]
    if interval is None:
        return "uncertain", ["too_few_families"]
    if interval[0] > 0 and accuracy["difference"] >= min_effect:
        return "effective", []
    if interval[1] >= min_effect:
        return "uncertain", ["effect_uncertain"]
    unseen = wilson(0, families)
    if unseen is not None and unseen[1] < min_effect:
        return "ineffective", ["effect_below_minimum"]
    return "uncertain", ["too_few_families"]


def _verdict(comparison: Any, mandatory_lost: Any, by_kind: Any, min_effect: float) -> tuple[str, list[str]]:
    if not _usable_accuracy(comparison):
        return "invalid", ["control_missing"]
    lost = {k: get(by_kind, k, "lost") for k in GUARDED_KINDS}
    if not is_count(mandatory_lost) or not all(map(is_count, lost.values())):
        return "invalid", ["regressions_not_checked"]
    reasons = []
    if mandatory_lost > 0:
        reasons.append("mandatory_case_lost")
    if lost["domain-calculation"] or lost["chain-reconstruction"]:
        reasons.append("numerical_regression")
    if lost["security"]:
        reasons.append("security_regression")
    return ("rejected", reasons) if reasons else _effect_verdict(comparison["accuracy"], min_effect)


def option_result(
    *, option: str, gap: Any, evidence: str, comparison: Any, min_effect: Any, by_kind: Any = None, mandatory_lost: Any = None, report: Any = None, runs: Any = None
) -> Json:
    """Verdict on one option from a paired comparison with the control (runner/report.py) and its losses per kind.

    A mandatory loss or a lost calculation rejects the option, whatever the average says. Missing or unusable
    measurements give `invalid`, which counts as not evaluated. A measured result needs the report and
    runs: {option, control}, the two scored runs. Its losses are counted from them: `by_kind` and `mandatory_lost` are
    for synthetic results only.
    """
    if not among(option, OPTIONS) or not among(evidence, ("measured", "synthetic")) or not _effect(min_effect):
        raise TypeError("option result")
    if evidence == "synthetic":
        verdict, reasons = _verdict(comparison, mandatory_lost, by_kind, min_effect)
    elif not _measured_in(report, comparison):
        verdict, reasons = "invalid", ["no_measured_report"]
    elif not _stands_for(option, report, comparison):
        verdict, reasons = "invalid", ["arm_is_not_this_option"]
    else:
        mandatory_counted, kinds_counted = _losses(report, option, runs) or (None, None)
        verdict, reasons = _verdict(comparison, mandatory_counted, kinds_counted, min_effect)
    return seal(
        {
            "schema": "dsi.option-result/1",
            "option": option,
            "gap": gap,
            "evidence": evidence,
            "verdict": verdict,
            "reasons": reasons,
            "difference": get(comparison, "accuracy", "difference"),
            "ci95": get(comparison, "accuracy", "ci95"),
            "min_effect": min_effect,
            "comparison_digest": digest(comparison) if comparison else None,
        }
    )


def choose(results: Sequence[Json]) -> Json:
    """The simplest effective option wins, even when a more complex one scores higher."""
    seen: dict[str, Json] = {}
    for r in results:
        if not sealed(r) or r["option"] in seen:
            raise TypeError("option results")
        seen[r["option"]] = r
    if len({digest([r["gap"], r["min_effect"]]) for r in results}) > 1:
        raise TypeError("option results for different questions")
    blank = {"verdict": "not_evaluated", "reasons": []}
    considered = [{"option": o, **{k: seen.get(o, blank)[k] for k in ("verdict", "reasons")}} for o in OPTIONS]
    first = next((i for i, c in enumerate(considered) if c["verdict"] == "effective"), None)
    undecided = [c["option"] for c in considered[:first] if c["verdict"] in ("not_evaluated", "invalid", "uncertain")]
    winner = None
    if first is None:
        reason = "no_effective_option"
    elif undecided:
        reason = f"simpler_option_open:{undecided[0]}"
    else:
        winner, reason = considered[first]["option"], "simplest_effective_option"
    return seal({"schema": "dsi.learning-choice/1", "winner": winner, "reason": reason, "synthetic": any(r["evidence"] != "measured" for r in results), "considered": considered})


def review(proposal: Any, *, results: Mapping[str, Any] | None = None, records: Any = None, now: Any = None) -> Json:
    """The reviewed outcome of a proposal. `training_authorized` is always false."""
    try:
        problems = proposal_problems(proposal, results=results, records=records, now=now)
    except Exception:  # malformed input is a refusal, not a crash
        problems = ["proposal_malformed"]
    if utc_ms(now) is None:
        problems.append("time_invalid")
    return seal(
        {
            "schema": "dsi.learning-review/1",
            "proposal_digest": get(proposal, "digest"),
            "option": get(proposal, "option"),
            "status": "blocked" if problems else "ready_for_owner_review",
            "problems": problems,
            "owner_decisions_required": list(OWNER_DECISIONS),
            "training_authorized": False,
            "reviewed_at": now,
        }
    )
