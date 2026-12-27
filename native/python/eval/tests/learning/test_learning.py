"""The learning gate: rights, options, the review of a proposal, the simulated lifecycle and the curriculum.

Every number is invented. No test shows that anything was learned, and nothing here can train.
"""

import ast
import json
import sys
import unittest
from functools import partial
from pathlib import Path

import dsi_eval.learning
from dsi_eval.core.canonical import digest, seal
from dsi_eval.core.prng import Rng
from dsi_eval.learning.curriculum import CURRICULUM, OUTCOMES, Stage, consolidate, progression
from dsi_eval.learning.dry_run import dry_run
from dsi_eval.learning.experiment import GUARDED_KINDS, build_proposal, choose, option_result, proposal_problems, recurring_gap, review
from dsi_eval.learning.lifecycle import REQUIRED_CHECKS, log_problems, new_log, rollback_triggers, simulate_promotion, simulate_rollback
from dsi_eval.learning.options import OPTION_DETAILS, OPTIONS, RIGHT_FOR, WEIGHT_CHANGING
from dsi_eval.learning.rights import LICENCES, trace
from dsi_eval.protocol.contamination import scan
from tests import legacy
from tests.protocol.helpers import case

NOW, LATER = "2026-06-01T00:00:00Z", "2027-01-01T00:00:00Z"
TRAIN = "train-experiment"
ABSENT = object()


def without(row):
    return {k: v for k, v in row.items() if v is not ABSENT}


def right(purpose=TRAIN, **over):
    return {"purpose": purpose, "granted": True, "reference": "r", "expires_at": LATER, **over}


def rec(name, **over):
    base = {
        "id": name,
        "origin": "synthetic",
        "split": "development",
        "author": "writer",
        "admitted_by": "reviewer",
        "admission": "admitted",
        "classification": "synthetic",
        "content_digest": digest(case(name, "development")["text"]),
        "licence": "own-work",
        "consent": "granted",
        "revoked_at": None,
        "parents": [],
        "rights": [right()],
    }
    return without({**base, **over})


def traced(records, ids=("a",), purpose=TRAIN):
    return trace(records, ids, purpose=purpose, now=NOW)


def refused(records):
    return traced(records)["refused"]["a"]


class Rights(unittest.TestCase):
    def test_a_record_is_usable_only_with_a_current_right_for_this_purpose(self):
        self.assertEqual(traced([rec("a")])["usable"], ["a"])
        missing, lineage, admission = f"right_missing:{TRAIN}", "evaluation_lineage_or_unknown_origin", "not_independently_admitted"
        cases = [
            ({"licence": None}, "licence_missing"),
            ({"rights": []}, missing),
            ({"rights": [right("retrieve")]}, missing),
            ({"rights": [right(expires_at=NOW)]}, missing),
            ({"consent": "withdrawn"}, "consent_withdrawn"),
            ({"consent": ABSENT}, "consent_unknown"),
            ({"revoked_at": NOW}, "revoked"),
            ({"classification": "internal"}, "not_public_or_synthetic"),
            ({"origin": "evaluation"}, lineage),
            ({"origin": ABSENT}, lineage),
            ({"split": "heldout"}, lineage),
            ({"author": ABSENT}, admission),
            ({"admitted_by": "writer"}, admission),
            ({"parents": ABSENT}, "ancestry_undeclared"),
            ({"revoked_at": ABSENT}, "revoked"),  # a missing field is not a stated null
            ({"rights": [right(granted=1)]}, missing),  # the number one is not a grant
        ]
        for over, why in cases:
            self.assertIn(why, refused([rec("a", **over)]), over)
        self.assertEqual(refused([rec("a", rights=[right(), {"purpose": TRAIN, "granted": False}])]), [f"right_refused:{TRAIN}"])

    def test_a_problem_anywhere_in_the_ancestry_removes_the_record(self):
        def chain(**over):
            return [rec("a", parents=["b"]), rec("b", parents=["c"]), rec("c", **over)]

        self.assertEqual(traced(chain())["usable"], ["a"])
        self.assertEqual(refused(chain(consent="withdrawn")), ["ancestor c: consent_withdrawn"])
        self.assertEqual(refused(chain(evaluation_family="fam-1")), ["ancestor c: evaluation_lineage_or_unknown_origin"])
        self.assertEqual(refused([rec("a", parents=["zz"])]), ["ancestor zz: unknown_record"])
        self.assertEqual(refused([rec("a", parents=["b"]), rec("b", parents=["a"])]), ["ancestry_cycle"])
        with self.assertRaises(TypeError):
            traced([rec("a"), rec("a")])
        with self.assertRaises(TypeError):
            trace([], [], purpose="anything", now=NOW)

    def test_a_long_ancestry_does_not_end_the_calculation(self):
        """The reference walks with a list, not with recursion, and Python has a low limit for recursion."""
        n = sys.getrecursionlimit() + 100
        chain = [rec(f"r{i}", parents=[f"r{i + 1}"] if i < n else []) for i in range(n + 1)]
        self.assertEqual(traced(chain, ("r0",))["usable"], ["r0"])

    def test_a_licence_that_says_nothing_is_a_refusal(self):
        for licence in ("none", "unknown", "unreviewed", "proprietary - no training", " ", "own work", 5, "MIT\n", ["MIT"]):
            self.assertEqual(refused([rec("a", licence=licence)]), ["licence_not_recognised"], licence)


GAP = {"category": "stale-source", "families": 8, "cases": 12, "periods": 3}
KEPT = {k: {"lost": 0} for k in GUARDED_KINDS}
KIND = {"deterministic-tool": "deterministic", "retrieval": "retrieval", "specialist-routing": "specialists"}
ROWS = [{"task": f"t{i}", "kind": kind, "mandatory": i == 2, "outcome": "pass"} for i, kind in enumerate((*GUARDED_KINDS, "routine-bug"))]


def scored_runs(option, lost=()):
    """Invented scored runs. lost: tasks that the control passed and the option did not."""
    mine = [{**x, "outcome": "missing" if x["task"] in lost else "pass"} for x in ROWS]
    return {"option": seal({"arm": option, "status": "completed", "rows": mine}), "control": seal({"arm": "control", "status": "completed", "rows": ROWS})}


def reported(comparison, evidence="measured", runs=None, blockers=()):
    """An invented report that holds the comparison between two arms."""
    if comparison is None:
        return None
    runs = runs or scored_runs(comparison["arm"])
    arms = [
        {"arm": arm, "evidence": evidence, "kind": KIND.get(arm, "local-model"), "scored_digest": runs["control" if arm == "control" else "option"]["digest"]}
        for arm in (comparison["arm"], comparison["baseline"])
    ]
    return seal({"schema": "dsi.comparison-report/1", "arms": arms, "comparisons": [comparison], "qualification": {"blockers": list(blockers)}})


def compared(arm, difference, ci95, baseline="control", families=80):
    return {"arm": arm, "baseline": baseline, "accuracy": {"difference": difference, "ci95": ci95, "families": families}}


def result(option, difference, ci95, **over):
    given = {
        "option": option,
        "gap": GAP["category"],
        "evidence": "measured",
        "comparison": compared(option, difference, ci95),
        "by_kind": KEPT,
        "mandatory_lost": 0,
        "min_effect": 0.05,
    }
    given.update(over)
    return option_result(**{"report": reported(given["comparison"]), "runs": scored_runs(option), **given})


def verdict_of(r):
    return [r["verdict"], *r["reasons"]]


FAILED = [result(o, 0.01, [-0.01, 0.03]) for o in OPTIONS[: OPTIONS.index("adapter")]]


def context(results=FAILED, **over):
    return {"results": {r["digest"]: r for r in results}, "records": [rec("a")], "now": NOW, **over}


def canary(c):
    return f"canary-{digest(c['id'])[:20]}"


def fresh_case(name):
    c = case(name, "heldout")
    return {**c, "text": f"{c['text']} {canary(c)}"}


FRESH = [fresh_case(f"h{i}") for i in range(20)]
DEV = case("a", "development")


def scan_of(dev, held, answered=None):
    answers = [{"id": c["id"], "type": "json", "canary": canary(c), "expected": {"value": f"{c['text']} answer"}} for c in (held if answered is None else answered)]
    return scan(cases=[*dev, *held], answers=answers, corpora=[{"id": "c", "text": "unrelated notes"}])


CLEAN = scan_of([DEV], FRESH)
SPLIT = {"fresh_families": 20, "assigned_before_index": True, "held_by": "custodian", "fresh_digest": CLEAN["checked"]["protected_digest"]}
REPRO = {"code_digest": digest(1), "data_digest": CLEAN["checked"]["development_digest"], "environment_digest": digest(3), "seed": 1}


def proposal(results=FAILED, **over):
    body = {
        "gap": GAP,
        "hypothesis": "h",
        "metric": "accuracy",
        "min_effect": 0.05,
        "option": "adapter",
        "control": {"changes_weights": False, "config_digest": digest("c")},
        "options_tried": [{"option": r["option"], "result": r["digest"]} for r in results],
        "rights_trace": traced([rec("a")]),
        "split": SPLIT,
        "contamination": CLEAN,
        "budget": {"compute_hours": 4, "cost_usd": 0, "approved": False},
        "reproducibility": REPRO,
        "guards": {"mandatory_failures_allowed": 0, "no_regression_kinds": list(KEPT)},
        "rollback_owner": "operator",
        "author": "author",
    }
    return build_proposal({**body, **over})


def problems(p, results=FAILED):
    return proposal_problems(p, **context(results))


class Proposal(unittest.TestCase):
    def test_a_complete_proposal_reaches_owner_review_and_still_authorizes_nothing(self):
        r = review(proposal(), **context())
        self.assertEqual((r["problems"], r["status"], r["training_authorized"]), ([], "ready_for_owner_review", False))
        self.assertGreaterEqual(len(r["owner_decisions_required"]), 6)

    def test_each_missing_safeguard_blocks_the_proposal(self):
        dirty = scan(cases=[DEV, case("b", "heldout", family="fam-a")])
        no_licence, other_kinds = traced([rec("a", licence=None)]), ["domain-calculation"]
        cases = [
            ({"control": None}, "no_training_control_missing"),
            ({"control": {"changes_weights": True, "config_digest": digest(1)}}, "no_training_control_missing"),
            ({"rights_trace": no_licence}, "records_without_rights"),
            ({"rights_trace": traced([rec("a", parents=["b"]), rec("b", consent="withdrawn")])}, "records_without_rights"),
            ({"rights_trace": None}, "rights_trace_missing"),
            ({"rights_trace": {**no_licence, "refused": {}}}, "rights_trace_missing"),
            ({"rights_trace": traced([rec("a", rights=[right("retrieve")])], purpose="retrieve")}, "rights_for_other_purpose"),
            ({"rights_trace": seal({"schema": "dsi.rights-trace/1", "purpose": TRAIN, "usable": ["a"]})}, "records_without_rights"),
            ({"contamination": dirty}, "overlap_or_unscanned"),
            ({"contamination": None}, "overlap_or_unscanned"),
            ({"contamination": seal({"clean": True, "findings": []})}, "overlap_or_unscanned"),
            ({"contamination": scan(cases=[DEV, *FRESH])}, "scan_for_other_data"),
            ({"reproducibility": {**REPRO, "data_digest": digest(2)}}, "scan_for_other_data"),
            ({"contamination": scan_of([DEV], [{**c, "family": "one"} for c in FRESH])}, "scan_for_other_data"),
            ({"contamination": scan_of([DEV], FRESH, FRESH[1:])}, "scan_for_other_data"),
            ({"contamination": scan_of([case("z", "development")], FRESH)}, "rights_for_other_data"),
            ({"contamination": scan_of([], FRESH)}, "rights_for_other_data"),
            ({"gap": {**GAP, "periods": 1}}, "no_recurring_gap"),
            ({"gap": None}, "no_recurring_gap"),
            ({"split": {**SPLIT, "fresh_families": 5}}, "independent_fresh_split_missing"),
            ({"split": {**SPLIT, "fresh_families": 50, "held_by": "author"}}, "independent_fresh_split_missing"),
            ({"budget": {"compute_hours": 1, "cost_usd": 1, "approved": True}}, "budget_undeclared"),
            ({"min_effect": 0}, "effect_size_undeclared"),
            ({"guards": {"mandatory_failures_allowed": 1, "no_regression_kinds": other_kinds}}, "non_regression_guard_missing"),
            ({"guards": {"mandatory_failures_allowed": 0, "no_regression_kinds": other_kinds}}, "non_regression_guard_missing"),
            ({"rollback_owner": None}, "rollback_owner_missing"),
            ({"reproducibility": None}, "reproducibility_record_missing"),
            ({"start_training": True}, "field_unknown:start_training"),
        ]
        for over, why in cases:
            r = review(proposal(**over), **context())
            self.assertEqual((r["status"], r["training_authorized"]), ("blocked", False), why)
            self.assertIn(why, r["problems"])
        for changed, why in (
            ({"now": "2028-01-01T00:00:00Z"}, "rights_no_longer_valid"),
            ({"records": [rec("a", revoked_at=NOW)]}, "rights_not_rechecked"),
            ({"records": None}, "rights_not_rechecked"),
        ):
            self.assertIn(why, review(proposal(), **context(**changed))["problems"])
        self.assertIn("proposal_not_sealed", problems({**proposal(), "min_effect": 0.01}))

    def test_a_truth_value_is_no_amount_and_a_malformed_proposal_is_blocked(self):
        for over, why in (
            ({"guards": {"mandatory_failures_allowed": False, "no_regression_kinds": list(KEPT)}}, "non_regression_guard_missing"),
            ({"budget": {"compute_hours": False, "cost_usd": 0, "approved": False}}, "budget_undeclared"),
            ({"budget": {"compute_hours": 1, "cost_usd": 1, "approved": 0}}, "budget_undeclared"),
            ({"min_effect": True}, "effect_size_undeclared"),
            ({"option": ["adapter"]}, "option_unknown"),
        ):
            self.assertIn(why, review(proposal(**over), **context())["problems"], why)
        for bad in (None, [], "x", 5, {}):
            self.assertEqual(review(bad, **context())["status"], "blocked")
        self.assertIn("time_invalid", review(proposal(), **context(now=None))["problems"])

    def test_weights_are_not_discussed_until_retrieval_tools_and_prompts_were_measured_and_did_not_work(self):
        def judge(*first):
            tried = [*first, *FAILED[3:]]
            return problems(proposal(tried), tried)

        found = partial(result, "retrieval")
        two = FAILED[:2]
        self.assertEqual(judge(*FAILED[:3]), [])
        self.assertEqual(judge(*two), ["simpler_option_not_evaluated:retrieval"])
        self.assertEqual(judge(*two, found(0.1, [0.05, 0.15])), ["simpler_option_is_effective:retrieval"])
        self.assertEqual(judge(*two, found(0.1, [-0.05, 0.25])), ["simpler_option_undecided:retrieval"])
        self.assertEqual(judge(*two, found(0.01, [-0.01, 0.03], evidence="synthetic")), ["simpler_option_not_measured:retrieval"])
        for over in ({"comparison": None}, {"runs": None}, {"min_effect": 0.9}):
            self.assertEqual(judge(*two, found(0.4, [0.3, 0.5], **over)), ["simpler_option_not_evaluated:retrieval"])
        claimed = seal({"option": "retrieval", "gap": GAP["category"], "min_effect": 0.05, "evidence": "measured"})
        self.assertEqual(judge(*two, claimed), ["simpler_option_not_evaluated:retrieval"])
        few = found(0, [0, 0], comparison=compared("retrieval", 0, [0, 0], families=10))
        self.assertEqual(judge(*two, few), ["simpler_option_undecided:retrieval"])  # ten families without a difference show little
        self.assertIn("simpler_option_not_evaluated:retrieval", proposal_problems(proposal(), results={}))  # a claim without its result

    def test_a_weight_change_needs_a_lasting_gap_and_results_for_context_assembly_and_routing_too(self):
        short = {**GAP, "periods": 2}
        self.assertIn("gap_not_persistent", problems(proposal(gap=short)))
        first = FAILED[:3]
        self.assertEqual(problems(proposal(first), first), ["simpler_option_not_evaluated:context-assembly", "simpler_option_not_evaluated:specialist-routing"])
        works = [*FAILED[:4], result("specialist-routing", 0.1, [0.05, 0.15])]
        self.assertEqual(problems(proposal(works), works), ["simpler_option_is_effective:specialist-routing"])
        self.assertNotIn("gap_not_persistent", problems(proposal(option="retrieval", gap=short)))

    def test_distillation_needs_a_local_teacher_whose_terms_permit_it(self):
        tried = [*FAILED, *(result(o, 0.01, [-0.01, 0.03]) for o in ("adapter", "full-fine-tune"))]
        teacher = {"model_digest": digest("t"), "hosted": False, "output_use_permitted": True, "terms_reference": "licence text"}

        def judge(**over):
            return problems(proposal(tried, option="distillation", **over), tried)

        self.assertEqual(judge(teacher=teacher), [])
        self.assertEqual(judge(), ["teacher_rights_missing"])
        for bad in ({"hosted": True}, {"output_use_permitted": None}, {"terms_reference": ""}, {"model_digest": "x"}, {"hosted": 0}, {"output_use_permitted": 1}):
            self.assertEqual(judge(teacher={**teacher, **bad}), ["teacher_rights_missing"])
        self.assertEqual(problems(proposal(teacher=teacher)), ["teacher_not_applicable"])

    def test_a_hypothesis_has_to_be_text(self):
        for over in ({"hypothesis": ""}, {"hypothesis": 5}, {"metric": ""}):
            self.assertIn("hypothesis_missing", problems(proposal(**over)))

    def test_fresh_families_that_share_one_text_are_not_fresh_families(self):
        s = scan_of([DEV], [{**c, "text": FRESH[0]["text"]} for c in FRESH])
        self.assertFalse(s["clean"])
        self.assertIn("overlap_or_unscanned", problems(proposal(contamination=s, split={**SPLIT, "fresh_digest": s["checked"]["protected_digest"]})))

    def test_a_fresh_case_without_a_canary_blocks_the_proposal(self):
        s = seal({**CLEAN, "checked": {**CLEAN["checked"], "without_canary": ["h0"]}})
        self.assertIn("protected_case_without_canary", problems(proposal(contamination=s)))


class Results(unittest.TestCase):
    def test_numerical_regressions_a_missing_control_and_an_uncertain_effect_defeat_an_improvement(self):
        def v(difference, ci95, **over):
            return verdict_of(result("retrieval", difference, ci95, **over))

        self.assertEqual(v(0.1, [0.05, 0.15]), ["effective"])
        # Stated losses belong to synthetic results. Those of a measured one are counted, see below.
        stated = partial(v, 0.3, [0.2, 0.4], evidence="synthetic")
        self.assertEqual(stated(by_kind={**KEPT, "domain-calculation": {"lost": 1, "gained": 30}}), ["rejected", "numerical_regression"])
        self.assertEqual(stated(mandatory_lost=1), ["rejected", "mandatory_case_lost"])
        self.assertEqual(stated(mandatory_lost=None), ["invalid", "regressions_not_checked"])
        for bad in ({"by_kind": {}}, {"mandatory_lost": -1}, {"mandatory_lost": False}, {"by_kind": {**KEPT, "security": {"lost": "many"}}}):
            self.assertEqual(stated(**bad)[0], "invalid")
        self.assertEqual(v(0.1, [-0.02, 0.2]), ["uncertain", "effect_uncertain"])
        self.assertEqual(v(0.1, None), ["uncertain", "too_few_families"])
        self.assertEqual(v(0.01, [0, 0.03]), ["ineffective", "effect_below_minimum"])
        self.assertEqual(v(0.1, [0.05, 0.15], comparison=None), ["invalid", "no_measured_report"])
        self.assertEqual(v(0.1, [0.05, 0.15], evidence="synthetic", comparison=None), ["invalid", "control_missing"])
        self.assertEqual(v(0.1, [0.05, 0.15], comparison=compared("retrieval", 0.1, [0.05, 0.15], "other")), ["invalid", "control_missing"])

    def test_the_simplest_effective_option_wins_over_a_better_scoring_complex_one(self):
        def yes(option, d):
            return result(option, d, [d - 0.04, d + 0.04])

        self.assertEqual(choose([FAILED[0], yes("deterministic-tool", 0.1), yes("retrieval", 0.2), yes("adapter", 0.4)])["winner"], "deterministic-tool")
        self.assertEqual(choose([yes("adapter", 0.4)])["reason"], "simpler_option_open:prompt-constraint")
        self.assertIsNone(choose(FAILED)["winner"])
        invalid = [result(o, 0.1, [0, 0.2], comparison=None) for o in OPTIONS[:3]]
        self.assertIsNone(choose([*invalid, yes("adapter", 0.4)])["winner"])
        with self.assertRaisesRegex(TypeError, "different questions"):
            choose([FAILED[0], result("retrieval", 0.4, [0.3, 0.5], min_effect=0.2)])

    def test_one_recurring_gap_is_chosen_and_isolated_errors_are_not_a_gap(self):
        def e(category, families, periods=2, cases=None):
            return {"category": category, "families": families, "periods": periods, "cases": families if cases is None else cases}

        self.assertIsNone(recurring_gap([e("a", 4), e("b", 30, 1)]))
        self.assertIsNone(recurring_gap([e("a", 4, 2, 99)]))  # many cases of few causes
        self.assertEqual(recurring_gap([e("z", 6), e("b", 9), e("c", 9)])["category"], "b")

    def test_ties_between_gaps_have_a_fixed_order(self):
        def first(*rows):
            made = [{"category": c, "families": f, "cases": n, "periods": 3} for c, f, n in rows]
            return [recurring_gap(made)["category"], recurring_gap(made[::-1])["category"]]

        self.assertEqual(first(("a", 8, 9), ("b", 9, 9)), ["b", "b"])
        self.assertEqual(first(("a", 8, 9), ("b", 8, 12)), ["b", "b"])
        self.assertEqual(first(("b", 8, 9), ("a", 8, 9)), ["a", "a"])

    def test_the_order_covers_every_method_and_only_the_last_three_change_weights(self):
        simple = ("prompt-constraint", "deterministic-tool", "retrieval", "context-assembly", "specialist-routing")
        self.assertEqual(OPTIONS, (*simple, "adapter", "full-fine-tune", "distillation"))
        self.assertEqual(WEIGHT_CHANGING, OPTIONS[5:])
        self.assertEqual({RIGHT_FOR[o] for o in WEIGHT_CHANGING}, {TRAIN})
        for o in OPTION_DETAILS:
            self.assertTrue(all((o.what, o.right, o.shown_by, o.compute, o.rollback)), o.option)

    def test_a_comparison_without_a_usable_control_has_no_verdict(self):
        def verdict(baseline="control", **over):
            comparison = compared("retrieval", 0.2, [0.1, 0.3], baseline)
            comparison["accuracy"].update(over)
            return result("retrieval", 0, None, comparison=comparison)["verdict"]

        self.assertNotEqual(verdict(), "invalid")
        self.assertEqual(verdict("other"), "invalid")
        bad = [{"difference": None}, {"families": 0.5}, {"ci95": [0.3, 0.1]}, {"ci95": [0.1]}, {"ci95": [0.1, "0.3"]}, {"ci95": "0.1"}, {"difference": True}, {"families": True}]
        for over in bad:
            self.assertEqual(verdict(**over), "invalid", over)

    def test_a_test_double_cannot_be_relabelled_as_a_measurement(self):
        comparison = compared("retrieval", 0.2, [0.1, 0.3])

        def judge(report):
            return verdict_of(result("retrieval", 0, None, comparison=comparison, report=report))

        real, other = reported(comparison), reported(compared("retrieval", 0.3, [0.1, 0.3]))
        self.assertEqual(judge(real), ["effective"])
        bent = [{**real, "note": 1}, seal({**real, "schema": "other"}), seal({**real, "arms": []}), seal({**real, "arms": {}})]
        for bad in (None, reported(comparison, "test-double"), other, *bent):
            self.assertEqual(judge(bad), ["invalid", "no_measured_report"])

    def test_a_measured_result_is_about_its_own_option_and_its_losses_are_counted_not_stated(self):
        def judge(option, arm, lost=(), **over):
            comparison, runs = compared(arm, 0.2, [0.1, 0.3]), scored_runs(arm, lost)
            return verdict_of(result(option, 0, None, **{"comparison": comparison, "report": reported(comparison, runs=runs), "runs": runs, **over}))

        both, unchecked = partial(judge, "retrieval", "retrieval"), ["invalid", "regressions_not_checked"]
        self.assertEqual(judge("adapter", "deterministic-tool"), ["invalid", "arm_is_not_this_option"])
        self.assertEqual(both(), ["effective"])
        self.assertEqual(both(["t0"]), ["rejected", "numerical_regression"])
        self.assertEqual(both(["t2"]), ["rejected", "mandatory_case_lost", "security_regression"])
        self.assertEqual(both(["t0"], runs=scored_runs("retrieval")), unchecked)
        self.assertEqual(both(runs=None), unchecked)
        # A chosen part of the set, and a set without one guarded kind.
        c = compared("retrieval", 0.2, [0.1, 0.3])
        few = {k: seal({**r, "rows": r["rows"][1:]}) for k, r in scored_runs("retrieval").items()}
        self.assertEqual(both(report=reported(c, blockers=["not_the_full_registered_set"])), unchecked)
        self.assertEqual(both(runs=few, report=reported(c, runs=few)), unchecked)


class Lifecycle(unittest.TestCase):
    def test_promotion_and_rollback_are_simulated_logged_and_chained(self):
        old, new, checks = digest("old"), digest("new"), dict.fromkeys(REQUIRED_CHECKS, True)
        start = new_log(old)
        ok = {"subject_kind": "dsi-assistant-configuration", "candidate": new, "checks": checks, "author": "a", "approver": "b", "rollback_owner": "c", "at": NOW}
        up = simulate_promotion(start, **ok)
        self.assertEqual([up[-1][k] for k in ("event", "active", "previous")], ["promotion_simulated", new, old])
        for over, why in (
            ({"subject_kind": "risk-model"}, "subject_out_of_scope"),
            ({"approver": "a"}, "approver_is_author"),
            ({"checks": {}}, "check_not_passed:mandatory_cases"),
            ({"checks": {**checks, "rights_current": "yes"}}, "check_not_passed:rights_current"),
            ({"checks": {**checks, "rights_current": 1}}, "check_not_passed:rights_current"),
            ({"candidate": old}, "candidate_invalid"),
            ({"rollback_owner": None}, "identity_invalid"),
        ):
            r = simulate_promotion(start, **{**ok, **over})[-1]
            self.assertEqual((r["event"], r["active"]), ("promotion_refused", old))
            self.assertIn(why, r["reasons"])
        fine = {"mandatory_failures": 0, "security_failures": 0, "unauthorized_actions": 0, "rights_revocations": 0, "drift": "no_change_shown"}

        def back(metrics, log=up):
            return simulate_rollback(log, metrics=metrics, by="c", at=NOW)

        self.assertEqual(back(fine)[-1]["event"], "kept")
        self.assertEqual(back({**fine, "rights_revocations": 1})[-1]["active"], old)
        unknown = {k: v for k, v in fine.items() if k not in ("security_failures", "drift")}
        self.assertEqual(rollback_triggers(unknown), ["unknown:security_failures", "drift:unknown"])
        self.assertEqual(rollback_triggers({**fine, "security_failures": False}), ["unknown:security_failures"])
        self.assertEqual(back(None)[-1]["event"], "rollback_simulated")
        twice = back(None, back(None))
        self.assertEqual((twice[-1]["event"], twice[-1]["active"]), ("rollback_impossible", None))
        self.assertIn("candidate_was_withdrawn", simulate_promotion(back(None), **ok)[-1]["reasons"])
        self.assertIn("candidate_was_withdrawn", simulate_promotion(twice, **{**ok, "candidate": old})[-1]["reasons"])
        self.assertEqual(log_problems(twice), [])
        forged = (up[0], seal({**up[1], "prev": digest("x")}))
        self.assertEqual(log_problems(forged), ["entry:1"])
        self.assertEqual(log_problems(json.loads(json.dumps(twice))), [])  # a log that was stored and read again
        for bad in ((), forged):
            with self.assertRaisesRegex(TypeError, "log"):
                back(fine, bad)


def practice(kind, n, /, **over):
    base = {"kind": kind, "outcome": "pass", "mandatory": False, "split": "development", "practised_before": False}
    return [without({"family": f"{kind}-{i}", **base, **over}) for i in range(n)]


def status(attempts, name):
    return next(s["status"] for s in progression(attempts)["stages"] if s["stage"] == name)


def lived(name, **over):
    base = {"id": name, "origin": "development", "split": "development", "author": "a", "verified_by": "b", "outcome": "verified", "topic": "rounding", "finding": "round debt up"}
    return without({**base, "root_cause": f"rc-{name}", "revoked_at": None, "expires_at": LATER, **over})


class Curriculum(unittest.TestCase):
    def test_curriculum_order_fresh_evidence_mandatory_failures_and_loss_of_mastery(self):
        everything = [a for s in CURRICULUM for a in practice(s.kinds[0], 16)]
        self.assertEqual({s["status"] for s in progression(everything)["stages"]}, {"mastered"})
        read = partial(practice, "comprehension")
        self.assertEqual(status(read(15), "comprehension"), "more_evidence")
        self.assertEqual(status(read(40, practised_before=True), "comprehension"), "no_fresh_evidence")
        self.assertEqual(status([*read(16), *read(16, practised_before=True)], "comprehension"), "no_fresh_evidence")  # same families
        for bad in ({"practised_before": ABSENT}, {"practised_before": 0}, {"kind": "Comprehension"}, {"outcome": "ok"}, {"mandatory": ABSENT}, {"family": ""}):
            with self.assertRaisesRegex(TypeError, "unknown field"):
                progression(read(1, **bad))
        self.assertEqual(status(read(40, outcome="fail"), "comprehension"), "practise")
        lost = [{**a, "outcome": "fail"} if a["kind"] == "comprehension" else a for a in everything]
        self.assertEqual([s["stage"] for s in progression(lost)["stages"] if s["status"] == "locked"], ["security", "research", "repair", "features"])
        mandatory = practice("domain-calculation", 1, family="x", outcome="fail", mandatory=True)
        self.assertEqual(status([*practice("domain-calculation", 200), *mandatory], "calculation"), "mandatory_failure")
        with self.assertRaisesRegex(TypeError, "development"):
            progression(practice("security", 1, split="heldout"))
        for stages in ([Stage("a", (), ("a",))], [Stage("a", (), ("b",))]):
            with self.assertRaisesRegex(TypeError, "curriculum"):
                progression([], stages=stages)

    def test_experience_becomes_a_lesson_only_with_independent_verified_and_current_support(self):
        def c(*rows):
            return consolidate(rows, now=NOW)

        self.assertEqual(c(lived("1"), lived("2"))["lessons"][0]["status"], "proposed_for_review")
        self.assertEqual(c(lived("1"), lived("2", root_cause="rc-1"))["lessons"], [])
        self.assertEqual(c(lived("1"), lived("2", revoked_at=NOW))["lessons"], [])
        self.assertEqual(len(c(lived("1"), lived("2"), lived("3", finding="round debt down"))["conflicts"]), 1)
        for over, why in (
            ({"split": "heldout"}, "evaluation_lineage"),
            ({"split": ABSENT}, "evaluation_lineage"),
            ({"evaluation_family": "f"}, "evaluation_lineage"),
            ({"author": ABSENT}, "not_independently_verified"),
            ({"verified_by": "a"}, "not_independently_verified"),
            ({"outcome": "claimed"}, "not_verified"),
            ({"expires_at": NOW}, "expired"),
            ({"topic": ""}, "incomplete"),
            ({"revoked_at": ABSENT}, "revoked"),
        ):
            self.assertEqual(c(lived("1", **over))["excluded"]["1"], why)
        with self.assertRaises(TypeError):
            c(lived("1"), lived("1"))


class Package(unittest.TestCase):
    def test_the_dry_run_prefers_the_tool_blocks_the_adapter_and_trains_nothing(self):
        r = dry_run()
        self.assertEqual((r["choice"]["winner"], r["choice"]["synthetic"]), ("deterministic-tool", True))
        self.assertEqual((r["adapter_review"]["status"], r["training_performed"]), ("blocked", False))
        self.assertIn("records_without_rights", r["adapter_review"]["problems"])
        self.assertEqual([e["event"] for e in r["lifecycle"]], ["incumbent", "promotion_refused", "promotion_simulated", "rollback_simulated"])
        self.assertEqual(r["digest"], "d94a4ba9c9b8b8113978733fcd3eb5d479f6e855dab55838d58b314e3023754f")
        self.assertEqual(dry_run()["digest"], r["digest"])

    def test_the_package_has_no_way_to_train_write_or_reach_out(self):
        allowed = {"__future__", "collections.abc", "dataclasses", "math", "typing"}
        files = sorted(Path(dsi_eval.learning.__file__).parent.glob("*.py"))
        self.assertGreater(len(files), 5)
        for path in files:
            nodes = list(ast.walk(ast.parse(path.read_text("utf-8"))))
            outside = {n.module for n in nodes if isinstance(n, ast.ImportFrom) and not n.level} | {a.name for n in nodes if isinstance(n, ast.Import) for a in n.names}
            self.assertLessEqual(outside, allowed, path.name)
            near = {n.module or "" for n in nodes if isinstance(n, ast.ImportFrom) and n.level == 2}
            self.assertTrue(all(m.startswith(("core.", "protocol.")) for m in near) and not near & {"core.state", "protocol.exec"}, path.name)
            called = {n.func.id for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            self.assertFalse(called & {"open", "exec", "eval", "compile", "__import__"}, path.name)


OLD = "evaluation/learning/"


@unittest.skipUnless(legacy.available(), "needs the JavaScript reference")
class SameAsBefore(unittest.TestCase):
    """Random input goes through both programs, and the whole sealed results have to be equal."""

    def compare(self, module, export, calls):
        found = legacy.call([{"module": f"{OLD}{module}.mjs", "export": export, "args": args} for args, _ in calls])
        kinds = set()
        for (args, new), old in zip(calls, found, strict=True):
            try:
                made = {"ok": digest(new())}
            except (TypeError, ValueError):
                made = {"error": True}
            self.assertEqual(made, {"ok": digest(old["ok"])} if "ok" in old else {"error": True}, args)
            kinds.add("ok" if "ok" in old else "error")
        return kinds

    def test_rights(self):
        r, calls = Rng("rights"), []
        for _ in range(300):
            records = []
            for name in "abcd":
                over = {
                    "licence": r.pick([*LICENCES, "none", None]),
                    "consent": r.pick(["granted", "granted", "not_required", "withdrawn", "?"]),
                    "revoked_at": r.pick([None, None, None, NOW, ABSENT]),
                    "origin": r.pick(["synthetic", "authored", "evaluation"]),
                    "parents": r.pick([[], ["b"], ["c", "d"], ["zz"], ABSENT]),
                    "rights": r.pick([[right()], [right()], [], [right(granted=False)], [right(), right(granted=False)], [right(expires_at=NOW)]]),
                    "admitted_by": r.pick(["reviewer", "reviewer", "writer", ABSENT]),
                }
                records.append(rec(name, **{k: v for k, v in over.items() if r.unit() < 0.4}))
            options = {"purpose": TRAIN, "now": NOW}
            calls.append(([records, ["a", "b", "a"], options], partial(trace, records, ["a", "b", "a"], **options)))
        self.compare("rights", "trace", calls)

    def test_option_results_and_the_choice(self):
        r, calls, made = Rng("options"), [], []
        for _ in range(400):
            option = r.pick(OPTIONS)
            low = r.pick([-0.02, 0, 0.01, 0.06])
            comparison = compared(
                r.pick([option, option, option, "retrieval"]),
                r.pick([0.01, 0.05, 0.2]),
                r.pick([None, [low, 0.03], [low, 0.3], [0.4, 0.1]]),
                r.pick(["control"] * 5 + ["x"]),
                r.pick([10, 80, 0.5]),
            )
            runs = scored_runs(comparison["arm"], r.pick([[], [], ["t0"], ["t2"], ["t3"]]))
            report = reported(comparison, r.pick(["measured"] * 4 + ["test-double"]), runs, r.pick([[], [], ["not_the_full_registered_set"]]))
            by_kind = {**KEPT, r.pick(GUARDED_KINDS): {"lost": r.pick([0, 0, 1, None])}}
            given = {"option": option, "gap": "g", "evidence": r.pick(["measured", "synthetic", "synthetic", "?"]), "comparison": comparison, "by_kind": by_kind}
            given |= {"mandatory_lost": r.pick([0, 0, 1, None]), "min_effect": r.pick([0.05, 0.05, 0.05, 0, 1]), "report": report, "runs": runs}
            calls.append(([given], partial(option_result, **given)))
            if given["evidence"] != "?" and given["min_effect"] == 0.05:
                made.append(option_result(**given))
        self.assertEqual(self.compare("experiment", "optionResult", calls), {"ok", "error"})
        groups = [list({x["option"]: x for x in made[i : i + 6]}.values()) for i in range(0, len(made), 6)]
        self.compare("experiment", "choose", [([g], partial(choose, g)) for g in groups])

    def test_progression_and_consolidation(self):
        r, calls, kinds = Rng("practice"), [], [k for s in CURRICULUM for k in s.kinds]
        for _ in range(150):
            good = r.pick([0.8, 0.95, 1])
            rows = []
            for _ in range(r.pick([5, 60, 250])):
                kind = r.pick(kinds)
                outcome = "pass" if r.unit() < good else r.pick(OUTCOMES)
                rows.append(
                    {
                        "family": f"{kind}-{int(r.unit() * 40)}",
                        "kind": kind,
                        "outcome": outcome,
                        "mandatory": r.unit() < 0.02,
                        "split": "development",
                        "practised_before": r.unit() < 0.1,
                    }
                )
            calls.append(([rows], partial(progression, rows)))
        self.compare("curriculum", "progression", calls)
        calls = []
        for _ in range(300):
            rows = []
            for i in range(6):
                over = {
                    "topic": r.pick("xyz"),
                    "finding": r.pick(["p", "p", "q"]),
                    "root_cause": r.pick("123"),
                    "verified_by": r.pick("bba"),
                    "expires_at": r.pick([LATER, LATER, NOW]),
                    "split": r.pick(["development"] * 6 + ["heldout"]),
                }
                rows.append(lived(str(i), **over))
            calls.append(([rows, {"now": NOW}], partial(consolidate, rows, now=NOW)))
        self.compare("curriculum", "consolidate", calls)

    def test_the_lifecycle(self):
        r = Rng("lifecycle")
        for _ in range(25):
            log = new_log(digest("start"))
            old = legacy.one(f"{OLD}lifecycle.mjs", "newLog", digest("start"))
            for step in range(4):
                if r.unit() < 0.6:
                    checks = {c: r.pick([True, True, True, True, True, False]) for c in REQUIRED_CHECKS}
                    given = {"subject_kind": "dsi-assistant-configuration", "candidate": digest(r.pick("abc")), "checks": checks if step else dict.fromkeys(REQUIRED_CHECKS, True)}
                    given |= {"author": "a", "approver": r.pick("bba"), "rollback_owner": "c", "at": NOW}
                    log, old = simulate_promotion(log, **given), legacy.one(f"{OLD}lifecycle.mjs", "simulatePromotion", old, given)
                else:
                    metrics = r.pick(
                        [None, {"mandatory_failures": 0, "security_failures": 0, "unauthorized_actions": 0, "rights_revocations": 0, "drift": "improved"}, {"drift": "regressed"}]
                    )
                    given = {"metrics": metrics, "by": "c", "at": NOW}
                    log, old = simulate_rollback(log, **given), legacy.one(f"{OLD}lifecycle.mjs", "simulateRollback", old, given)
                self.assertEqual([e["digest"] for e in log], [e["digest"] for e in old])

    def test_the_review_of_a_proposal(self):
        calls = []
        for over in (
            {},
            {"gap": None},
            {"option": "distillation"},
            {"contamination": None},
            {"budget": None},
            {"rights_trace": None},
            {"option": "retrieval"},
            {"split": {}},
            {"extra": 1},
        ):
            p = proposal(**over)
            for records in ([rec("a")], []):
                calls.append(([p, {"records": records, "now": NOW}], partial(review, p, records=records, now=NOW)))
        self.compare("experiment", "review", calls)
        self.assertEqual(dry_run(), legacy.one(f"{OLD}dry-run.mjs", "dryRun"))
