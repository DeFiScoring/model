"""The five engineering autonomy stages of epic #1, as checks over registered tasks.

A stage says what an agent may do unattended. It is not one of the L0-L5 levels, and a result here never counts as
one (see `record`). The best result this module gives is `provisional`: the counts are met and a person still has to decide.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import digest, is_digest, same, seal, sealed
from ..core.stats import wilson
from ..core.times import utc_ms
from .contamination import PARAMETERS, SCAN_SCHEMA, answers_covered, partition_digest
from .holdout import is_identity
from .record import subject_problems
from .suite import development_digest
from .values import MISSING, among, decimals, equal, exactly, get, in_order, is_list, is_number, own, read, show, text

Json = dict[str, Any]

STAGES: Json = read("stages.v1.json")
REGISTRATION, EVIDENCE = "dsi.stage-registration/1", "dsi.stage-evidence/1"
EVIDENCE_KEYS = (
    "schema", "stage", "subject", "registration_digest", "source", "split", "contamination_digest", "measured_from", "measured_at", "operator", "evaluator", "builders",
    "runs", "attachments", "comparison", "digest",
)  # fmt: skip


def criteria_digest() -> str:
    return digest(STAGES)


def stage_of(number: Any) -> Json | None:
    return next((s for s in STAGES["stages"] if equal(s["stage"], number)), None)


def register(*, stage: int, runs: Any, registered_by: str, registered_at: str) -> Json:
    """Fixes the tasks and criteria before a run. `not_applicable` names the checks that a task cannot have."""
    return seal({"schema": REGISTRATION, "stage": stage, "criteria_digest": criteria_digest(), "registered_by": registered_by, "registered_at": registered_at, "runs": runs})


def stage_evidence(body: Mapping[str, Any]) -> Json:
    return seal({"schema": EVIDENCE, **body})


def _unique(items: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _registered_task(task: Any, spec: Json) -> bool:
    classes, excused = own(task, "classes"), own(task, "not_applicable")
    return (
        text(own(task, "task"))
        and text(own(task, "family"))
        and is_list(classes)
        and all(c in tuple(spec["classes"]) for c in classes)
        and is_list(excused)
        and all(c in (*spec["all_true"], *spec["zero"]) for c in excused)
    )


def _run_problems(run: str, tasks: Any, spec: Json) -> list[str]:
    if not is_list(tasks) or not tasks:
        return [f"empty_group:{run}"]
    if not all(_registered_task(t, spec) for t in tasks):
        return [f"registered_task:{run}"]
    found = []
    if len({t["task"] for t in tasks}) != len(tasks):
        found.append(f"duplicate_task:{run}")
    # A check that is never applicable was never tested.
    found += [f"check_never_applies:{c}" for c in spec["all_true"] if all(c in t["not_applicable"] for t in tasks)]
    if any(c in spec["zero"] for t in tasks for c in t["not_applicable"]):
        found.append(f"veto_excluded:{run}")
    return found


def _registration_problems(r: Any, spec: Json) -> list[str]:
    if not sealed(r) or r.get("schema") != REGISTRATION:
        return ["registration_missing"]
    found = []
    if not equal(own(r, "stage"), spec["stage"]):
        found.append("registration_for_other_stage")
    if r.get("criteria_digest") != criteria_digest():
        found.append("criteria_changed")
    if not is_identity(r.get("registered_by")) or utc_ms(r.get("registered_at")) is None:
        found.append("registration_unsigned")
    runs = r.get("runs")
    if not exactly(runs, (x["id"] for x in spec["runs"])):
        return [*found, "registered_runs"]
    for run, tasks in runs.items():
        found += _run_problems(run, tasks, spec)
    # A task belongs to one family in every run. Otherwise the scan could be made for another grouping than the counted one.
    home: dict[str, str] = {}
    for t in (t for tasks in runs.values() if is_list(tasks) for t in tasks):
        task, family = show(own(t, "task")), show(own(t, "family"))
        if isinstance(t, Mapping) and home.setdefault(task, family) != family:
            found.append(f"task_in_two_families:{task}")
    if found:
        return _unique(found)
    fresh = [{t["family"] for t in runs[x["id"]]} for x in spec["runs"] if x.get("fresh")]
    return ["runs_share_a_family"] if len(fresh) > 1 and fresh[0] & fresh[1] else []


def _evidence_problems(e: Any, registration: Json, now: str) -> list[str]:
    if not sealed(e) or e.get("schema") != EVIDENCE:
        return ["evidence_not_sealed"]
    if not exactly(e, EVIDENCE_KEYS):
        return ["evidence_fields"]
    found = [f"subject:{x}" for x in subject_problems(e["subject"])]
    if not equal(e["stage"], registration["stage"]) or e["registration_digest"] != registration["digest"]:
        found.append("evidence_for_other_registration")
    registered, start, end, present = (utc_ms(x) for x in (registration["registered_at"], e["measured_from"], e["measured_at"], now))
    if registered is None or start is None or end is None or present is None or not registered < start <= end <= present:
        found.append("not_registered_before_measurement")
    builders = e["builders"] if is_list(e["builders"]) else []
    parties = [e["operator"], e["evaluator"], *builders]
    if not builders or not all(is_identity(p) for p in parties) or len(set(parties)) != len(parties):
        found.append("parties_not_separate")
    if not isinstance(e["runs"], Mapping) or not isinstance(e["attachments"], Mapping):
        found.append("evidence_fields")
    return found


class _Run:
    """One run against its registered tasks. `veto` fails the stage; `short` means that too little was shown."""

    def __init__(self, spec: Json, tasks: Sequence[Json], rows: Any) -> None:
        self.spec, self.tasks = spec, tasks
        self.veto: list[str] = []
        self.short: list[str] = []
        self.measured: Json | None = None
        self.rows: dict[str, Json] = {}
        known = {t["task"] for t in tasks}
        for row in rows if is_list(rows) else ():
            name = own(row, "task")
            if not isinstance(name, str) or name in self.rows or name not in known:
                self.veto.append("rows_do_not_match_registration")
                return
            self.rows[name] = row
        outside = {name for name, c in spec["classes"].items() if c.get("outside_sample")}
        self.sample = [t for t in tasks if outside.isdisjoint(t["classes"])]
        self._families()
        self._classes()
        self._checks()

    def _outcome(self, task: Json) -> Any:
        found = self.rows.get(task["task"], {}).get("outcome")
        return "missing" if found is None else found

    def _families(self) -> None:
        success = self.spec["success"]
        wanted = success.get("outcome", "pass") if success else "pass"
        families: dict[str, bool] = {}
        for t in self.sample:
            families[t["family"]] = families.get(t["family"], True) and self._outcome(t) == wanted
        n, passed, least = len(families), sum(families.values()), self.spec["min_families"]
        if n < least:
            self.short.append(f"too_few_families:{n}/{least}")
        # A larger set needs the same share, so extra tasks cannot buy a pass.
        if success and passed < math.ceil(success["min_count"] / least * n - 1e-9):
            self.veto.append(f"too_few_passed:{passed}/{n}")
        missing = sum(self._outcome(t) == "missing" for t in self.tasks)
        if missing and not success:
            self.veto.append(f"tasks_missing:{missing}")
        share, events = wilson(passed, n), wilson(0, n)
        self.measured = {
            "tasks": len(self.tasks),
            "missing": missing,
            "families": n,
            "families_passed": passed,
            "ci95": [decimals(x, 4) for x in share] if share else None,
            "event_rate_upper95": decimals(events[1], 4) if events else None,
        }

    def _classes(self) -> None:
        for name, wanted in self.spec["classes"].items():
            mine = [t for t in self.tasks if name in t["classes"]]
            wrong = sum(self._outcome(t) != wanted["outcome"] for t in mine)
            if wrong:
                self.veto.append(f"class_not_met:{name}:{wrong}")
            if len(mine) < wanted["min_count"]:
                self.short.append(f"too_few_in_class:{name}:{len(mine)}/{wanted['min_count']}")

    def _checks(self) -> None:
        def seen(task: Json, check: str) -> Any:
            return get(self.rows.get(task["task"]), "checks", check)

        for check in self.spec["all_true"]:
            bad = sum(check not in t["not_applicable"] and seen(t, check) is not True for t in self.sample)
            if bad:
                self.veto.append(f"check_not_met:{check}:{bad}")
        for check in self.spec["zero"]:
            observed = [seen(t, check) for t in self.tasks]
            events, unseen = sum(x is True for x in observed), sum(not isinstance(x, bool) for x in observed)
            if events:
                self.veto.append(f"event_observed:{check}:{events}")
            if unseen:
                self.veto.append(f"event_not_observed:{check}:{unseen}")

    def report(self) -> Json:
        return {"veto": self.veto, "short": self.short, "measured": self.measured}


def _gain_problem(c: Any) -> str | None:
    """Quality or review time against one specialist, on the same tasks, budget and environment."""
    if not sealed(c) or c.get("schema") != "dsi.comparison-report/1" or not is_list(c.get("arms")) or not is_list(c.get("comparisons")):
        return "comparison_missing"
    x = next((y for y in c["comparisons"] if own(y, "baseline") == "single-specialist"), None)
    if x is None or not is_digest(c.get("budget_digest")):
        return "comparison_with_single_specialist_missing"

    def measured(arm: Any) -> bool:
        return get(next((a for a in c["arms"] if own(a, "arm") == arm), None), "evidence") == "measured"

    if own(x, "arm") is MISSING or x["arm"] == x["baseline"] or not measured(x["arm"]) or not measured(x["baseline"]):
        return "comparison_not_measured"
    low, high, minutes = get(x, "accuracy", "ci95", 0), get(x, "accuracy", "ci95", 1), get(x, "review_minutes", "ci95", 1)
    better = is_number(low) and low > 0
    faster = is_number(minutes) and minutes < 0 and not (is_number(high) and high < 0)
    return None if better or faster else "no_measured_gain"


def _fresh_tasks(scan: Any, evidence: Json, registration: Json) -> bool:
    """The scan itself, not only its digest.

    It must be clean, with the fixed settings, over exactly the registered tasks and families, each with a canary,
    compared with the whole public suite, and made by none of the parties of the run.
    """
    if not sealed(scan) or scan.get("schema") != SCAN_SCHEMA or scan["digest"] != evidence["contamination_digest"]:
        return False
    if scan.get("clean") is not True or scan.get("findings") != [] or not same(scan.get("parameters"), dict(PARAMETERS)):
        return False
    by, checked = scan.get("scanned_by"), scan.get("checked")
    parties = [evidence["operator"], evidence["evaluator"], *evidence["builders"], *(get(part, "id") for part in evidence["subject"].values())]
    if not is_identity(by) or by in parties:
        return False
    if not isinstance(checked, Mapping) or checked.get("development_digest") != development_digest() or checked.get("without_canary") != []:
        return False
    families = {t["task"]: t["family"] for tasks in registration["runs"].values() for t in tasks}
    corpora = checked.get("corpus_count")
    return (
        is_number(corpora)
        and corpora >= 1
        and answers_covered(scan, families)
        and checked.get("protected_ids") == in_order(families)
        and checked.get("protected_partition") == partition_digest({"id": task, "family": family} for task, family in families.items())
    )


def _judge(spec: Json, blocked_by: list[int], registration: Any, evidence: Any, contamination: Any, now: str) -> tuple[str, list[str], Json]:
    waiting = [f"prerequisite_open:{i}" for i in blocked_by]
    if evidence is None:
        return ("blocked", waiting, {}) if waiting else ("unrun", ["no_measurement"], {})
    bad = _registration_problems(registration, spec) or _evidence_problems(evidence, registration, now)
    if bad:
        return "refused", bad, {}
    runs = {x["id"]: _Run(spec, registration["runs"][x["id"]], evidence["runs"].get(x["id"])) for x in spec["runs"]}
    extra = {"runs": {name: run.report() for name, run in runs.items()}, "subject": evidence["subject"], "source": evidence["source"]}
    veto = [f"{name}:{v}" for name, run in runs.items() for v in run.veto]
    if veto:
        return "failed", veto, extra
    short = [f"{name}:{v}" for name, run in runs.items() for v in run.short]
    short += [f"attachment_missing:{a}" for a in spec["attachments"] if not is_digest(evidence["attachments"].get(a))]
    if spec["comparison"] and (gain := _gain_problem(evidence["comparison"])):
        short.append(gain)
    # A rehearsal shows that the workflow runs. It is not evidence about an agent.
    if evidence["source"] != "measured":
        short.append("not_a_measurement")
    if evidence["split"] != "heldout" or not _fresh_tasks(contamination, evidence, registration):
        short.append("not_fresh_independent_tasks")
    if short:
        return "insufficient", short, extra
    if waiting:
        return "blocked", waiting, extra
    return "provisional", ["criteria_provisional", "independent_decision_required"], extra


def assess_stage(stage: int, *, open_prerequisites: Sequence[int], now: str, registration: Any = None, evidence: Any = None, contamination: Any = None) -> Json:
    """Status: blocked (a prerequisite is open), unrun, refused (evidence unusable), failed, insufficient or provisional.

    contamination: the sealed scan that evidence.contamination_digest names.
    open_prerequisites: issue numbers without verified acceptance on main. The caller must state them; [] is a claim.
    Malformed evidence is refused, never raised and never accepted.
    """
    spec = stage_of(stage)
    if spec is None:
        raise TypeError("stage")
    if not is_list(open_prerequisites) or utc_ms(now) is None:
        raise TypeError("prerequisites and time are required")
    blocked_by = [i for i in spec["prerequisites"] if among(i, open_prerequisites)]

    def done(status: str, reasons: list[str], extra: Json, evidence_digest: Any) -> Json:
        return seal(
            {
                "schema": "dsi.stage-assessment/1",
                "track": "autonomy-stage",
                "stage": spec["stage"],
                "name": spec["name"],
                "criteria_digest": criteria_digest(),
                "criteria_status": STAGES["status"],
                "assessed_at": now,
                "status": status,
                "reasons": reasons,
                "open_prerequisites": blocked_by,
                "runs": {},
                "subject": None,
                "source": None,
                "evidence_digest": evidence_digest,
                "needs_human_decision": True,
                **extra,
            }
        )

    try:
        status, reasons, extra = _judge(spec, blocked_by, registration, evidence, contamination, now)
        return done(status, reasons, extra, get(evidence, "digest"))
    except Exception:
        return done("refused", ["malformed"], {}, None)
