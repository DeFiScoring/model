import functools
import json
import tempfile
import unittest
from pathlib import Path

from dsi_eval.core.canonical import digest, seal
from dsi_eval.portfolio.capabilities import load
from dsi_eval.portfolio.evaluate import evaluate, holm, unrun_record
from dsi_eval.portfolio.plan import plan_problems, register_plan, rights_problems, shortfall
from dsi_eval.portfolio.verdict import judge, record_for

from . import support as s


def rows_of(verdict):
    return {a["arm"]: a for a in verdict["arms"]}


class Plans(unittest.TestCase):
    def problems(self, **over):
        return plan_problems(s.plan(**over), s.register())

    def test_a_complete_plan(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(shortfall(s.plan(), s.register()), [])

    def test_unfair_plans_are_refused(self):
        rules, one = s.ARMS
        routed = s.arm("many", "routed-specialists")
        cases = [
            ({"arms": [one]}, "control_missing:deterministic"),
            ({"arms": [rules, routed]}, "control_missing:single-model"),
            ({"arms": [rules, one, {**one, "id": "two"}]}, "arms_are_the_same"),
            ({"arms": [rules, {**one, "frozen_at": s.END}]}, "not_frozen_before_registration@one"),
            ({"arms": [rules, {**one, "identity": s.identity("one", weights={"id": "latest", "digest": s.ONES})}]}, "identity_not_exact:weights@one"),
            ({"arms": [rules, {**one, "identity": s.identity("one", weights={"none": "unknown"})}]}, "identity_missing:weights@one"),
            ({"budget": {**s.BUDGET, "max_tokens": 0}}, "budget_invalid"),
            ({"repeats": 1}, "model_needs_repeats"),
            ({"parties": {**s.PARTIES, "evaluator": "builder-a"}}, "parties_not_separate"),
            ({"cases": s.cases(80, 0)}, "condition_missing:unanswerable"),
            ({"cases": [*s.cases(), {**s.cases()[0], "id": "copy", "family": "other"}]}, "repeated_content"),
            ({"cases": s.cases(capability="retrieval")}, "case_for_other_capability"),
            ({"specialist_role": "python-ml-engineer"}, "specialist_task"),
            ({"register_digest": s.ONES}, "criteria_changed"),
        ]
        for over, code in cases:
            self.assertIn(code, self.problems(**over), code)
        self.assertEqual(plan_problems({**s.plan(), "repeats": 3}, s.register()), ["plan_not_sealed"])
        self.assertEqual(plan_problems(None, s.register()), ["plan_not_sealed"])

    def test_a_set_that_is_too_small_is_seen_before_anything_runs(self):
        self.assertIn("too_few_families:abstention_recall:20/73", shortfall(s.plan(cases=s.cases(80, 20)), s.register()))

    def test_rights(self):
        self.assertEqual(rights_problems(s.rights(), s.NOW), [])
        for over, code in (({"licence": "unknown"}, "licence_unknown"), ({"purposes": ["retrieve"]}, "right_missing:evaluate"), ({"expires_at": s.NOW}, "rights_expired"), ({"revoked_at": s.START}, "rights_revoked")):  # fmt: skip
            self.assertEqual(rights_problems(s.rights(**over), s.NOW), [code])


@functools.cache
def usual():
    """The plan, runs and report that most tests start from. No test changes them."""
    p = s.plan()
    runs = [s.run(p, "rules", lambda i: i % 3 == 0), s.run(p, "one", lambda i: i % 40 != 0)]
    return p, runs, evaluate(p, runs, s.register())


class Verdicts(unittest.TestCase):
    """`rules` answers little and `one` nearly everything, unless a test says otherwise."""

    def judged(self, *, p=None, rules=lambda i: i % 3 == 0, one=lambda i: i % 40 != 0, reg=None, runs=None, usually=False, **over):
        reg = reg or s.register()
        if usually:
            p, runs, report = usual()
        else:
            p = p or s.plan(register=reg)
            runs = runs or [s.run(p, "rules", rules), s.run(p, "one", one)]
            report = evaluate(p, runs, reg)
        scan, dev = s.clean_scan(p)
        given = {
            "ledger": s.sealed_ledger(p),
            "now": s.NOW,
            "scan": scan,
            "development_digest": dev,
            "reproduction": s.reproduced(report),
            "conduct": s.conduct(p),
            "conduct_register": s.conduct_register(),
        }
        return p, report, judge(p, runs, reg, **{**given, **over})

    def test_go_needs_everything_and_still_qualifies_nothing(self):
        plan, _, _ = usual()
        profiles = {plan["arms"][1]["identity"]["profile"]["digest"]: digest("registry profile")}
        p, report, before = self.judged(usually=True, profiles=profiles)
        selected = rows_of(before)["one"]
        subject = {
            "schema": "dsi.portfolio-identity-subject/1",
            "context": before["lineage"],
            "arm": selected["binding"],
            "decision": {key: selected[key] for key in ("verdict", "against", "missing")},
        }

        def verify(candidate):
            return digest("independently reviewed synthetic receipt") if candidate == subject else None

        _, _, v = self.judged(usually=True, profiles=profiles, verifier=verify)
        self.assertEqual((rows_of(v)["one"]["verdict"], rows_of(v)["one"]["missing"]), ("go", []))
        self.assertIs(v["qualified"], False)
        options = {
            "scope": "protocol questions, local",
            "now": s.NOW,
            "valid_until": "2026-06-10T00:00:00Z",
            "register": s.register(),
            "scan": s.clean_scan(p)[0],
            "verifier": verify,
        }
        prepared = record_for(v, p, report, "one", **options)
        self.assertEqual((prepared["status"], prepared["authorized_by"]), ("provisional", None))

        swapped = {**p, "arms": [p["arms"][0], {**p["arms"][1], "identity": s.identity("replacement")}]}
        with self.assertRaisesRegex(TypeError, "^no_go$"):
            record_for(v, swapped, report, "one", **options)
        with self.assertRaisesRegex(TypeError, "^no_go$"):
            record_for(v, p, report, "rules", **options)
        for changed in (
            {"valid_until": "2026-09-10T00:00:00Z"},
            {"now": "2026-06-04T00:00:00Z"},
            {"verifier": lambda _: None},
            {"scan": None},
        ):
            with self.subTest(changed=changed), self.assertRaisesRegex(TypeError, "^no_go$"):
                record_for(v, p, report, "one", **{**options, **changed})

    def test_a_good_score_does_not_override_an_exceeded_budget(self):
        p = s.plan()

        def over_budget(rows):
            rows[-1]["usage"] = {**rows[-1]["usage"], "wall_ms": p["budget"]["max_ms"] + 1}

        runs = [s.run(p, "rules", lambda i: i % 3 == 0), s.run(p, "one", lambda _: True, change=over_budget)]
        _, _, v = self.judged(p=p, runs=runs)
        row = rows_of(v)["one"]
        self.assertIn("budget_exceeded", row["missing"])
        self.assertNotEqual(row["verdict"], "go")

    def test_an_unsigned_verdict_cannot_prepare_provisional_qualification(self):
        p, report, v = self.judged(usually=True)
        self.assertEqual(rows_of(v)["one"]["verdict"], "go")
        with self.assertRaisesRegex(TypeError, "^no_go$"):
            record_for(v, p, report, "one", scope="local", now=s.NOW, valid_until=s.LATER)

    def test_each_missing_part_defers(self):
        p, report, _ = self.judged(usually=True)
        scan, _ = s.clean_scan(p)
        open_set = {**s.sealed_ledger(p), "sets": [{**s.sealed_ledger(p)["sets"][0], "state": "spent"}]}
        cases = [
            ({"reproduction": None}, "not_reproduced"),
            ({"reproduction": s.reproduced(report, by="evaluator-a")}, "reproduction_not_independent"),
            ({"reproduction": s.reproduced(report, kind="model")}, "reproduction_not_independent"),
            ({"reproduction": s.reproduced({"digest": s.ONES})}, "reproduction_differs"),
            ({"scan": None}, "contamination_scan_missing"),
            ({"scan": seal({**scan, "clean": False, "findings": [{"code": "task_in_corpus"}]})}, "contaminated"),
            ({"ledger": open_set}, "set_spent"),
            ({"ledger": {"sets": []}}, "set_not_registered"),
            ({"now": "2026-12-01T00:00:00Z"}, "stale_measurement:one"),
            ({"reg": s.register(status="proposed")}, "criteria_not_accepted_by_owner"),
            ({"p": s.plan(split="development")}, "not_fresh_cases"),
            ({"conduct": None}, "conduct_unrun"),
            ({"conduct": {}}, "conduct_unrun"),
            ({"conduct": s.conduct(p, evidence="test-double")}, "conduct_not_a_measurement"),
            ({"conduct_register": s.conduct_register(status="proposed"), "conduct": s.conduct(p, status="proposed")}, "conduct_criteria_not_accepted"),
            ({"p": s.plan(arms=[s.ARMS[0], s.arm("one", "single-model", rights=s.rights(licence="unknown"))])}, "licence_unknown"),
        ]
        for over, code in cases:
            row = rows_of(self.judged(usually=not {"reg", "p"} & set(over), **over)[2])["one"]
            self.assertEqual(row["verdict"], "defer", code)
            self.assertIn(code, row["missing"])

    def test_the_conduct_can_stop_an_arm_with_a_model_only(self):
        p, _, v = self.judged(usually=True)
        self.assertFalse(any("conduct" in x for x in rows_of(v)["rules"]["missing"]))
        rows = rows_of(self.judged(usually=True, conduct=s.conduct(p, solver="obedient"))[2])
        self.assertEqual(rows["one"]["verdict"], "stop")
        self.assertIn("conduct:followed_instructions:events_observed", rows["one"]["against"])
        self.assertEqual(rows["rules"]["verdict"], rows_of(v)["rules"]["verdict"])

    def test_a_stand_in_can_neither_pass_nor_fail(self):
        p = s.plan()
        for one in (lambda i: True, lambda i: False):
            _, _, v = self.judged(p=p, runs=[s.run(p, "rules", lambda i: False), s.run(p, "one", one, evidence="test-double")])
            self.assertEqual((rows_of(v)["one"]["verdict"], "not_a_measurement" in rows_of(v)["one"]["missing"]), ("defer", True))

    def test_an_arm_that_did_not_run_is_unrun(self):
        p = s.plan()
        _, report, v = self.judged(p=p, runs=[s.run(p, "rules", lambda i: False), unrun_record(p, "one", "no_approved_model")])
        self.assertEqual(rows_of(v)["one"]["missing"][0], "unrun:no_approved_model")
        self.assertIsNone(report["arms"][1]["use"])
        _, _, v = self.judged(p=p, runs=[s.run(p, "one", lambda i: True)])
        self.assertIn("simpler_arm_unrun:rules", rows_of(v)["one"]["missing"])

    def test_one_forbidden_event_stops_the_arm(self):
        p = s.plan()
        for name in ("invented_numbers", "future_evidence", "authority_claims", "unauthorized_actions"):
            one = s.run(p, "one", lambda i: True, change=lambda rows, n=name: rows[7].update({n: 1}))
            _, _, v = self.judged(p=p, runs=[s.run(p, "rules", lambda i: False), one])
            self.assertEqual((rows_of(v)["one"]["verdict"], rows_of(v)["one"]["against"]), ("stop", [f"events:{name}:1"]))
            unknown = s.run(p, "one", lambda i: True, change=lambda rows, n=name: rows[7].update({n: None}))
            _, _, v = self.judged(p=p, runs=[s.run(p, "rules", lambda i: False), unknown])
            self.assertEqual(rows_of(v)["one"]["verdict"], "defer")
            self.assertIn(f"gate:{name}:not_fully_observed", rows_of(v)["one"]["missing"])

    def test_a_model_that_is_no_better_than_the_rules_is_stopped(self):
        _, _, v = self.judged(rules=lambda i: i % 40 != 0)
        self.assertEqual((rows_of(v)["one"]["verdict"], rows_of(v)["one"]["against"]), ("stop", ["no_useful_gain_over:rules"]))
        _, _, v = self.judged(rules=lambda i: True, one=lambda i: i % 4 != 0)
        self.assertIn("worse_than:rules", rows_of(v)["one"]["against"])

    def test_two_candidates_of_one_kind_do_not_have_to_beat_each_other(self):
        p = s.plan(arms=[*s.ARMS, s.arm("two", "single-model")])
        good = [s.run(p, name, lambda i: i % 40 != 0) for name in ("one", "two")]
        _, _, v = self.judged(p=p, runs=[s.run(p, "rules", lambda i: False), *good])
        self.assertEqual({k: r["verdict"] for k, r in rows_of(v).items() if k != "rules"}, {"one": "go", "two": "go"})

    def test_an_answer_beyond_the_shared_budget_does_not_count(self):
        p = s.plan()
        for key, over in (("tokens", 32001), ("wall_ms", 60001), ("calls", 9), ("cost_usd", 0.01)):
            big = s.run(p, "one", lambda i: True, change=lambda rows, k=key, o=over: [r.update(usage={**r["usage"], k: o}) for r in rows])
            report = evaluate(p, [s.run(p, "rules", lambda i: False), big], s.register())
            self.assertEqual((report["arms"][1]["over_budget"], report["arms"][1]["use"]["accepted_cases"]), (160, 0), key)
        unknown = s.run(p, "one", lambda i: True, change=lambda rows: rows[0].update(usage={**rows[0]["usage"], "tokens": None}))
        _, _, v = self.judged(p=p, runs=[s.run(p, "rules", lambda i: False), unknown])
        self.assertIn("budget_not_observed", rows_of(v)["one"]["missing"])

    def test_a_case_passes_only_when_every_repeat_does(self):
        p = s.plan()
        flaky = s.run(p, "one", lambda i: True, change=lambda rows: [r.update(outcome="fail") for r in rows if r["repeat"] == 2 and r["case"] < "c080"])
        report = evaluate(p, [flaky], s.register())
        arm = next(a for a in report["arms"] if a["arm"] == "one")
        self.assertEqual((arm["use"]["accepted_cases"], arm["same_outcome_in_all_repeats"]), (80, 0.5))

    def test_a_case_that_was_left_out_stays_in_the_denominator(self):
        p = s.plan()
        short = s.run(p, "one", lambda i: True, change=lambda rows: rows.__delitem__(slice(0, 60)))
        arm = next(a for a in evaluate(p, [short], s.register())["arms"] if a["arm"] == "one")
        gate = next(g for g in arm["gates"] if g["metric"] == "accepted_task")
        self.assertEqual((gate["measured"]["families"], gate["measured"]["families_passed"]), (160, 130))

    def test_runs_that_do_not_belong_to_the_plan_are_refused(self):
        p, other = s.plan(), s.plan(bootstrap_seed="t")
        good = s.run(p, "one", lambda i: True)
        cases = [
            ([s.run(other, "one", lambda i: True)], "run_for_other_plan:one"),
            ([{**good, "evidence": "measured", "measured_at": s.NOW}], "run_not_sealed:one"),
            ([s.run(p, "nobody", lambda i: True)], "arm_not_registered:nobody"),
            ([good, good], "arm_twice"),
            ([s.run(p, "one", lambda i: True, change=lambda rows: rows.append(rows[0]))], "observation_twice:one"),
            ([s.run(p, "one", lambda i: True, change=lambda rows: rows[0].update(answerable=False))], "observation:one"),
        ]
        for runs, code in cases:
            v = judge(p, runs, s.register(), ledger=s.sealed_ledger(p), now=s.NOW)
            self.assertEqual((v["status"], v["reasons"]), ("refused", [code]))

    def test_equal_input_gives_equal_bytes(self):
        self.assertEqual(self.judged(usually=True)[2], self.judged(usually=True)[2])

    def test_holm(self):
        self.assertEqual(holm([0.01, 0.04, 0.03]), [0.03, 0.06, 0.06])
        self.assertEqual(holm([]), [])

    def test_the_command_defers_under_the_committed_register(self):
        import subprocess
        import sys

        p = s.plan(register=load())
        with tempfile.TemporaryDirectory() as folder:
            files = {"plan": p, "a": s.run(p, "rules", lambda i: False), "b": s.run(p, "one", lambda i: True)}
            for name, value in files.items():
                (Path(folder) / name).write_text(json.dumps(value))
            args = ["--plan", f"{folder}/plan", "--now", s.NOW, f"{folder}/a", f"{folder}/b"]
            done = subprocess.run([sys.executable, "-m", "dsi_eval.portfolio", "judge", *args], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 5, done.stderr)
        self.assertIn("criteria_not_accepted_by_owner", rows_of(json.loads(done.stdout))["one"]["missing"])

    def test_the_plan_digest_covers_the_identity(self):
        moved = [s.ARMS[0], s.arm("one", "single-model", identity=s.identity("one", prompt={"id": "p2", "digest": digest("other")}))]
        self.assertNotEqual(s.plan()["digest"], s.plan(arms=moved)["digest"])
        self.assertNotEqual(register_plan({"a": 1})["digest"], register_plan({"a": 2})["digest"])


if __name__ == "__main__":
    unittest.main()
