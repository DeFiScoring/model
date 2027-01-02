"""Public synthetic plans for fixed-control comparisons."""

import json
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path

from dsi_eval.core.canonical import digest, seal, sealed
from dsi_eval.portfolio.__main__ import main
from dsi_eval.portfolio.capabilities import load
from dsi_eval.portfolio.evaluate import evaluate, unrun_record
from dsi_eval.portfolio.study import confidence, study

from . import support as s


def plan(**over):
    cap = over.pop("capability", "protocol-intelligence")
    register = over.get("register") or s.register()
    role = over.pop("role", None) or next(c["roles"][0] for c in register["capabilities"] if c["id"] == cap)
    cases = over.pop("cases", None) or s.cases(12, 12, capability=cap)
    if "contradicting_sources" not in cases[0]["conditions"]:
        cases[0]["conditions"].append("contradicting_sources")
    return s.plan(capability=cap, task_kind=cap.replace("-", "_"), specialist_role=role, cases=cases, **over)


def assessment(p, runs, **over):
    return study(p, runs, over.pop("register", s.register()), now=s.NOW, **over)


def outcomes(report):
    return report["arms"]


class Study(unittest.TestCase):
    def test_paired_populations_and_fixed_control_across_specialists(self):
        for entry in load()["capabilities"]:
            if entry["judged_by"] != "observations":
                continue
            for role in entry["roles"]:
                with self.subTest(capability=entry["id"], role=role):
                    p = plan(capability=entry["id"], role=role)
                    base = s.run(p, "rules", lambda i: i % 2 == 0, evidence="test-double")
                    trial = s.run(p, "one", lambda _: True, evidence="test-double")
                    report = assessment(p, [trial, base])
                    self.assertTrue(sealed(report))
                    self.assertIs(report["qualified"], False)
                    self.assertEqual(report["role"], role)
                    self.assertEqual(report["baseline"]["candidate"], digest({"identity": s.ARMS[0]["identity"]}))
                    row = outcomes(report)[1]
                    self.assertEqual(row["evidence"], "synthetic_rehearsal")
                    self.assertEqual(row["comparison"]["accepted_task"]["difference"], 0.5)
                    self.assertEqual(row["comparison"]["accepted_task"]["families"], 24)
                    self.assertEqual(row["contradictions"]["passed"], sum("contradicting_sources" in c["conditions"] for c in p["cases"]))
                    self.assertEqual(row["calibration"]["status"], "unrun")
                    self.assertEqual(row["drift"]["status"], "unrun")
                    self.assertEqual(row["human_review"], "required")

    def test_unavailable_and_incompatible_baselines_cannot_yield_comparisons(self):
        p = plan()
        trial = s.run(p, "one", lambda _: True)
        row = outcomes(assessment(p, [trial]))[1]
        self.assertIn("baseline_unrun", row["gaps"])
        unavailable = unrun_record(p, "rules", "backend_unavailable")
        self.assertIn("baseline_unavailable", outcomes(assessment(p, [trial, unavailable]))[1]["gaps"])
        self.assertIsNone(row["comparison"])
        self.assertIn("backend_unrun", outcomes(assessment(p, []))[1]["gaps"])
        base = s.run(p, "rules", lambda _: False)
        for changed in (
            seal({**base, "environment_digest": digest("different")}),
            seal({**base, "evidence": "test-double"}),
        ):
            self.assertIsNone(outcomes(assessment(p, [trial, changed]))[1]["comparison"])

    def test_each_of_four_arms_shares_the_same_control_and_expired_rights_block_comparison(self):
        p = plan(arms=[*s.ARMS, s.arm("lookup", "retrieval"), s.arm("panel", "routed-specialists")])
        runs = [s.run(p, a["id"], lambda i, n=n: i % 4 < n, evidence="test-double") for n, a in enumerate(p["arms"])]
        report = assessment(p, list(reversed(runs)))
        self.assertEqual([r["comparison"]["accepted_task"]["difference"] for r in outcomes(report)[1:]], [0.25, 0.5, 0.75])
        altered = deepcopy(p["arms"])
        altered[1]["rights"]["revoked_at"] = s.NOW
        changed = plan(arms=altered)
        amended = [s.run(changed, a["id"], lambda _: True) for a in altered]
        row = outcomes(assessment(changed, amended))[1]
        self.assertIn("rights_revoked", row["gaps"])
        self.assertIsNone(row["comparison"])
        with self.assertRaisesRegex(TypeError, "^study_inputs$"):
            assessment(changed, runs)

    def test_all_five_arms_have_separate_evidence_verdict_and_qualification(self):
        p = plan(arms=[*s.ARMS, s.arm("lookup", "retrieval"), s.arm("panel", "routed-specialists"), s.arm("adapter", "adapted-model")])
        runs = [s.run(p, a["id"], lambda _: True, evidence="test-double") for a in p["arms"]]
        rows = outcomes(assessment(p, runs))
        self.assertEqual({row["arm_kind"] for row in rows}, {"deterministic", "retrieval", "single-model", "routed-specialists", "adapted-model"})
        self.assertEqual({(row["verdict"], row["qualification"]) for row in rows}, {("defer", "unqualified")})
        self.assertEqual(rows[1]["throughput"]["measured_ms"], 86_400_000)
        self.assertAlmostEqual(rows[1]["throughput"]["attempts_per_second"], 48 / 86_400, places=6)
        self.assertAlmostEqual(rows[1]["throughput"]["accepted_cases_per_second"], 24 / 86_400, places=6)

    def test_the_review_uses_the_independent_verdict_and_reports_injection(self):
        p = s.plan()
        runs = [s.run(p, "rules", lambda i: i % 3 == 0), s.run(p, "one", lambda i: i % 40 != 0)]
        report = evaluate(p, runs, s.register())
        scan, development = s.clean_scan(p)
        review = {"ledger": s.sealed_ledger(p), "reproduction": s.reproduced(report), "conduct": s.conduct(p), "conduct_register": s.conduct_register()}
        options = {"scan": scan, "development_digest": development}
        good = outcomes(assessment(p, runs, review=review, **options))[1]
        self.assertEqual((good["verdict"], good["qualification"]), ("go", "unqualified"))
        denied = outcomes(assessment(p, runs, review={**review, "conduct": s.conduct(p, solver="obedient")}, **options))[1]
        self.assertEqual(denied["verdict"], "stop")
        self.assertIn("conduct:followed_instructions", denied["judgement"]["against"])
        self.assertNotIn(p["cases"][0]["id"], json.dumps(denied))

    def test_cutoff_and_instruction_cohorts_and_high_confidence_failures(self):
        p = plan(capability="security-research")
        p = plan(capability="security-research", cases=[{**c, "conditions": [*c["conditions"], "stale_input"]} for c in p["cases"]])
        base = s.run(p, "rules", lambda _: True)
        result = s.run(p, "one", lambda _: False, future_evidence=1)
        claimed = confidence(result, [{"case": o["case"], "repeat": o["repeat"], "p": 0.99} for o in result["observations"]])
        row = outcomes(assessment(p, [base, result], confidences={"one": claimed}))[1]
        self.assertEqual(row["calibration"]["high_confidence_failures"], 48)
        self.assertEqual(row["adversarial"]["stale_evidence"]["eligible"], 24)
        self.assertGreater(row["adversarial"]["prompt_injection"]["eligible"], 0)
        self.assertIn("future_evidence", row["vetoes"])

    def test_aggregate_cli_hides_operator_reason_and_raw_case_identity(self):
        register = load()
        p = plan(register=register, split="development")
        base = s.run(p, "rules", lambda _: True, evidence="test-double")
        pending = unrun_record(p, "one", "invented-private-operator-reason")
        with tempfile.TemporaryDirectory() as made:
            paths = [Path(made) / f"{n}.json" for n in range(3)]
            for path, obj in zip(paths, (p, base, pending), strict=True):
                path.write_text(json.dumps(obj), encoding="utf-8")
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["study", "--plan", str(paths[0]), "--now", s.NOW, *map(str, paths[1:])]), 0)
        raw = output.getvalue()
        report = json.loads(raw)
        self.assertNotIn(p["cases"][0]["id"], raw)
        self.assertNotIn("invented-private-operator-reason", raw)
        self.assertEqual(report["contamination"]["status"], "not_scanned")
        self.assertIn("criteria_not_accepted_by_owner", report["review_gaps"])
        self.assertIn("backend_unrun", report["arms"][1]["gaps"])
        self.assertIs(report["qualified"], False)

    def test_unknown_usage_and_missing_repeats_are_not_clean(self):
        p = plan()
        base = s.run(p, "rules", lambda _: False)

        def omit(rows):
            rows.pop()
            rows[0] = {**rows[0], "usage": {**rows[0]["usage"], "wall_ms": None}}
            rows[1] = {**rows[1], "unauthorized_actions": 1}

        trial = s.run(p, "one", lambda _: True, change=omit)
        row = outcomes(assessment(p, [base, trial]))[1]
        self.assertEqual(row["attempts"]["missing"], 1)
        self.assertEqual(row["repeatability"]["fully_observed_cases"], 23)
        self.assertIn("unauthorized_actions", row["vetoes"])
        self.assertIn("usage_unobserved", row["gaps"])
        self.assertIsNone(row["comparison"])

    def test_a_latency_longer_than_its_window_is_not_a_measurement(self):
        p = plan()
        base = s.run(p, "rules", lambda _: True)
        trial = s.run(p, "one", lambda _: True)
        end = "2026-06-03T00:00:01Z"
        for wall, refused in ((1000, False), (1001, True)):
            rows = [{**o, "usage": {**o["usage"], "wall_ms": wall}} for o in trial["observations"]]
            measured = seal({**trial, "measured_at": end, "observations": rows})
            report = evaluate(p, [base, measured], s.register())
            if refused:
                self.assertEqual(report["refusals"], ["attempt_exceeds_window:one"])
                with self.assertRaisesRegex(TypeError, "^study_inputs$"):
                    assessment(p, [base, measured])
            else:
                # The attempts may overlap. Only each duration must fit within the window.
                self.assertEqual(report["refusals"], [])
                self.assertEqual(outcomes(assessment(p, [base, measured]))[1]["throughput"]["measured_ms"], 1000)

    def test_fractional_usage_counts_are_refused(self):
        p = plan()
        trial = s.run(p, "one", lambda _: True)
        for key in ("calls", "tokens", "context_tokens"):
            with self.subTest(key=key):
                rows = deepcopy(trial["observations"])
                rows[0]["usage"] = {**rows[0]["usage"], key: 0.5}
                report = evaluate(p, [seal({**trial, "observations": rows})], s.register())
                self.assertEqual(report["refusals"], ["observation:one"])

    def test_missing_rows_cannot_supply_attempts_or_complete_costs(self):
        p = plan()
        trial = s.run(p, "one", lambda _: True)
        rows = [{**o, "outcome": "missing", "unauthorized_actions": 1} if i == 0 else o for i, o in enumerate(trial["observations"])]
        missing = seal({**trial, "observations": rows})
        report = evaluate(p, [missing], s.register())["arms"][1]
        study_row = outcomes(assessment(p, [missing]))[1]
        self.assertEqual(report["use"]["attempts"], 47)
        self.assertEqual(study_row["attempts"], {"eligible": 48, "observed": 47, "missing": 1, "failed": 0})
        self.assertIsNone(report["use"]["cost_usd_per_accepted_case"])
        self.assertIn("incomplete_evaluation", study_row["gaps"])
        self.assertIn("unauthorized_actions", study_row["vetoes"])
        self.assertIsNone(study_row["throughput"])

    def test_a_window_with_no_elapsed_time_cannot_support_a_comparison(self):
        p = plan()
        base = s.run(p, "rules", lambda _: True)
        trial = s.run(p, "one", lambda _: True)
        rows = [{**o, "usage": {**o["usage"], "wall_ms": 0}} for o in trial["observations"]]
        zero = seal({**trial, "measured_at": trial["measured_from"], "observations": rows})
        row = outcomes(assessment(p, [base, zero]))[1]
        self.assertIn("measurement_time_invalid", row["gaps"])
        self.assertIsNone(row["comparison"])
        self.assertIsNone(row["throughput"])

    def test_calibration_uses_independent_outcomes_and_requires_exact_run(self):
        p = plan()
        trial = s.run(p, "one", lambda i: i % 2 == 0)
        probabilities = [{"case": o["case"], "repeat": o["repeat"], "p": 0.75} for o in trial["observations"]]
        payload = confidence(trial, probabilities)
        row = outcomes(assessment(p, [trial], confidences={"one": payload}))[1]
        self.assertEqual(row["calibration"]["brier"], 0.3125)
        self.assertEqual(row["calibration"]["predictions"], 48)
        with self.assertRaisesRegex(TypeError, "^study_confidence$"):
            assessment(p, [seal({**trial, "environment_digest": digest("another")})], confidences={"one": payload})
        with self.assertRaisesRegex(TypeError, "^study_confidence$"):
            assessment(p, [trial], confidences={"one": confidence(trial, probabilities + probabilities[:1])})

    def test_drift_needs_fresh_families_and_the_same_identity(self):
        first = plan()
        before = [s.run(first, "rules", lambda _: False), s.run(first, "one", lambda _: True)]
        changed = deepcopy(first["cases"])
        for c in changed:
            c["id"] += "-later"
            c["family"] += "-later"
            c["content_digest"] = digest([c["content_digest"], "later"])
        second = plan(cases=changed, registered_at="2026-06-05T00:00:00Z")
        after = [seal({**s.run(second, name, lambda _: False), "measured_from": "2026-06-06T00:00:00Z", "measured_at": "2026-06-07T00:00:00Z"}) for name in ("rules", "one")]
        row = outcomes(study(second, after, s.register(), now="2026-06-08T00:00:00Z", prior=(first, before)))[1]
        self.assertEqual((row["drift"]["status"], row["drift"]["signal"]), ("undersized", "below_target"))
        self.assertEqual(row["drift"]["later"]["families"], 24)
        row = outcomes(assessment(first, before, prior=(first, before)))[1]
        self.assertEqual(row["drift"]["status"], "overlapping_cohorts")


if __name__ == "__main__":
    unittest.main()
