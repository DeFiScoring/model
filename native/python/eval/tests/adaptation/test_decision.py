import unittest

from dsi_eval.adaptation.decision import decide, freeze_comparison, measurement
from dsi_eval.adaptation.example import table
from dsi_eval.core.canonical import digest
from dsi_eval.learning.options import OPTIONS
from tests.learning.test_learning import FAILED, LATER, NOW, REPRO, SPLIT, proposal, rec, result, right, traced

from .test_config import LORA

CONTROL, CORPUS, EARLY = "c" * 64, "d" * 64, "2026-05-01T00:00:00Z"
PROPOSAL = proposal()
CONFIG = {**LORA, "proposal": PROPOSAL["digest"], "data": {**LORA["data"], "records_digest": PROPOSAL["rights_trace"]["records_digest"], "sealed": {"digest": SPLIT["fresh_digest"], "held_by": "custodian"}}}  # fmt: skip
REVIEWER = {"id": "second-person", "kind": "human", "reviewed": PROPOSAL["digest"]}


def measured(r, **over):
    return measurement(r, **{"control": CONTROL, "corpus": CORPUS, "measured_at": EARLY, "valid_until": LATER, **over})


def frozen_option(option, configuration, **over):
    return freeze_comparison(
        {
            "control": CONTROL,
            "corpus": CORPUS,
            "candidate": digest([option, "candidate"]),
            "profile": digest([option, "profile"]),
            "configuration": configuration,
            "plan": digest([option, "plan"]),
            "rehearsal_profile": digest([option, "rehearsal profile"]),
            "rollback_profile": digest("rollback version"),
            "option": option,
            "task_kind": "triage",
            "scope": {"max_classification": "public", "risk_ceiling": "low"},
            "context_tokens": 1024,
            "frozen_at": "2026-04-30T00:00:00Z",
            "window": {"from": EARLY, "through": LATER},
            **over,
        }
    )


def bound(r, **over):
    option = r["option"]
    return measured(r, comparison=frozen_option(option, digest(option), **over), evidence=digest(["receipt", option]))


def weights(**over):
    return {"proposal": PROPOSAL, "config": CONFIG, "records": [rec("a")], "reviewer": REVIEWER, "identity_of": lambda n: n, **over}


def decided(rows, **over):
    d = decide(rows, **{"control": CONTROL, "corpus": CORPUS, "now": NOW, **over})
    return d, {r["option"]: r for r in d["rows"]}


class Decision(unittest.TestCase):
    def test_with_nothing_measured_everything_defers(self):
        d, rows = decided([])
        self.assertEqual(({r["verdict"] for r in rows.values()}, d["next"], d["training_authorized"]), ({"defer"}, None, False))
        self.assertEqual(list(rows), list(OPTIONS))

    def test_the_simplest_option_that_works_ends_the_question(self):
        d, rows = decided([measured(FAILED[0]), measured(result("deterministic-tool", 0.12, [0.06, 0.18])), measured(result("retrieval", 0.3, [0.2, 0.4]))], weights=weights())
        self.assertEqual((d["next"], rows["prompt-constraint"]["verdict"], rows["retrieval"]["verdict"]), ("deterministic-tool", "stop", "defer"))
        self.assertEqual(rows["adapter"]["reasons"], ["simpler_option_is_enough:deterministic-tool"])
        self.assertEqual(d["needs_a_person"], ["choice_of_configuration"])

    def test_an_experiment_can_only_reach_a_question_to_a_person(self):
        d, rows = decided([measured(r) for r in FAILED], weights=weights())
        self.assertEqual((rows["adapter"]["verdict"], rows["adapter"]["reasons"]), ("go", ["person_may_be_asked_for_one_experiment"]))
        self.assertEqual((d["next"], d["needs_a_person"], d["training_authorized"]), ("adapter", ["budget_not_approved", "experiment_not_authorized"], False))

    def test_classifier_review_binds_the_feature_configuration(self):
        config = {
            **CONFIG,
            "method": "classifier",
            "settings": {"features": 9, "classes": 3, "epochs": 4, "batch_size": 4, "learning_rate": 0.001, "patience": 3, "seed": 7},
        }
        features = digest(["synthetic-feature", "version-1"])
        inputs = [bound(r) for r in FAILED]
        frozen = frozen_option("adapter", digest({"config": config, "features": features}))
        review = weights(config=config, comparison=frozen, feature_configuration=features)
        decision, rows = decided(inputs, weights=review)
        self.assertEqual((decision["next"], decision["selected"], decision["training_authorized"]), ("adapter", frozen["digest"], False))
        self.assertEqual(rows["adapter"]["reasons"], ["person_may_be_asked_for_one_experiment"])
        for value, code in ((None, "classifier_features_not_frozen"), (digest("changed features"), "experiment_configuration_changed")):
            row = decided(inputs, weights={**review, "feature_configuration": value})[1]["adapter"]
            self.assertEqual((row["verdict"], row["reasons"]), ("defer", [code]))

        lora = frozen_option("adapter", digest(CONFIG))
        decision, _ = decided(inputs, weights=weights(comparison=lora))
        self.assertEqual((decision["next"], decision["selected"], decision["training_authorized"]), ("adapter", lora["digest"], False))
        different_rank = {**CONFIG, "settings": {**CONFIG["settings"], "rank": 4}}
        row = decided(inputs, weights=weights(config=different_rank, comparison=lora))[1]["adapter"]
        self.assertEqual(row["reasons"], ["experiment_configuration_changed"])

    def test_retrieval_selection_requires_the_frozen_context_and_unique_options(self):
        trial = result("retrieval", 0.12, [0.06, 0.18])
        simpler = [bound(r) for r in FAILED[:2]]
        selected = bound(trial)
        decision, _ = decided([*simpler, selected])
        self.assertEqual((decision["next"], decision["selected"]), ("retrieval", selected["comparison"]["digest"]))
        for rows, reason in (
            ([*simpler, selected, selected], "duplicate_option"),
            ([*simpler, measured(trial)], "mixed_measurements"),
            ([*simpler, bound(trial, task_kind="other_task")], "different_comparison_context"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(TypeError, reason):
                decided(rows)

    def test_everything_that_an_experiment_lacks(self):
        def config(**over):
            return weights(config={**CONFIG, **over})

        other = proposal(author="somebody")
        cases = [
            (weights(records=[rec("a", rights=[right("retrieve")])]), "rights_not_rechecked"),
            (weights(proposal=proposal(rights_trace=traced([rec("a", consent="withdrawn")]))), "records_without_rights"),
            (weights(proposal=proposal(reproducibility={**REPRO, "data_digest": "e" * 64})), "scan_for_other_data"),
            (weights(proposal=proposal(budget={"compute_hours": 1, "cost_usd": 0, "approved": True})), "budget_undeclared"),
            (weights(reviewer=None), "independent_reviewer_missing"),
            (weights(reviewer={**REVIEWER, "kind": "model"}), "independent_reviewer_missing"),
            (weights(reviewer={**REVIEWER, "id": ""}), "independent_reviewer_missing"),
            (weights(reviewer={**REVIEWER, "reviewed": "e" * 64}), "review_of_other_proposal"),
            (weights(reviewer={**REVIEWER, "id": "author"}), "decider_not_independent"),
            (weights(identity_of=lambda n: "one person"), "decider_not_independent"),
            (weights(identity_of=None), "identities_unchecked"),
            (config(speed=None), "compute_cost_unknown"),
            (config(budget={**CONFIG["budget"], "max_hours": 0.5}), "over_budget:max_hours"),
            (config(proposal=other["digest"]), "config_for_other_proposal"),
            (config(data={**CONFIG["data"], "records_digest": "e" * 64}), "config_for_other_data"),
            (config(data={**CONFIG["data"], "sealed": {"digest": "e" * 64, "held_by": "custodian"}}), "config_for_other_sealed_set"),
            (weights(config=None), "config_fields"),
            (None, "no_proposal_for_this_option"),
        ]
        for given, code in cases:
            d, rows = decided([measured(r) for r in FAILED], weights=given)
            self.assertEqual((rows["adapter"]["verdict"], d["training_authorized"]), ("defer", False), code)
            self.assertIn(code, rows["adapter"]["reasons"])

    def test_a_result_about_something_else_or_too_old_counts_for_nothing(self):
        good = result("prompt-constraint", 0.12, [0.06, 0.18])
        self.assertEqual(decided([measured(good)])[1]["prompt-constraint"]["verdict"], "go")
        for over, code in (({"corpus": "e" * 64}, "corpus_changed"), ({"control": "e" * 64}, "other_control"), ({"valid_until": NOW}, "measurement_expired"), ({"measured_at": "2026-06-02T00:00:00Z"}, "measurement_expired")):  # fmt: skip
            row = decided([measured(good, **over)])[1]["prompt-constraint"]
            self.assertEqual((row["verdict"], row["reasons"][0]), ("defer", code))
        # A failed simpler option on an old corpus leaves the question open for an experiment too.
        rows = decided([measured(FAILED[0], corpus="e" * 64), *map(measured, FAILED[1:])], weights=weights())[1]
        self.assertIn("simpler_option_open:prompt-constraint", rows["adapter"]["reasons"])

    def test_invented_numbers_never_decide(self):
        d = table()
        self.assertEqual({r["verdict"] for r in d["rows"]}, {"defer"})
        self.assertEqual([r.get("measured") for r in d["rows"][:3]], ["stop", "go", "stop"])
        self.assertIsNone(d["next"])

    def test_changed_results_are_refused_and_equal_input_gives_equal_bytes(self):
        m = measured(FAILED[0])
        with self.assertRaises(TypeError):
            decided([{**m, "corpus": "e" * 64}])
        with self.assertRaises(TypeError):
            measured({**FAILED[0], "verdict": "effective"})
        for over in ({"control": "x"}, {"corpus": "x"}, {"measured_at": "soon"}, {"valid_until": "later"}, {"valid_until": EARLY}):
            with self.assertRaises(TypeError):
                measured(FAILED[0], **over)
        for over in ({"control": "x"}, {"corpus": "x"}, {"now": "now"}):
            with self.assertRaises(TypeError):
                decided([], **over)
        self.assertEqual(decided([m]), decided([m]))
        self.assertEqual(decided([measured(result("prompt-constraint", 0.12, [0.06, 0.18]), measured_at=NOW)])[1]["prompt-constraint"]["reasons"], ["gain_shown"])


if __name__ == "__main__":
    unittest.main()
