"""One table for all options against one fixed control: prompt, tool, retrieval, context, routing, and changed weights.

`stop`   measured, and no useful gain or something guarded was lost.
`defer`  something is missing or out of date. An invented result can only defer.
`go`     for an option that keeps the weights: the simplest one that works. For changed weights: a person may be asked to
         approve one experiment. It is not that approval.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import digest, is_digest, seal, sealed
from ..core.times import utc_ms
from ..learning.experiment import choose, review
from ..learning.options import OPTIONS, WEIGHT_CHANGING
from ..protocol.holdout import is_identity
from ..protocol.record import IdentityOf, decider_problem
from ..protocol.values import exactly, get, is_list
from .config import config_problems
from .lineage import COMPARISON, comparison_problems

Json = dict[str, Any]
_VERDICT = {"effective": "go", "ineffective": "stop", "rejected": "stop"}
NEEDS_A_PERSON = ("budget_not_approved", "experiment_not_authorized")
MEASUREMENT, BOUND_MEASUREMENT = "dsi.adaptation-measurement/1", "dsi.adaptation-measurement/2"
DECISION, BOUND_DECISION = "dsi.adaptation-decision/1", "dsi.adaptation-decision/2"
_MEASUREMENT = ("schema", "result", "control", "corpus", "measured_at", "valid_until", "digest")
_CONTEXT = ("task_kind", "scope", "context_tokens", "rollback_profile")


def freeze_comparison(body: Mapping[str, Any]) -> Json:
    """Freeze the proposed option and exact identities before the first measurement."""
    comparison = seal({**body, "schema": COMPARISON})
    if problems := comparison_problems(comparison):
        raise TypeError(problems[0])
    return comparison


def measurement(
    result: Json,
    *,
    control: str,
    corpus: str,
    measured_at: str,
    valid_until: str,
    comparison: Json | None = None,
    evidence: str | None = None,
) -> Json:
    """An option result with what it is about: the unchanged control, the corpus and the dates."""
    start, end = utc_ms(measured_at), utc_ms(valid_until)
    if not sealed(result) or not is_digest(control) or not is_digest(corpus) or start is None or end is None or end <= start:
        raise TypeError("measurement")
    body: Json = {"schema": MEASUREMENT, "result": result, "control": control, "corpus": corpus, "measured_at": measured_at, "valid_until": valid_until}
    if comparison is not None or evidence is not None:
        body.update(schema=BOUND_MEASUREMENT, comparison=comparison, evidence=evidence)
    made = seal(body)
    if not _valid_measurement(made):
        raise TypeError("measurement")
    return made


def _valid_measurement(m: Any) -> bool:
    if not sealed(m) or not sealed(m.get("result")):
        return False
    result = m["result"]
    if (
        result.get("schema") != "dsi.option-result/1"
        or result.get("option") not in OPTIONS
        or result.get("evidence") not in ("measured", "synthetic")
        or not is_list(result.get("reasons"))
        or any(k not in result for k in ("gap", "min_effect", "verdict"))
    ):
        return False
    if m.get("schema") == MEASUREMENT:
        return exactly(m, _MEASUREMENT)
    if m.get("schema") != BOUND_MEASUREMENT or not exactly(m, (*_MEASUREMENT, "comparison", "evidence")) or not is_digest(m["evidence"]):
        return False
    c = m["comparison"]
    if comparison_problems(c):
        return False
    start, measured, end, valid = [utc_ms(value) for value in (c["window"]["from"], m["measured_at"], c["window"]["through"], m["valid_until"])]
    return (
        (c["option"], c["control"], c["corpus"]) == (m["result"]["option"], m["control"], m["corpus"])
        and start is not None
        and measured is not None
        and end is not None
        and valid is not None
        and start <= measured <= end
        and measured < valid
    )


def _measurement_problems(m: Json, control: str, corpus: str, now: int) -> list[str]:
    found = [] if m["result"]["evidence"] == "measured" else ["not_a_measurement"]
    if m["control"] != control:
        found.append("other_control")
    if m["corpus"] != corpus:
        found.append("corpus_changed")
    start, end = utc_ms(m["measured_at"]), utc_ms(m["valid_until"])
    if start is None or end is None or not start <= now < end:
        found.append("measurement_expired")
    return found


def reviewer_problem(second: Any, *, about: str, authors: Sequence[str], identity_of: IdentityOf | None) -> str | None:
    """A person who is none of the authors has reviewed exactly this proposal. A model that agrees is no reviewer."""
    if not isinstance(second, Mapping) or second.get("kind") != "human" or not is_identity(second.get("id")):
        return "independent_reviewer_missing"
    if second.get("reviewed") != about:
        return "review_of_other_proposal"
    return decider_problem(identity_of, second["id"], authors)


def _weight_problems(option: str, given: Mapping[str, Any], simpler: Sequence[Json], now: str) -> list[str]:
    """What changed weights need on top of a result: rights, a fresh split, a size, a second person."""
    config: Any = given.get("config")
    proposal: Any = given.get("proposal")
    if not sealed(proposal) or get(proposal, "option") != option:
        return ["no_proposal_for_this_option", *NEEDS_A_PERSON]
    checked = review(proposal, results={m["result"]["digest"]: m["result"] for m in simpler}, records=given.get("records"), now=now)
    found = [*checked["problems"], *config_problems(config)]
    if get(config, "proposal") != proposal["digest"]:
        found.append("config_for_other_proposal")
    if get(config, "data", "records_digest") != get(proposal, "rights_trace", "records_digest"):
        found.append("config_for_other_data")
    if get(config, "data", "sealed", "digest") != get(proposal, "split", "fresh_digest"):
        found.append("config_for_other_sealed_set")
    author = proposal.get("author")
    problem = reviewer_problem(given.get("reviewer"), about=proposal["digest"], authors=[author], identity_of=given.get("identity_of")) if is_identity(author) else "author_unknown"
    return [*found, *([problem] if problem else [])]


def _experiment_problems(option: str, given: Mapping[str, Any], control: str, corpus: str, context: Json, at: int) -> list[str]:
    comparison = given.get("comparison")
    if not isinstance(comparison, Mapping) or comparison_problems(comparison):
        return ["experiment_comparison_unresolved"]
    found = []
    if (comparison["option"], comparison["control"], comparison["corpus"]) != (option, control, corpus) or any(comparison[k] != context[k] for k in _CONTEXT):
        found.append("experiment_for_other_comparison")
    frozen, closes = utc_ms(comparison["frozen_at"]), utc_ms(comparison["window"]["through"])
    if frozen is None or closes is None or not frozen <= at <= closes:
        found.append("experiment_window_invalid")
    config = given.get("config")
    if get(config, "method") == "classifier":
        features = given.get("feature_configuration")
        if not is_digest(features):
            return [*found, "classifier_features_not_frozen"]
        config = {"config": config, "features": features}
    if comparison["configuration"] != digest(config):
        found.append("experiment_configuration_changed")
    return found


def decide(measurements: Sequence[Json], *, control: str, corpus: str, now: str, weights: Mapping[str, Any] | None = None) -> Json:
    """`weights` may hold proposal, config, records, reviewer and identity_of for one option that changes weights.

    That option has no result yet, because an experiment needs a permission that this function cannot give. Its row is
    `go` only when every simpler option was measured and failed and the proposal is complete.
    """
    at = utc_ms(now)
    if at is None or not is_digest(control) or not is_digest(corpus) or not all(map(_valid_measurement, measurements)):
        raise TypeError("decide")
    by = {m["result"]["option"]: m for m in measurements}
    if len(by) != len(measurements):
        raise TypeError("duplicate_option")
    bound = any(m["schema"] == BOUND_MEASUREMENT for m in measurements)
    if bound and any(m["schema"] != BOUND_MEASUREMENT for m in measurements):
        raise TypeError("mixed_measurements")
    if bound and len({digest([m["comparison"][k] for k in (*_CONTEXT, "window")]) for m in measurements}) != 1:
        raise TypeError("different_comparison_context")
    choice = choose([m["result"] for m in measurements])
    stale = {o: _measurement_problems(m, control, corpus, at) for o, m in by.items()}
    rows, open_before = list[Json](), list[str]()
    for option in OPTIONS:
        row: Json = {"option": option, "changes_weights": option in WEIGHT_CHANGING, "verdict": "defer", "reasons": ["not_evaluated"]}
        if option in WEIGHT_CHANGING:
            problems = _weight_problems(option, weights or {}, [m for o, m in by.items() if OPTIONS.index(o) < OPTIONS.index(option)], now)
            if bound and not problems:
                problems += _experiment_problems(option, weights or {}, control, corpus, measurements[0]["comparison"], at)
            winner = next((r["option"] for r in rows if r["verdict"] == "go"), None)
            if winner:
                row |= {"verdict": "stop", "reasons": [f"simpler_option_is_enough:{winner}"]}
            else:
                problems += [f"simpler_option_open:{o}" for o in open_before]
                row |= {"verdict": "defer" if problems else "go", "reasons": list(dict.fromkeys(problems)) or ["person_may_be_asked_for_one_experiment"]}
        elif option in by:
            result = by[option]["result"]
            verdict = _VERDICT.get(result["verdict"], "defer")
            row |= {"verdict": "defer" if stale[option] else verdict, "reasons": [*stale[option], *result["reasons"]] or ["gain_shown"], "measured": verdict}
            if row["verdict"] == "go" and choice["winner"] != option:  # a simpler one already works, or is not decided
                row |= {"verdict": "defer", "reasons": [choice["reason"]]}
        if row["verdict"] == "defer" and not row["changes_weights"]:
            open_before.append(option)
        rows.append(row)
    chosen = next((r["option"] for r in rows if r["verdict"] == "go"), None)
    selected = None
    if bound and chosen is not None and chosen in by:
        selected = by[chosen]["comparison"]
    elif bound and chosen in WEIGHT_CHANGING:
        selected = (weights or {}).get("comparison")
    return seal(
        {
            "schema": BOUND_DECISION if bound else DECISION,
            "decided_at": now,
            "control": control,
            "corpus": corpus,
            "measurements": [m["digest"] for m in measurements],
            "rows": rows,
            "next": chosen,
            **({"selected": get(selected, "digest")} if bound else {}),
            "needs_a_person": list(NEEDS_A_PERSON) if chosen in WEIGHT_CHANGING else ["choice_of_configuration"] if chosen else [],
            "training_authorized": False,
            "input_digest": digest([control, corpus, now, [m["digest"] for m in measurements]]),
        }
    )
