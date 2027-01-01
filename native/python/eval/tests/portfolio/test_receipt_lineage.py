"""Synthetic experiments with independent cases, identities and criteria."""

import functools
import json
import unittest
from functools import partial

from dsi_eval.core.canonical import digest, seal
from dsi_eval.portfolio.evaluate import evaluate
from dsi_eval.portfolio.plan import plan_problems
from dsi_eval.portfolio.receipt import receipt, receipts, verify_receipt
from dsi_eval.portfolio.successor import GROWTH, succeed
from dsi_eval.portfolio.verdict import judge

from . import support as s


@functools.cache
def experiment(name):
    register = s.register(max_age_days=7 if name == "a" else 45)
    cases = [{**c, "id": f"{name}-{c['id']}", "content_digest": digest([name, c["id"]])} for c in s.cases()]
    plan = s.plan(register=register, cases=cases, arms=[s.ARMS[0], s.arm("one", "single-model", identity=s.identity(name))])
    runs = [s.run(plan, arm["id"], lambda _: True, evidence="test-double") for arm in plan["arms"]]
    scan, development = s.clean_scan(plan)
    profile = digest([name, "registry"])
    return plan, register, runs, scan, development, profile


class Issuance(unittest.TestCase):
    def test_receipt_rejects_replaced_scan_register_and_profile(self):
        a, b = experiment("a"), experiment("b")
        plan, register, runs, scan, development, profile = a
        self.assertEqual(plan_problems(plan, register), [])
        self.assertEqual(plan_problems(b[0], b[1]), [])
        report = evaluate(plan, runs, register)
        profiles = {plan["arms"][1]["identity"]["profile"]["digest"]: profile}
        verdict = judge(plan, runs, register, ledger=s.sealed_ledger(plan), now=s.NOW, scan=scan, development_digest=development, profiles=profiles)
        original = {"profile": profile, "identity": "unverified", "scan": scan, "register": register}
        self.assertEqual(receipt(plan, report, verdict, "one", **original)["profile"], profile)
        weakened = {**register, "min_effect": 0.01}
        for replacement in ({"scan": b[3]}, {"register": b[1]}, {"register": weakened}, {"profile": b[5]}, {"identity": "verified"}):
            with self.subTest(field=tuple(replacement)), self.assertRaises(TypeError):
                receipt(plan, report, verdict, "one", **{**original, **replacement})

    def test_selected_arm_and_expiry_are_joined_after_serialization(self):
        plan, register, runs, scan, development, profile = experiment("a")
        report = evaluate(plan, runs, register)
        verdict = judge(
            plan,
            runs,
            register,
            ledger=s.sealed_ledger(plan),
            now=s.NOW,
            scan=scan,
            development_digest=development,
            profiles={plan["arms"][1]["identity"]["profile"]["digest"]: profile},
        )
        plan, report, verdict, scan, register = json.loads(json.dumps([plan, report, verdict, scan, register]))
        arguments = {"scan": scan, "register": register}
        one, control, duplicate = receipts(plan, report, verdict, ["one", "rules", "one"], **arguments)
        self.assertEqual(one, duplicate)
        self.assertEqual(one["expires_at"], "2026-06-11T00:00:00Z")
        self.assertEqual((one["task_kind"], one["specialist_role"]), ("protocol_intelligence", "protocol-specialist"))
        self.assertEqual(one["evidence"]["run"], runs[1]["digest"])
        self.assertEqual(one["comparisons"][0]["against_run"], control["evidence"]["run"])
        self.assertEqual(one["comparisons"][0]["against"], control["arm"])
        self.assertEqual(one["comparisons"][0]["against_candidate"], control["candidate"])
        self.assertEqual(one["identity"], "unverified")
        verify = partial(verify_receipt, plan=plan, report=report, verdict=verdict, arm="one", **arguments)
        self.assertTrue(verify(one))
        for changed in (
            control,
            {**one, "result": "other"},
            seal({**one, "candidate": experiment("b")[0]["arms"][1]["identity"]["weights"]["digest"]}),
            seal({**one, "expires_at": "2027-01-01T00:00:00Z"}),
            seal({**one, "evidence": {**one["evidence"], "run": control["evidence"]["run"]}}),
            seal({**one, "evidence": {**one["evidence"], "criteria": control["candidate"]}}),
            seal({**one, "profile": experiment("b")[5]}),
            seal({**one, "verdict": "go"}),
        ):
            self.assertFalse(verify(changed))
        with self.assertRaisesRegex(TypeError, "^receipt_arm$"):
            receipt(plan, report, verdict, "unknown", **arguments)
        swapped = seal({**verdict, "arms": [verdict["arms"][0], {**verdict["arms"][1], "binding": verdict["arms"][0]["binding"]}]})
        with self.assertRaisesRegex(TypeError, "^receipt_arm_lineage$"):
            receipt(plan, report, swapped, "one", **arguments)
        extended = seal({**verdict, "lineage": {**verdict["lineage"], "max_age_days": 45}})
        with self.assertRaisesRegex(TypeError, "^receipt_lineage$"):
            receipt(plan, report, extended, "one", **arguments)
        relabelled = seal({**verdict, "lineage": {**verdict["lineage"], "task_kind": "cross_chain_reasoning"}})
        with self.assertRaisesRegex(TypeError, "^receipt_lineage$"):
            receipt(plan, report, relabelled, "one", **arguments)
        old = seal({**verdict, "schema": "dsi.portfolio-verdict/1"})
        with self.assertRaisesRegex(TypeError, "^legacy_unresolved$"):
            receipt(plan, report, old, "one", **arguments)

    def test_stale_scan_future_scan_changed_content_and_other_corpus_defer(self):
        plan, register, runs, scan, development, _ = experiment("a")
        report = evaluate(plan, runs, register)
        cases = [
            (scan, "2026-06-10T00:00:00Z", "contamination_scan_stale"),
            (seal({**scan, "scanned_at": s.END}), s.NOW, "contamination_scan_time_invalid"),
            (seal({**scan, "checked": {**scan["checked"], "protected_digest": s.ONES}}), s.NOW, "contamination_scan_for_other_case_content"),
            (seal({**scan, "checked": {**scan["checked"], "corpora": [["other", s.ONES]]}}), s.NOW, "contamination_scan_for_other_corpus"),
        ]
        for checked, now, reason in cases:
            with self.subTest(reason=reason):
                verdict = judge(plan, runs, register, ledger=s.sealed_ledger(plan), now=now, scan=checked, development_digest=development)
                result = receipt(plan, report, verdict, "one", scan=checked, register=register)
                self.assertEqual((result["contamination"], result["verdict"]), ("unverified", "defer"))
                self.assertIn(reason, result["open"])

    def test_incomplete_measurement_cannot_be_a_go_even_if_almost_every_case_passes(self):
        plan, register, _, scan, development, _ = experiment("a")
        runs = [s.run(plan, "rules", lambda _: False), s.run(plan, "one", lambda _: True, change=lambda observations: observations.pop())]
        report = evaluate(plan, runs, register)
        verdict = judge(
            plan,
            runs,
            register,
            ledger=s.sealed_ledger(plan),
            now=s.NOW,
            scan=scan,
            development_digest=development,
            reproduction=s.reproduced(report),
            conduct=s.conduct(plan),
            conduct_register=s.conduct_register(),
        )
        self.assertIn("incomplete_evaluation", verdict["arms"][1]["missing"])
        self.assertEqual(verdict["arms"][1]["verdict"], "defer")

    def test_receipt_keeps_the_overlap_decision_and_hides_scan_details(self):
        plan, register, runs, scan, development, _ = experiment("a")
        report = evaluate(plan, runs, register)
        contaminated = seal({**scan, "clean": False, "findings": [{"detail": "/private/synthetic-answer.txt", "a": plan["cases"][0]["id"]}]})
        verdict = judge(plan, runs, register, ledger=s.sealed_ledger(plan), now=s.NOW, scan=contaminated, development_digest=development)
        with self.assertRaisesRegex(TypeError, "^receipt_lineage$"):
            receipt(plan, report, verdict, "one", register=register, scan=scan)
        aggregate = receipt(plan, report, verdict, "one", register=register, scan=contaminated)
        self.assertEqual((aggregate["contamination"], aggregate["verdict"]), ("overlap_found", "defer"))
        raw = json.dumps(aggregate)
        self.assertNotIn("/private/synthetic-answer.txt", raw)
        self.assertNotIn(plan["cases"][0]["id"], raw)

    def test_a_proof_for_the_exact_conducted_successor_is_rechecked(self):
        plan, register, _, _, _, profile = experiment("a")
        challenger = s.arm("next-private/path", "single-model")
        plan = s.plan(register=register, cases=plan["cases"], arms=[*plan["arms"], challenger])
        runs = [s.run(plan, arm["id"], lambda _, kind=arm["kind"]: kind != "deterministic") for arm in plan["arms"]]
        report = evaluate(plan, runs, register)
        scan, development = s.clean_scan(plan)
        conduct = s.conduct(plan)
        inputs = {
            "ledger": s.sealed_ledger(plan),
            "now": s.NOW,
            "scan": scan,
            "development_digest": development,
            "reproduction": s.reproduced(report),
            "conduct": conduct,
            "conduct_register": s.conduct_register(),
            "profiles": {challenger["identity"]["profile"]["digest"]: profile},
        }
        before = judge(plan, runs, register, **inputs)
        decision = before["arms"][2]
        subject = {
            "schema": "dsi.portfolio-identity-subject/1",
            "context": before["lineage"],
            "arm": decision["binding"],
            "decision": {key: decision[key] for key in ("verdict", "against", "missing")},
        }
        # Test-only stand-in for an evaluator-controlled proof store with one previously reviewed subject.
        proof = digest("synthetic proof reference from an independent test source")

        def verify(given):
            return proof if given == subject else None

        verdict = judge(plan, runs, register, **inputs, verifier=verify)
        args = {"register": register, "scan": scan}
        result = receipt(plan, report, verdict, challenger["id"], **args, verifier=verify)
        self.assertEqual((result["identity"], result["verdict"], result["qualified"]), ("verified", "go", False))
        self.assertEqual(result["evidence"]["conduct"], conduct[challenger["id"]]["digest"])
        self.assertEqual(result["evidence"]["identity_proof"], proof)
        self.assertEqual(result["evidence"]["run"], runs[-1]["digest"])
        self.assertTrue(verify_receipt(result, plan, report, verdict, challenger["id"], **args, verifier=verify))
        self.assertFalse(verify_receipt(result, plan, report, verdict, challenger["id"], **args))
        self.assertNotIn(challenger["id"], json.dumps(result))

        def unavailable(_):
            raise OSError("test verifier unavailable")

        for verifier in (None, lambda _: s.ONES, unavailable):
            unverified = receipt(plan, report, verdict, challenger["id"], **args, verifier=verifier)
            self.assertEqual((unverified["identity"], unverified["verdict"]), ("unverified", "defer"))
        comparison = succeed(plan, runs, register, accepted="one", candidate=challenger["id"], growth=dict.fromkeys(GROWTH, 1))
        self.assertEqual((comparison["report_digest"], comparison["verdict"]), (result["evidence"]["report"], "go"))
