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
from ..protocol.values import get
from .config import config_problems

Json = dict[str, Any]
_VERDICT = {"effective": "go", "ineffective": "stop", "rejected": "stop"}
NEEDS_A_PERSON = ("budget_not_approved", "experiment_not_authorized")


def measurement(result: Json, *, control: str, corpus: str, measured_at: str, valid_until: str) -> Json:
    """An option result with what it is about: the unchanged control, the corpus and the dates."""
    start, end = utc_ms(measured_at), utc_ms(valid_until)
    if not sealed(result) or not is_digest(control) or not is_digest(corpus) or start is None or end is None or end <= start:
        raise TypeError("measurement")
    return seal({"schema": "dsi.adaptation-measurement/1", "result": result, "control": control, "corpus": corpus, "measured_at": measured_at, "valid_until": valid_until})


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
    if get(proposal, "option") != option:
        return ["no_proposal_for_this_option", *NEEDS_A_PERSON]
    checked = review(proposal, results={m["result"]["digest"]: m["result"] for m in simpler}, records=given.get("records"), now=now)
    found = [*checked["problems"], *config_problems(config)]
    if get(config, "proposal") != proposal["digest"]:
        found.append("config_for_other_proposal")
    if get(config, "data", "records_digest") != get(proposal, "rights_trace", "records_digest"):
        found.append("config_for_other_data")
    if get(config, "data", "sealed", "digest") != get(proposal, "split", "fresh_digest"):
        found.append("config_for_other_sealed_set")
    problem = reviewer_problem(given.get("reviewer"), about=proposal["digest"], authors=[proposal["author"]], identity_of=given.get("identity_of"))
    return [*found, *([problem] if problem else [])]


def decide(measurements: Sequence[Json], *, control: str, corpus: str, now: str, weights: Mapping[str, Any] | None = None) -> Json:
    """`weights` may hold proposal, config, records, reviewer and identity_of for one option that changes weights.

    That option has no result yet, because an experiment needs a permission that this function cannot give. Its row is
    `go` only when every simpler option was measured and failed and the proposal is complete.
    """
    at = utc_ms(now)
    if at is None or not is_digest(control) or not is_digest(corpus) or not all(map(sealed, measurements)):
        raise TypeError("decide")
    by = {m["result"]["option"]: m for m in measurements}
    choice = choose([m["result"] for m in measurements])
    stale = {o: _measurement_problems(m, control, corpus, at) for o, m in by.items()}
    rows, open_before = list[Json](), list[str]()
    for option in OPTIONS:
        row: Json = {"option": option, "changes_weights": option in WEIGHT_CHANGING, "verdict": "defer", "reasons": ["not_evaluated"]}
        if option in WEIGHT_CHANGING:
            problems = _weight_problems(option, weights or {}, [m for o, m in by.items() if OPTIONS.index(o) < OPTIONS.index(option)], now)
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
    return seal(
        {
            "schema": "dsi.adaptation-decision/1",
            "decided_at": now,
            "control": control,
            "corpus": corpus,
            "measurements": [m["digest"] for m in measurements],
            "rows": rows,
            "next": chosen,
            "needs_a_person": list(NEEDS_A_PERSON) if chosen in WEIGHT_CHANGING else ["choice_of_configuration"] if chosen else [],
            "training_authorized": False,
            "input_digest": digest([control, corpus, now, [m["digest"] for m in measurements]]),
        }
    )
