"""The gates between an idea and a specialist that a person has reviewed. Each gate gives one state, one reason and one next step.

A gate passes only on evidence about exactly the same profile. A run with invented data passes no gate, and a trial never
counts as a review.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from ..core.times import utc_ms
from ..model_registry.qualification import evaluation_problem, expected_capabilities, mapped
from .inputs import Json, Summaries

PASS, UNAVAILABLE, BLOCKED, SYNTHETIC, EXPIRED, REVOKED = "pass", "unavailable", "blocked", "synthetic_only", "expired", "revoked"
#: Gate -> (issue, what to do next).
GATES: dict[str, tuple[int, str]] = {
    "model": (210, "Register a model that is already installed, and name it for this specialist."),
    "files": (210, "Compare the installed files with the manifest: models status --verify."),
    "admission": (210, "A person has to complete the manifest and sign an admission."),
    "corpus": (212, "Supply an approved corpus with valid rights, and its summary."),
    "trial": (211, "Run the admitted model: trial run."),
    "evaluation": (220, "The evaluator has to run fresh cases with this profile, and release an aggregate receipt."),
    "review": (28, "A person who built none of it has to sign a qualification that names the evaluation receipt."),
}
_REVOKED, _FILES = ("withdrawn", "revoked"), ("weights:", "adapter:", "runtime:")
_DAY = 86_400_000


def _gate(name: str, state: str, reason: str | None = None) -> Json:
    issue, step = GATES[name]
    return {"gate": name, "state": state, "reason": reason, **({"issue": issue, "next": step} if state != PASS else {"issue": None, "next": None})}


def _ended(end: str | None, now: int) -> bool:
    return end is None or (utc_ms(end) or 0) <= now


def _about(reasons: Iterable[str]) -> tuple[str, str] | None:
    """(state, reason) of the worst refusal of the registry. A withdrawal counts more than an end, and an end more than a gap."""
    found = list(reasons)
    for state, fits in (
        (REVOKED, lambda r: any(w in r for w in _REVOKED)), (EXPIRED, lambda r: r.endswith("_expired")), (BLOCKED, lambda r: True),
    ):
        for r in found:
            if fits(r):
                return state, r
    return None


def model_gate(m: Json | None, s: Summaries, wanted: str | None) -> Json:
    if s.status is None:
        return _gate("model", UNAVAILABLE, "no_model_status")
    if wanted is None:
        return _gate("model", UNAVAILABLE, "no_model_named")
    return _gate("model", PASS) if m is not None else _gate("model", UNAVAILABLE, "model_not_registered")


def files_gate(m: Json | None, *, verified: bool) -> Json:
    if m is None:
        return _gate("files", UNAVAILABLE, "no_model")
    if not verified:
        return _gate("files", UNAVAILABLE, "registry_source_unverified")
    bad = [r for r in m["run_refusals"] if r.startswith(_FILES)]
    if any(r.endswith(":not_verified") for r in bad):
        return _gate("files", UNAVAILABLE, "files_not_verified")
    return _gate("files", BLOCKED, bad[0]) if bad else _gate("files", PASS)


def admission_gate(m: Json | None, now: int, *, verified: bool) -> Json:
    if m is None:
        return _gate("admission", UNAVAILABLE, "no_model")
    if (why := _about(r for r in m["run_refusals"] if not r.startswith(_FILES))) is not None:
        return _gate("admission", *why)
    # The status can be older than this report.
    if _ended(m["admitted_until"], now):
        return _gate("admission", EXPIRED, "admission_expired")
    return _gate("admission", PASS) if verified else _gate("admission", UNAVAILABLE, "admission_source_unverified")


def corpus_gate(wanted: str | None, s: Summaries, now: int) -> Json:
    if wanted is None:
        return _gate("corpus", UNAVAILABLE, "no_corpus_named")
    if wanted in s.corpus_refusals:
        return _gate("corpus", *s.corpus_refusals[wanted])
    c = s.corpora.get(wanted)
    if c is None:
        return _gate("corpus", UNAVAILABLE, "no_corpus_summary")
    state, reason = corpus_state(c, now, historical=s.historical, current=wanted in s.current_corpora)
    return _gate("corpus", state, reason)


def corpus_state(c: Json, now: int, *, historical: bool = False, current: bool = False) -> tuple[str, str | None]:
    if c["withdrawn"]:
        return REVOKED, "corpus_withdrawn"
    if c["purpose"] != "evaluation" or (_checked := utc_ms(c["rights_checked_at"] or "")) is None or _checked > now:
        return BLOCKED, "evaluation_rights_unverified"
    if _ended(c["rights_expire_at"], now):
        return EXPIRED, "rights_expired" if c["rights_expire_at"] else "rights_end_unknown"
    if not c["items"]:
        return BLOCKED, "corpus_empty"
    if c["synthetic"]:
        return SYNTHETIC, "corpus_is_synthetic"
    if c["schema"] == "dsi.corpus-summary.v1" and historical:
        return PASS, None
    if current and c.get("authority") == "authenticated":
        return PASS, None
    return BLOCKED, "corpus_source_state_unverified" if "evidence_digest" in c else "corpus_summary_historical"


def _best(name: str, found: list[tuple[str, str]]) -> Json:
    """The best state that any of the receipts reaches. `found` is not empty."""
    order = (PASS, EXPIRED, BLOCKED, SYNTHETIC)
    state, why = min(found, key=lambda f: (order.index(f[0]), f[1]))
    return _gate(name, state, why or None)


def trial_state(r: Json, m: Json, now: int, days: int, *, historical: bool, registry_digest: str | None) -> tuple[str, str]:
    if r["synthetic"] or m["synthetic"]:
        return SYNTHETIC, "trial_with_a_stand_in"
    if r["result"] != "completed":
        return BLOCKED, f"trial_{r['result']}"
    if r["identity"] != "verified":
        return BLOCKED, "trial_without_identity"
    if r["parts"] != {k: m[k] for k in ("weights", "runtime", "adapter", "prompt", "specialist")}:
        return BLOCKED, "trial_of_other_parts"
    age = now - (utc_ms(r["finished_at"]) or 0)
    if age < 0:
        return BLOCKED, "trial_in_the_future"
    if age > days * _DAY:
        return EXPIRED, "trial_too_old"
    if historical:
        return PASS, ""
    if registry_digest is not None and (
        r["registry_digest"] != registry_digest or any(r["parts"].get(k) != m[k] for k in ("weights", "adapter", "runtime", "prompt", "specialist"))
    ):
        return BLOCKED, "trial_of_other_installation"
    if r["cold_load_ms"] is None or r["memory"] is None or r["memory"]["peak_bytes"] is None:
        return BLOCKED, "trial_resources_unmeasured"
    return BLOCKED, "trial_resource_evidence_unverified"


def evaluation_state(r: Json, m: Json, corpus: Json | None, now: int, *, historical: bool = False, current: bool = False) -> tuple[str, str]:
    if r["result"] != "completed":  # An arm that never ran is marked synthetic too.
        return BLOCKED, "evaluation_not_completed"
    if r["synthetic"] or m["synthetic"]:
        return SYNTHETIC, "evaluation_with_a_stand_in"
    if r["identity"] != "verified":
        return BLOCKED, "evaluation_without_identity"
    if corpus is None or r["parts"].get("corpus") != corpus["digest"]:
        return BLOCKED, "corpus_changed"
    if corpus_state(corpus, now, historical=historical, current=current)[0] != PASS:
        return BLOCKED, "corpus_without_current_rights"
    expected = m.get("artifact_parts")
    if expected is None or any(k not in r["parts"] or r["parts"][k] != v for k, v in expected.items()):
        return BLOCKED, "evaluation_of_other_parts"
    if why := evaluation_problem(r, now):
        return (EXPIRED if why == "evaluation_expired" else BLOCKED), why
    return PASS, ""


def runs_gate(name: str, m: Json | None, states: Mapping[str, tuple[str, str]]) -> Json:
    if m is None:
        return _gate(name, UNAVAILABLE, "no_model")
    return _best(name, list(states.values())) if states else _gate(name, UNAVAILABLE, f"no_{name}_receipt")


def evaluation_gate(
    m: Json | None, tasks: list[str], receipts: Mapping[str, Json], states: Mapping[str, tuple[str, str]], *, specialist: str | None,
) -> Json:
    if m is None:
        return _gate("evaluation", UNAVAILABLE, "no_model")
    if specialist is not None and m["specialist"] is not None and specialist != m["specialist"]["id"]:
        return _gate("evaluation", BLOCKED, "specialist_profile_mismatch")
    if not tasks:
        return _gate("evaluation", BLOCKED, "unsupported_task_mapping")
    for task in tasks:
        required = expected_capabilities(task, m["kind"], m["specialist"])
        if not required:
            return _gate("evaluation", BLOCKED, "unsupported_task_mapping")
        for capability in required:
            matching = {
                k: (BLOCKED, "evaluation_of_other_task") if states[k][0] == PASS and r.get("task_kind") != task else states[k]
                for k, r in receipts.items() if r["capability"] == capability
            }
            gate = runs_gate("evaluation", m, matching)
            if gate["state"] != PASS:
                return gate
    return _gate("evaluation", PASS)


def review_gate(m: Json | None, tasks: list[str], passed: Mapping[str, Json], now: int, *, specialist: str | None) -> Json:
    """Every task needs a signature that names an evaluation receipt of this report. A trial receipt alone is no ground for one."""
    if m is None:
        return _gate("review", UNAVAILABLE, "no_model")
    if specialist is not None and m["specialist"] is not None and specialist != m["specialist"]["id"]:
        return _gate("review", BLOCKED, "specialist_profile_mismatch")
    if not tasks:
        return _gate("review", BLOCKED, "unsupported_task_mapping")
    for t in tasks:
        q = m["qualifications"].get(t)
        if q is None or m["qualified"].get(t) is not True:
            state, why = _about(r for r in m["qualification_refusals"].get(t, ()) if not r.startswith(_FILES)) or (BLOCKED, "not_qualified_for_task")
            return _gate("review", SYNTHETIC if why == "synthetic" else state, why)
        if _ended(q["expires_at"], now):
            return _gate("review", EXPIRED, "qualification_expired")
        candidate, parts = q.get("candidate"), q.get("parts")
        binding = {"candidate": candidate, "parts": parts, "specialist": m["specialist"], "model_kind": m["kind"], "mapping": q.get("mapping")}
        required = mapped(binding, t, q["scope"])
        if not required:
            return _gate("review", BLOCKED, "unsupported_qualification_scope")
        named = [passed.get(k) for k in q["evidence"]]
        if any(r is None or r.get("task_kind") != t or r["candidate"] != candidate or r["parts"] != parts for r in named):
            return _gate("review", BLOCKED, "review_without_evaluation")
        if {r["capability"] for r in named} != set(required):
            return _gate("review", BLOCKED, "review_without_evaluation")
    return _gate("review", PASS)


def overall(gates: list[Json]) -> str:
    """One word for the row. `trial_complete` and `independently_reviewed` need every gate that comes before them."""
    states = {g["gate"]: g["state"] for g in gates}
    for bad in (REVOKED, EXPIRED):
        if bad in states.values():
            return bad
    if states["model"] != PASS:
        return UNAVAILABLE
    if all(v == PASS for v in states.values()):
        return "independently_reviewed"
    if all(states[g] == PASS for g in ("files", "admission", "trial")):
        return "trial_complete"
    return SYNTHETIC if SYNTHETIC in (states["trial"], states["evaluation"]) else BLOCKED
