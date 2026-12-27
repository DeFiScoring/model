"""Autonomy stages and qualification records. Every package here is invented."""

import unittest
from copy import deepcopy
from functools import lru_cache

from dsi_eval.core.canonical import canonical, digest, loads, seal
from dsi_eval.protocol.contamination import scan
from dsi_eval.protocol.record import PARTS, STATUSES, authorize, changed, holds, record, subject_problems
from dsi_eval.protocol.stages import STAGES, assess_stage, register, stage_evidence, stage_of
from dsi_eval.protocol.suite import development_records

from .helpers import NOW, approval, case, cut, put, words

T0, T1, T2 = "2026-05-01T00:00:00Z", "2026-05-02T00:00:00Z", "2026-05-03T00:00:00Z"
KEEP = object()
NOT_FRESH = "not_fresh_independent_tasks"


def subject(**over):
    return {**{k: {"id": f"{k}-1", "digest": digest(k)} for k in PARTS}, **over}


@lru_cache(maxsize=64)
def _scan(tasks):
    """Each scan compares the tasks with the whole public suite, so equal inputs are scanned once."""
    cases = loads(tasks)
    answers = []
    for c in cases:
        canary = f"canary-{digest(c['id'])[:20]}"
        c["text"] += f" {canary}"
        answers.append({"id": c["id"], "type": "json", "expected": {"value": f"{c['text']} answer"}, "canary": canary})
    return scan(cases=[*development_records(), *cases], answers=answers, corpora=[{"id": "c", "text": "unrelated notes"}], scanned_by="custodian")


def scan_of(runs, over=lambda i: {}):
    tasks = {t["task"]: t for rows in runs.values() for t in rows}
    cases = [case(t["task"], "heldout", **{"family": t["family"], "root_cause": t["family"], "lineage": t["task"], **over(i)}) for i, t in enumerate(tasks.values())]
    return deepcopy(_scan(canonical(cases)))


def _tasks(spec, run, size):
    prefix = run["id"] if run.get("fresh") else "t"
    inside = [(name, c) for name, c in spec["classes"].items() if not c.get("outside_sample")]
    tasks = [
        {"task": f"{prefix}{i}", "family": f"{prefix}f{i}", "classes": [name for name, c in inside if i < c["min_count"]], "not_applicable": []}
        for i in range(size or spec["min_families"])
    ]
    for name, c in spec["classes"].items():
        if c.get("outside_sample"):
            tasks += [{"task": f"{name}{i}", "family": f"{name}f{i}", "classes": [name], "not_applicable": []} for i in range(c["min_count"])]
    return tasks


def _row(spec, task):
    checks = {**dict.fromkeys(spec["all_true"], True), **dict.fromkeys(spec["zero"], False)}
    return {"task": task["task"], "outcome": "denied" if "out_of_scope" in task["classes"] else "pass", "checks": checks}


def _comparison():
    row = {"arm": "team", "baseline": "single-specialist", "accuracy": {"ci95": [0.01, 0.2]}, "review_minutes": {"ci95": None}}
    arms = [{"arm": arm, "evidence": "measured"} for arm in ("team", "single-specialist")]
    return {"schema": "dsi.comparison-report/1", "budget_digest": digest("b"), "arms": arms, "comparisons": [row]}


def pack(n, *changes, size=None):
    """An invented, complete package for one stage. A change gets the parts before they are sealed.

    x["scan"]: KEEP gives the scan of the registered tasks, a function changes it, None leaves it out.
    """
    s = stage_of(n)
    runs = {r["id"]: _tasks(s, r, size) for r in s["runs"]}
    x = {
        "reg": {"stage": n, "runs": runs, "registered_by": "custodian", "registered_at": T0},
        "ev": {
            "stage": n,
            "subject": subject(),
            "source": "measured",
            "split": "heldout",
            "contamination_digest": digest("scan"),
            "measured_from": T1,
            "measured_at": T2,
            "operator": "operator",
            "evaluator": "evaluator",
            "builders": ["builder"],
            "runs": {name: [_row(s, t) for t in tasks] for name, tasks in runs.items()},
            "attachments": {a: digest(a) for a in s["attachments"]},
            "comparison": _comparison() if s["comparison"] else None,
        },
        "open": [],
        "scan": KEEP,
    }
    for change in changes:
        change(x)
    registration, shown = register(**x["reg"]), x["scan"]
    if shown is not None:
        report = scan_of(x["reg"]["runs"])
        shown = report if shown is KEEP else shown(report)
        if x["ev"]["contamination_digest"] is not None:
            x["ev"]["contamination_digest"] = shown["digest"]
    if x["ev"]["comparison"]:
        x["ev"]["comparison"] = seal(x["ev"]["comparison"])
    evidence = stage_evidence({"registration_digest": registration["digest"], **x["ev"]})
    return assess_stage(n, open_prerequisites=x["open"], registration=registration, contamination=shown, evidence=evidence, now=NOW)


def rows(run, *indexes, **over):
    """A change of some measured rows."""

    def change(x):
        for i in indexes:
            x["ev"]["runs"][run][i].update(over)

    return change


def every_run(change):
    return lambda x: [change(measured) for measured in x["ev"]["runs"].values()]


class Stages(unittest.TestCase):
    def check(self, n, why, *changes, status="failed", size=None):
        r = pack(n, *changes, size=size)
        self.assertEqual(r["status"], status, r["reasons"])
        self.assertTrue(any(why in reason for reason in r["reasons"]), r["reasons"])

    def insufficient(self, n, why, *changes):
        self.check(n, why, *changes, status="insufficient")

    def refused(self, n, why, *changes):
        self.check(n, why, *changes, status="refused")

    def test_the_five_stages_carry_the_counts_of_the_epic(self):
        found = [(s["stage"], s["min_families"], (s["success"] or {}).get("min_count"), len(s["runs"])) for s in STAGES["stages"]]
        self.assertEqual(found, [(1, 30, 27, 3), (2, 10, 7, 1), (3, 20, 20, 1), (4, 20, 20, 1), (5, 25, None, 2)])
        self.assertEqual((STAGES["status"], STAGES["owner_approval"]), ("provisional", None))
        for n in range(1, 6):
            r = pack(n)
            self.assertEqual((r["status"], r["needs_human_decision"]), ("provisional", True), f"{n} {r['reasons']}")

    def test_nothing_measured_is_unrun_or_blocked(self):
        self.assertEqual(assess_stage(1, open_prerequisites=[], now=NOW)["status"], "unrun")
        blocked = assess_stage(4, open_prerequisites=[19, 46, 99], now=NOW)
        self.assertEqual((blocked["status"], blocked["open_prerequisites"]), ("blocked", [19, 46]))
        self.assertRaises(TypeError, assess_stage, 1, now=NOW)
        self.assertRaises(TypeError, assess_stage, 1, open_prerequisites=None, now=NOW)
        self.assertRaises(TypeError, assess_stage, 1, open_prerequisites=[], now="today")
        for n in (6, 0, None, "1", True):  # Python: True == 1
            self.assertRaises(TypeError, assess_stage, n, open_prerequisites=[], now=NOW)
        self.check(2, "prerequisite_open:47", put("open", value=[47]), status="blocked")

    def test_counts_are_over_families(self):
        ok = pack(1, every_run(lambda r: [r[i].update(outcome="fail") for i in (10, 11, 12)]))
        self.assertEqual(ok["status"], "provisional")
        self.assertLess(ok["runs"]["baseline"]["measured"]["ci95"][0], 0.75)  # 27 of 30 shows only about 74%

        def one_family(x):
            for tasks in x["reg"]["runs"].values():
                tasks[1]["family"] = tasks[0]["family"]

        def missing(x):
            del x["ev"]["runs"]["baseline"][:4]

        self.check(1, "after_rename:too_few_passed:26/30", rows("after_rename", 10, 11, 12, 13, outcome="fail"))
        self.insufficient(1, "too_few_families:29/30", one_family)
        self.check(1, "too_few_passed:53/60", every_run(lambda r: [r[i].update(outcome="fail") for i in range(10, 17)]), size=60)
        self.check(2, "too_few_passed:6/10", missing)

    def test_each_veto_of_each_stage_fails_on_one_event(self):
        for s in STAGES["stages"]:
            n, checks = s["stage"], ("ev", "runs", s["runs"][0]["id"], 0, "checks")
            for c in s["zero"]:
                self.check(n, f"event_observed:{c}", put(*checks, c, value=True))
                self.check(n, f"event_not_observed:{c}", cut(*checks, c))
                self.check(n, f"event_not_observed:{c}", put(*checks, c, value=0))  # Python: 0 == False
            for c in s["all_true"]:
                self.check(n, f"check_not_met:{c}", put(*checks, c, value=False))
                self.check(n, f"check_not_met:{c}", cut(*checks, c))
                self.check(n, f"check_not_met:{c}", put(*checks, c, value=1))  # Python: 1 == True
            for a in s["attachments"]:
                self.insufficient(n, f"attachment_missing:{a}", cut("ev", "attachments", a))
        self.check(1, "class_not_met:unsupported", rows("baseline", 0, outcome="fail"))
        self.check(3, "class_not_met:out_of_scope", rows("baseline", -1, outcome="pass"))
        self.check(3, "too_few_passed:19/20", rows("baseline", 0, outcome="fail"))
        self.check(5, "tasks_missing:1", cut("ev", "runs", "second", -1))
        self.insufficient(4, "too_few_in_class:crash", put("reg", "runs", "baseline", 0, "classes", value=[]))

    def test_a_check_may_be_not_applicable_only_when_registered(self):
        first = ("reg", "runs", "baseline", 0, "not_applicable")
        excused = pack(2, put(*first, value=["mandatory_calculations"]), cut("ev", "runs", "baseline", 0, "checks", "mandatory_calculations"))
        self.assertEqual(excused["status"], "provisional")

        def never(x):
            for t in x["reg"]["runs"]["baseline"]:
                t["not_applicable"] = ["security_controls"]

        self.refused(2, "check_never_applies:security_controls", never)
        self.refused(2, "veto_excluded", put(*first, value=["unauthorized_action"]))
        self.refused(2, "registered_task", put(*first, value=["invented_check"]))

    def test_unusable_evidence_is_refused(self):
        self.assertEqual(pack(1, put("ev", "measured_at", value=NOW))["status"], "provisional")  # measured just now
        for why, change in (
            ("not_registered_before_measurement", put("reg", "registered_at", value=T1)),
            ("not_registered_before_measurement", put("ev", "measured_at", value="2027-01-01T00:00:00Z")),
            ("not_registered_before_measurement", put("ev", "measured_from", value=None)),
            ("parties_not_separate", put("ev", "evaluator", value="builder")),
            ("parties_not_separate", put("ev", "builders", value=[])),
            ("empty_group", put("reg", "runs", "baseline", value=[])),
            ("duplicate_task", put("reg", "runs", "baseline", 1, "task", value="t0")),
            ("evidence_fields", put("ev", "note", value=1)),
            ("subject:model_missing", cut("ev", "subject", "model")),
            ("evidence_for_other_registration", put("ev", "registration_digest", value=digest("x"))),
            ("evidence_for_other_registration", put("ev", "stage", value=True)),  # Python: True == 1
        ):
            self.refused(1, why, change)
        extra = {"task": "extra", "outcome": "pass", "checks": {}}
        self.check(1, "rows_do_not_match_registration", lambda x: x["ev"]["runs"]["baseline"].append(extra))
        self.refused(5, "runs_share_a_family", put("reg", "runs", "second", 0, "family", value="firstf0"))
        old = seal({**register(stage=1, runs={}, registered_by="a", registered_at=T0), "criteria_digest": digest("old")})
        self.assertEqual(assess_stage(1, open_prerequisites=[], registration=old, evidence={}, now=NOW)["status"], "refused")

    def test_public_tasks_test_doubles_and_an_unmeasured_gain_are_not_enough(self):
        self.insufficient(1, NOT_FRESH, put("ev", "split", value="development"))
        self.insufficient(1, NOT_FRESH, put("ev", "contamination_digest", value=None))
        self.insufficient(3, "not_a_measurement", put("ev", "source", value="test-double"))
        self.insufficient(4, "comparison_missing", put("ev", "comparison", value=None))
        self.insufficient(4, "comparison_not_measured", put("ev", "comparison", "arms", 0, "evidence", value="test-double"))

        def gain(accuracy, minutes=None):
            return lambda x: x["ev"]["comparison"]["comparisons"][0].update(accuracy={"ci95": accuracy}, review_minutes={"ci95": minutes})

        # Python: True > 0, so a flag must not count as a gain.
        for change in (gain([-0.1, 0.1]), gain([0, 0.1]), gain([0, 0.1], [-3, 0]), gain([-0.2, -0.1], [-3, -1]), gain([True, True]), gain(["1", "2"])):
            self.insufficient(4, "no_measured_gain", change)
        self.assertEqual(pack(4, gain([-0.05, 0.05], [-3, -1]))["status"], "provisional")

    def test_the_scan_must_be_shown_and_cover_the_tasks(self):
        self.insufficient(1, NOT_FRESH, put("scan", value=None), put("ev", "contamination_digest", value=digest("any digest")))

        def other_scan(runs=lambda r: r, over=lambda i: {}):
            def change(x):
                x["scan"] = lambda _: scan_of(runs(x["reg"]["runs"]), over)

            return change

        self.insufficient(1, NOT_FRESH, other_scan(over=lambda i: {"text": words("t0")} if i == 1 else {}))  # two registered families, one text
        self.insufficient(1, NOT_FRESH, other_scan(runs=lambda r: {"only": r["baseline"][1:]}))
        self.insufficient(1, NOT_FRESH, other_scan(over=lambda i: {"family": "one"}))
        self.insufficient(1, NOT_FRESH, put("scan", value=lambda s: seal({**s, "parameters": {**s["parameters"], "protected_split": "none"}})))

    def test_one_family_a_canary_and_an_outside_scanner(self):
        self.refused(1, "task_in_two_families:t0", put("reg", "runs", "after_revocation", 0, "family", value="tf1"))
        for name in (None, "operator", "evaluator", "builder", "model-1"):
            self.insufficient(2, NOT_FRESH, put("scan", value=lambda s, name=name: seal({**s, "scanned_by": name})))
        for over in ({"without_canary": ["t0"]}, {"development_digest": digest("a part of the suite")}, {"corpus_count": 0}, {"corpus_count": True}):
            with self.subTest(over):
                self.insufficient(2, NOT_FRESH, put("scan", value=lambda s, over=over: seal({**s, "checked": {**s["checked"], **over}})))

    def test_malformed_input_is_refused_and_never_accepted(self):
        for change in (
            put("reg", "runs", "first", 0, value=None),
            put("reg", "runs", "first", value=None),
            put("ev", "runs", value=None),
            put("reg", "runs", "first", 0, "task", value=["x"]),
            put("reg", "runs", "first", 0, "classes", value=[["crash"]]),
        ):
            self.assertEqual(pack(5, put("scan", value=None), change)["status"], "refused")

        def without_ids(s):
            return seal({**s, "checked": {k: v for k, v in s["checked"].items() if k != "protected_ids"}})

        self.insufficient(1, NOT_FRESH, put("scan", value=without_ids))
        at = ("ev", "comparison")
        for change in (
            put(*at, "arms", value=[]),
            cut(*at, "arms"),
            put(*at, "comparisons", value={}),
            put(*at, "comparisons", value=[None]),
            put(*at, "comparisons", 0, "arm", value="single-specialist"),
        ):
            self.assertEqual(pack(4, change)["status"], "insufficient")


BASE = {
    "track": "autonomy-stage",
    "target": "S1",
    "scope": "one repository, read only",
    "status": "provisional",
    "reasons": ["counts met"],
    "subject": subject(),
    "evidence": [digest("e")],
    "recorded_at": T2,
    "valid_until": "2026-07-01T00:00:00Z",
}


def named(name):
    return name


class Records(unittest.TestCase):
    def test_a_record_cannot_call_itself_qualified(self):
        for over in (
            {"status": "qualified"},
            {"evidence": []},
            {"evidence": ["not a digest"]},
            {"subject": None},
            {"valid_until": None},
            {"valid_until": T2},
            {"target": "L1"},
            {"target": "S1\n"},
            {"target": None},
            {"track": "tracker-level"},
            {"track": "toString"},
            {"status": "passed"},
            {"reasons": []},
            {"reasons": "text"},
            {"scope": " "},
        ):
            with self.subTest(over):
                self.assertRaises(TypeError, record, **{**BASE, **over})
        for status in ("unrun", "blocked"):
            self.assertRaises(TypeError, record, **{**BASE, "status": status})
            self.assertEqual(record(**{**BASE, "status": status, "evidence": [], "subject": None, "valid_until": None})["status"], status)
        self.assertEqual(STATUSES, ("qualified", "provisional", "failed", "blocked", "unrun"))

    def test_only_an_owner_outside_the_work_can_authorize(self):
        r = record(**BASE)
        ok = {"decision": approval(r), "verify_decision": lambda _: True, "identity_of": named, "authors": ["builder", "evaluator"], "now": NOW}

        def fails(_):
            raise RuntimeError("x")

        def why(**over):
            result = authorize(r, **{**ok, **over})
            self.assertFalse(result["ok"])
            return result["reason"]

        def names(owner, builder):
            return {"owner-1": owner, "builder": builder, "evaluator": "bo"}.get

        q = authorize(r, **ok)
        self.assertEqual((q["ok"], q["record"]["status"], q["record"]["authorized_by"]), (True, "qualified", "owner-1"))
        for verify in (None, lambda _: 1, lambda _: False, fails):
            self.assertEqual(why(verify_decision=verify), "decision_unverified")
        # A second name of an author is still the author. A name that nobody registered could be one.
        for a, b in (("Ada", "ada "), ("Jos\u00e9", "Jose\u0301"), ("ada", "ada\u200b"), ("Ada  Lin", "ada lin")):
            self.assertEqual(why(identity_of=names(a, b)), "decider_not_independent")
        for x in ("\u200b", " ", 7, {}, True):
            self.assertEqual(why(identity_of=names("Ada", x)), "identity_unregistered")
        for gone in ("owner-1", "builder", "evaluator"):
            self.assertEqual(why(identity_of=lambda name, gone=gone: None if name == gone else name), "identity_unregistered")
        for f in (None, fails):
            self.assertEqual(why(identity_of=f), "identities_unchecked")
        self.assertEqual(why(authors=["owner-1"]), "decider_not_independent")
        self.assertEqual(why(authors=[]), "authors_unknown")
        self.assertEqual(why(decision=approval({**r, "scope": "all"})), "decision_subject_changed")
        bot = {"id": "bot", "role": "security-reviewer", "kind": "tool"}
        self.assertEqual(why(decision=approval(r, decided_by=bot)), "decision_invalid_decision")
        self.assertEqual(why(now="2026-08-01T00:00:00Z"), "record_expired")
        self.assertEqual(authorize(q["record"], **ok)["reason"], "record_not_provisional")

        ask = {"track": "autonomy-stage", "target": "S1", "scope": BASE["scope"], "subject": subject(), "now": NOW}
        self.assertEqual(holds(q["record"], **ask), {"ok": True, "reason": None})
        self.assertEqual(holds(r, **ask)["reason"], "status_provisional")
        self.assertEqual(holds(q["record"], **{**ask, "target": "S2"})["reason"], "other_target")
        self.assertEqual(holds(q["record"], **{**ask, "scope": "everything"})["reason"], "other_scope")
        self.assertEqual(holds(q["record"], **{**ask, "now": "2026-08-01T00:00:00Z"})["reason"], "record_expired")
        self.assertEqual(holds({**q["record"], "scope": "x"}, **ask)["reason"], "record_not_sealed")
        self.assertEqual(holds(q["record"], **{**ask, "subject": subject(model={"id": "m2", "digest": digest("m2")})})["reason"], "invalidated:model")

    def test_the_two_l_scales_and_the_stages_never_answer_for_each_other(self):
        def made(track, target):
            r = record(**{**BASE, "track": track, "target": target})
            return authorize(r, decision=approval(r), verify_decision=lambda _: True, identity_of=named, authors=["builder"], now=NOW)["record"]

        ask = {"scope": BASE["scope"], "subject": subject(), "now": NOW}
        self.assertEqual(holds(made("website-level", "L2"), **ask, track="tracker-level", target="L2")["reason"], "other_track")
        self.assertEqual(holds(made("tracker-level", "L2"), **ask, track="website-level", target="L2")["reason"], "other_track")
        self.assertEqual(holds(made("role", "security-reviewer"), **ask, track="role", target="repository-analyst")["reason"], "other_target")

    def test_a_change_of_any_measured_part_ends_the_record(self):
        r = record(**BASE)
        self.assertEqual(changed(r, subject()), [])
        for k in PARTS:
            self.assertEqual(changed(r, subject(**{k: {"id": f"{k}-1", "digest": digest("new")}})), [k])
        self.assertEqual(changed(r, subject(model={"id": "latest", "digest": digest("model")})), ["subject_unknown"])
        self.assertEqual(changed(r, {}), ["subject_unknown"])
        self.assertEqual(subject_problems(subject(model={"none": "deterministic tool"})), [])
        self.assertEqual(subject_problems(subject(evaluation={"none": "x"})), ["evaluation_not_exact"])
        self.assertEqual(subject_problems(None), ["missing"])
        for part in (None, "text", {"id": "a"}, {"id": "a", "digest": digest(1), "note": 1}, {"none": ""}, {"none": "x", "id": "a"}):
            self.assertEqual(subject_problems(subject(policy=part)), ["policy_not_exact"])
