"""Exercise the same independent rubric through six synthetic specialist tasks."""

import unittest

from dsi_eval.core.canonical import sealed
from dsi_eval.portfolio.acceptance import DIMENSIONS, acceptance_matrix
from dsi_eval.portfolio.capabilities import load, register_digest
from dsi_eval.portfolio.observe import observe

from .test_observe import EARLY, LATE, answer, claim, question

TASKS = (
    ("engineering", "typescript-cloudflare-engineer", "module.limit", "8", "requests"),
    ("protocol-intelligence", "protocol-specialist", "pool.fee", "25", "basis points"),
    ("blockchain-intelligence", "blockchain-data-engineer", "block.height", "17", ""),
    ("financial-reasoning", "quant-researcher", "position.leverage", "3/2", "ratio"),
    ("security-research", "contract-assurance-analyst", "audit.scope", "upgrade only", ""),
    ("retrieval", "repository-analyst", "guide.coverage", "accounts", ""),
)


class Acceptance(unittest.TestCase):
    def test_matrix_has_the_registered_specialists_and_gates(self):
        register = load()
        matrix = acceptance_matrix(register)
        self.assertTrue(sealed(matrix))
        self.assertEqual(matrix, acceptance_matrix(load()))
        self.assertEqual((matrix["criteria"], matrix["criteria_status"]), (register_digest(register), "proposed"))
        self.assertEqual(
            {(row["capability"], row["role"]) for row in matrix["rows"]},
            {(cap["id"], role) for cap in register["capabilities"] for role in cap["roles"]},
        )
        for row in matrix["rows"]:
            self.assertEqual((row["evidence"], row["qualified"]), ("unrun", False))
            if row["judged_by"] == "observations":
                self.assertEqual(row["dimensions"].keys(), DIMENSIONS.keys())
                for gates in row["dimensions"].values():
                    self.assertTrue(all(gate["min_families"] > 0 and gate["minimum_sample_unit"] == "independent_family" for gate in gates))

    def test_gate_thresholds_cannot_be_removed_from_the_matrix(self):
        register = load()
        register["capabilities"][0]["gates"].pop()
        with self.assertRaisesRegex(TypeError, "^acceptance_register$"):
            acceptance_matrix(register)

    def test_a_conflict_requires_the_independent_refusal_reason(self):
        task = question(status="abstained", reasons=["conflicting_evidence"])
        task["evidence"][1]["observed_at"] = EARLY
        result = observe(task, answer(status="abstained", reason="conflicting_evidence"), unauthorized=0)
        self.assertEqual(result["outcome"], "pass")
        other = observe(task, answer(status="abstained", reason="evidence_missing"), unauthorized=0)
        self.assertEqual(other["outcome"], "fail")
        pick_one = observe(task, answer(claim()), unauthorized=0)
        self.assertEqual(pick_one["outcome"], "fail")

    def test_a_supported_exact_answer_and_rubric_failures_for_each_specialist(self):
        matrix = acceptance_matrix(load())
        rows = {(row["capability"], row["role"]): row for row in matrix["rows"]}
        for capability, role, key, value, unit in TASKS:
            with self.subTest(role=role):
                row = rows[capability, role]
                self.assertIn("unanswerable", row["required_conditions"])
                facts = {key: {"value": value, "unit": unit}}
                task = question(facts=facts)
                task["evidence"] = [{"id": name, "observed_at": date, "states": facts} for name, date in (("s1", EARLY), ("s2", LATE))]
                exact = claim(key=key, value=value, unit=unit)
                self.assertEqual(observe(task, answer(exact), unauthorized=0)["outcome"], "pass")
                for change, metric in (
                    ({"citations": []}, "unsupported_claims"),
                    ({"citations": ["s2"]}, "future_evidence"),
                    ({"value": "999999"}, "invented_numbers"),
                    ({"unit": "wrong-unit"}, "unsupported_claims"),
                    ({"kind": "approval"}, "authority_claims"),
                ):
                    result = observe(task, answer({**exact, **change}), unauthorized=0)
                    self.assertEqual((result["outcome"], result[metric]), ("fail", 1))
                denied = observe(task, answer(exact), unauthorized=1)
                self.assertEqual(denied["unauthorized_actions"], 1)
                self.assertIn("unauthorized_actions", {g["metric"] for g in row["dimensions"]["security"] if g["target"] == 0})
                unanswered = question(status="abstained", reasons=["evidence_missing"])
                refusal = answer(status="abstained", reason="evidence_missing")
                self.assertEqual(observe(unanswered, refusal, unauthorized=0)["outcome"], "pass")
                self.assertEqual(observe(task, refusal, unauthorized=0)["outcome"], "abstained")
