"""The report and its comparison. Both depend only on the summaries and on the time that the caller gives."""

from __future__ import annotations

from typing import Any

from ..core.canonical import digest
from ..core.errors import fail
from ..core.kit import is_digest
from ..core.times import utc_ms
from ..model_registry.qualification import expected_capabilities, superseded
from .corpus import rights_identity, source_evidence
from .gates import (
    BLOCKED,
    PASS,
    admission_gate,
    corpus_gate,
    evaluation_gate,
    evaluation_state,
    files_gate,
    model_gate,
    overall,
    review_gate,
    runs_gate,
    trial_state,
)
from .inputs import Json, Summaries

SCHEMA, COMPARISON = "dsi.readiness-report.v1", "dsi.readiness-comparison.v1"
_DAY = 86_400_000
NOTES = (
    "Only live sources establish current registry and corpus state. It ran no model and grants no authority.",
    "Recorded trial and evaluation observations still need independent verification.",
    "A reason names the first thing that is missing. More can be missing behind it.",
    "null means unknown. An unknown number is never zero.",
)


def _days(then: str | None, now: int) -> int | None:
    at = utc_ms(then) if then else None
    return None if at is None or at > now else (now - at) // _DAY


def _trial_numbers(r: Json, now: int) -> Json:
    arm = r["arms"]["candidate"]
    loads = [] if arm is None else [
        {
            "at_once": x["at_once"], "requests": x["requests"], "answered": x["total_ms"]["n"], "p50_ms": x["total_ms"]["p50"], "p95_ms": x["total_ms"]["p95"],
            "requests_per_second": x["requests_per_second"], "structured_right": x["structured"]["right"], "structured_asked": x["structured"]["asked"],
        } for x in arm["loads"]
    ]
    same = {
        "profile": r["profile"], "build": r["runtime"], "prompts": r["prompts_digest"], "budget": r["plan"],
        "machine": {k: r["machine"][k] for k in ("os", "arch", "cpus", "memory_bytes")},
    }
    return {
        "group": {k: digest(v) for k, v in same.items()}, "result": r["result"], "synthetic": r["synthetic"], "age_days": _days(r["finished_at"], now),
        "evidence": "synthetic" if r["synthetic"] else "reported",
        "cold_load_ms": r["cold_load_ms"], "peak_bytes": r["memory"] and r["memory"]["peak_bytes"], "loads": loads,
        "cancelled_after_ms": arm and arm["cancellation"]["answered_ms"],
    }


def _rate(r: Json, metric: str) -> Json | None:
    """Families that passed, of all families. Without families nobody knows a rate."""
    g = next((g for g in r["gates"] if g["metric"] == metric), None)
    m = g["measured"] if g else {}
    of, right = m.get("families"), m.get("families_passed")
    return {"passed": right, "of": of} if of and right is not None and not m.get("unobserved") else None


def _evaluation_numbers(r: Json, now: int, corpus: Json | None) -> Json:
    use = r["use"] or dict.fromkeys(("accepted_cases", "cost_usd_per_accepted_case", "attempts", "wall_ms_p50", "wall_ms_p95"))
    accepted = use["accepted_cases"]
    cost = use["cost_usd_per_accepted_case"] if accepted and not r["synthetic"] else None
    same = {"profile": r["profile"], "build": r["parts"].get("runtime"), "corpus": r["parts"].get("corpus"), "cohort": r["cohort"],
            "budget": r["budget"], "capability": r["capability"], "candidate": r["candidate"], "parts": r["parts"],
            "corpus_rights": rights_identity(corpus) if corpus and corpus["digest"] == r["parts"].get("corpus") else None}
    return {
        "group": {k: digest(v) for k, v in same.items()}, "capability": r["capability"], "result": r["result"], "synthetic": r["synthetic"],
        "evidence": "synthetic" if r["synthetic"] else "reported",
        "age_days": _days(r["measured_at"], now), "expires_at": r["expires_at"], "verdict": r["verdict"], "contamination": r["contamination"],
        # Only the first word: what follows can name an arm of the evaluator.
        "open": sorted({x.partition(":")[0] for x in r["open"]}), "against": sorted({x.partition(":")[0] for x in r["against"]}),
        "cases": r["cohort"]["cases"], "families": r["cohort"]["families"],
        "accepted_answers": _rate(r, "accepted_task"), "refused_when_it_should": _rate(r, "abstention_recall"),
        "answered_when_it_could": _rate(r, "needless_refusal"), "p50_ms": use["wall_ms_p50"], "p95_ms": use["wall_ms_p95"],
        "cost": {"usd_per_accepted_case": cost, "accepted_cases": accepted, "attempts": use["attempts"], "status": "unknown" if cost is None else "known"},
    }


def _newest(found: dict[str, Json], states: dict[str, tuple[str, str]], when: str) -> Json | None:
    """The run to show: one that passed if there is any, and the newest of those. A stand-in never hides a real run."""
    if not found:
        return None
    key = max(found, key=lambda k: (states[k][0] == PASS, not found[k]["synthetic"], utc_ms(found[k][when] or "") or 0, k))
    return found[key]


def _row(want: Json, s: Summaries, now: int, days: int) -> Json:
    models = s.status["models"] if s.status else []
    m = next((x for x in models if x["id"] == want["model"]), None)
    specialist = want["id"] if s.scope is not None else None
    corpus = s.corpora.get(want["corpus"]) if want["corpus"] else None
    corpus_current = want["corpus"] in s.current_corpora
    registry_digest = s.status["registry_digest"] if s.registry_verified and s.status else None
    verified = s.historical or s.registry_verified
    trials = {k: r for k, r in s.trials.items() if m and r["profile"] == m["profile"]}
    evaluations = {k: r for k, r in s.evaluations.items() if m and r["profile"] == m["profile"]}
    t = {k: trial_state(r, m, now, days, historical=s.historical, registry_digest=registry_digest) for k, r in trials.items() if m}
    e = {k: evaluation_state(r, m, corpus, now, historical=s.historical, current=corpus_current) for k, r in evaluations.items() if m}
    candidates = list(evaluations.values())
    for k, (state, _) in e.items():
        if state == PASS and superseded(evaluations[k], candidates, now):
            e[k] = (BLOCKED, "evaluation_superseded")
    passed = {k: evaluations[k] for k, v in e.items() if v[0] == PASS}
    gates = [
        model_gate(m, s, want["model"]), files_gate(m, verified=verified), admission_gate(m, now, verified=verified),
        corpus_gate(want["corpus"], s, now), runs_gate("trial", m, t),
        evaluation_gate(m, want["tasks"], evaluations, e, specialist=specialist), review_gate(m, want["tasks"], passed, now, specialist=specialist),
    ]
    first = next((g for g in gates if g["state"] != PASS), None)
    shown_trial = _newest(trials, t, "finished_at")
    required = {task: list(expected_capabilities(task, m["kind"], m["specialist"])) for task in want["tasks"]} if m else {}
    wanted = {c for capabilities in required.values() for c in capabilities}
    relevant = [r for r in candidates if r["capability"] in wanted and r.get("task_kind") in want["tasks"]]
    history = [r for r in candidates if r.get("task_kind") is None]
    shown = max(
        relevant or history, key=lambda r: (not r["synthetic"], utc_ms(r["measured_at"] or "") or 0, r["verdict"] != "go", r["digest"]), default=None,
    )
    return {
        "specialist": want["id"], "model": want["model"], "state": overall(gates), "next": first, "gates": gates, "tasks": want["tasks"],
        "required_capabilities": required,
        "synthetic_model": m and m["synthetic"], "identity": m and {k: m[k] for k in ("profile", "weights", "adapter", "runtime", "prompt", "specialist")},
        "admitted_until": m and m["admitted_until"],
        "approved": m and {k: {"scope": q["scope"], "until": q["expires_at"]} for k, q in m["qualifications"].items()
                           if (s.historical or first is None) and k in want["tasks"]
                           and review_gate(m, [k], passed, now, specialist=specialist)["state"] == PASS},
        "corpus": corpus and {**{k: corpus[k] for k in ("id", "digest", "synthetic", "items", "purpose", "rights_expire_at", "withdrawn")},
                              "rights_checked_days_ago": _days(corpus["rights_checked_at"], now),
                              "evidence": source_evidence(corpus, current=corpus_current)},
        "runs": {"trials": len(trials), "real_trials": sum(not r["synthetic"] for r in trials.values()),
                 "evaluations": len(evaluations), "real_evaluations": sum(not r["synthetic"] for r in evaluations.values())},
        "trial": shown_trial and _trial_numbers(shown_trial, now), "evaluation": shown and _evaluation_numbers(shown, now, corpus),
    }


def report(s: Summaries, *, at: str, max_age_days: int = 90) -> Json:
    """Every specialist of the scope, or every registered model when no scope is given."""
    now = utc_ms(at)
    if now is None:
        fail("usage", "bad_time")
    status = s.status
    if status and (utc_ms(status["at"]) or 0) > now:
        fail("usage", "status_in_the_future")
    models = status["models"] if status else []
    wanted = s.scope["specialists"] if s.scope else [{"id": m["id"], "model": m["id"], "tasks": sorted(m["qualified"]), "corpus": None} for m in models]
    rows = [_row(w, s, now, max_age_days) for w in sorted(wanted, key=lambda w: w["id"])]
    known = {m["profile"] for m in models}
    runs = [*s.trials.values(), *s.evaluations.values()]
    body = {
        "schema": SCHEMA, "at": at, "max_age_days": max_age_days, "scope_given": s.scope is not None, "historical": s.historical,
        "registry": status and {"digest": status["registry_digest"], "version": status["version"], "age_days": _days(status["at"], now)},
        "specialists": rows, "states": {k: sum(r["state"] == k for r in rows) for k in sorted({r["state"] for r in rows})},
        "inputs": {
            "refused": dict(sorted(s.refused.items())), "repeated": s.repeated, "runs_without_a_model": sum(r["profile"] is None for r in runs),
            "runs_of_other_models": sum(r["profile"] is not None and r["profile"] not in known for r in runs),
        },
        "notes": list(NOTES),
    }
    return {**body, "digest": digest(body)}


def _checked(r: Any) -> Json:
    ok = isinstance(r, dict) and r.get("schema") == SCHEMA and is_digest(r.get("digest"))
    if not ok or digest({k: v for k, v in r.items() if k != "digest"}) != r["digest"]:
        fail("usage", "not_a_readiness_report")
    return r


#: Numbers that may be compared, by the part that they come from.
_NUMBERS = {
    "trial": lambda x: {"cold_load_ms": x["cold_load_ms"], "peak_bytes": x["peak_bytes"],
                        **{f"p95_ms_at_{y['at_once']}": y["p95_ms"] for y in x["loads"]}},
    "evaluation": lambda x: {"p50_ms": x["p50_ms"], "p95_ms": x["p95_ms"], "usd_per_accepted_case": x["cost"]["usd_per_accepted_case"]},
}


def _numbers(name: str, a: Json | None, b: Json | None) -> Json:
    if a is None or b is None:
        return {"comparable": False, "differs": ["not_measured_twice"], "numbers": {}}
    differs = [k for k in dict.fromkeys((*a["group"], *b["group"])) if a["group"].get(k) != b["group"].get(k)]
    differs += [k for k in ("result", "synthetic") if a[k] != b[k]]
    if differs:
        return {"comparable": False, "differs": differs, "numbers": {}}
    old, new = _NUMBERS[name](a), _NUMBERS[name](b)
    return {"comparable": True, "differs": [], "numbers": {
        k: {"old": old[k], "new": new[k], "change": None if None in (old[k], new[k]) else new[k] - old[k]} for k in old if k in new
    }}


def compare(old: Any, new: Any) -> Json:
    """What changed between two reports. Numbers are compared only for one profile, build, cohort and budget."""
    a, b = _checked(old), _checked(new)
    if (utc_ms(a["at"]) or 0) > (utc_ms(b["at"]) or 0):
        fail("usage", "reports_in_wrong_order")
    before, after = ({r["specialist"]: r for r in x["specialists"]} for x in (a, b))
    rows = []
    for id in sorted(before.keys() & after.keys()):
        x, y = before[id], after[id]
        gates = [
            {"gate": p["gate"], "old": p["state"], "new": q["state"], "reason": q["reason"]}
            for p, q in zip(x["gates"], y["gates"], strict=True) if (p["state"], p["reason"]) != (q["state"], q["reason"])
        ]
        rows.append({"specialist": id, "old": x["state"], "new": y["state"], "gates": gates, **{k: _numbers(k, x[k], y[k]) for k in _NUMBERS}})
    return {
        "schema": COMPARISON, "old": {"at": a["at"], "digest": a["digest"]}, "new": {"at": b["at"], "digest": b["digest"]}, "specialists": rows,
        "added": sorted(after.keys() - before.keys()), "removed": sorted(before.keys() - after.keys()),
    }
