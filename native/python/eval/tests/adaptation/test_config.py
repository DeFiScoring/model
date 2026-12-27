import ast
import copy
import unittest
from pathlib import Path

import dsi_eval.adaptation
from dsi_eval.adaptation.config import STOP_RULES, config_problems, drafts, estimate, preflight
from dsi_eval.core.canonical import digest

A = "a" * 64
LORA = {
    "schema": "dsi.adaptation-experiment/1", "id": "x", "method": "lora", "proposal": A,
    "base": {"weights": A, "parameters": 4_000_000_000, "bits": 16, "layers": 32, "modules": [{"name": "q", "in": 4096, "out": 4096}, {"name": "v", "in": 4096, "out": 4096}]},
    "settings": {"rank": 8, "alpha": 16, "dropout": 0.05, "epochs": 3, "batch_size": 1, "max_tokens": 1024, "learning_rate": 0.0001, "patience": 2, "seed": 7},
    "data": {"records_digest": A, "examples": 500, "train_families": ["f1", "f2"], "validation_families": ["f3"], "sealed": {"digest": A, "held_by": "custodian"}},
    "budget": {"max_hours": 4, "max_memory_bytes": 16 * 10**9, "max_cost_usd": 0}, "stop_rules": list(STOP_RULES),
    "speed": {"units_per_second": 400, "receipt": A}, "training_authorized": False,
}  # fmt: skip


def changed(*path, value):
    c = copy.deepcopy(LORA)
    at = c
    for step in path[:-1]:
        at = at[step]
    at[path[-1]] = value
    return c


class Config(unittest.TestCase):
    def test_a_complete_configuration_and_its_size(self):
        r = preflight(LORA)
        self.assertEqual((r["status"], r["problems"], r["training_authorized"], r["training_performed"]), ("complete", [], False, False))
        # 32 layers, two modules, rank 8 on each side: 32 * 2 * 8 * (4096 + 4096). Hours: 500 * 3 * 1024 / 400 / 3600.
        self.assertEqual(r["estimate"], {"trained_parameters": 4_194_304, "work_units": 1_536_000, "hours": 1.067, "memory_bytes_at_least": 8_000_000_000 + 4_194_304 * 16})
        small = {**LORA, "method": "classifier", "settings": {"features": 1024, "classes": 12, "epochs": 20, "batch_size": 32, "learning_rate": 0.001, "patience": 3, "seed": 7}}
        self.assertEqual((config_problems(small), estimate(small)["trained_parameters"]), ([], 12_300))

    def test_each_gap_blocks(self):
        cases = [
            (("training_authorized",), True, "config_authorizes_itself"),
            (("training_authorized",), 0, "config_authorizes_itself"),
            (("method",), "full", "method_unknown"),
            (("proposal",), None, "proposal_missing"),
            (("base", "weights"), "latest", "base_not_pinned"),
            (("base", "parameters"), None, "base_size_unknown"),
            (("base", "modules"), [], "modules_unknown"),
            (("settings", "rank"), 0, "setting:rank"),
            (("settings", "learning_rate"), 1, "setting:learning_rate"),
            (("settings", "dropout"), 1, "setting:dropout"),
            (("settings", "seed"), None, "setting:seed"),
            (("data", "validation_families"), ["f2"], "family_in_both_parts"),
            (("data", "validation_families"), [], "families_unknown"),
            (("data", "sealed"), {"digest": A, "held_by": ""}, "sealed_set_unknown"),
            (("data", "records_digest"), None, "data_not_pinned"),
            (("budget",), None, "budget_undeclared"),
            (("budget", "max_hours"), float("inf"), "config_not_exact"),
            (("budget", "max_hours"), 0, "budget_undeclared"),
            (("id",), "", "config_fields"),
            (("schema",), "x", "config_fields"),
            (("base", "bits"), None, "base_size_unknown"),
            (("base", "layers"), None, "modules_unknown"),
            (("base", "modules"), None, "modules_unknown"),
            (("base", "modules"), [{"name": "", "in": 1, "out": 1}], "modules_unknown"),
            (("base", "modules"), [{"name": "q", "in": 0, "out": 1}], "modules_unknown"),
            (("base", "modules"), [{"name": "q", "in": 1, "out": 0}], "modules_unknown"),
            (("base", "modules"), [{"name": "q", "in": 1, "out": 1, "x": 1}], "modules_unknown"),
            (("settings", "learning_rate"), 0, "setting:learning_rate"),
            (("settings", "dropout"), None, "setting:dropout"),
            (("data", "examples"), None, "data_not_pinned"),
            (("data", "train_families"), ["f1", "f1"], "families_unknown"),
            (("data", "train_families"), ["f1", ""], "families_unknown"),
            (("data", "train_families"), "f1", "families_unknown"),
            (("data", "sealed"), {"digest": None, "held_by": "custodian"}, "sealed_set_unknown"),
            (("data", "sealed"), {"digest": A, "held_by": "custodian", "path": "x"}, "sealed_set_unknown"),
            (("budget", "max_memory_bytes"), None, "budget_undeclared"),
            (("budget", "max_cost_usd"), None, "budget_undeclared"),
            (("budget", "max_cost_usd"), -1, "budget_undeclared"),
            (("stop_rules",), None, "stop_rule_missing:budget_reached"),
            (("speed", "units_per_second"), 0, "compute_cost_unknown"),
            (("speed",), None, "compute_cost_unknown"),
            (("speed", "receipt"), None, "compute_cost_unknown"),
            (("budget", "max_hours"), 1, "over_budget:max_hours"),
            (("budget", "max_memory_bytes"), 10**9, "over_budget:max_memory_bytes"),
        ]
        for path, value, code in cases:
            r = preflight(changed(*path, value=value))
            self.assertEqual((r["status"], r["training_authorized"]), ("blocked", False))
            self.assertIn(code, r["problems"], path)
        for rule in STOP_RULES:
            self.assertEqual(config_problems(changed("stop_rules", value=[x for x in STOP_RULES if x != rule])), [f"stop_rule_missing:{rule}"])
        self.assertEqual(config_problems({**LORA, "method": "qlora"}), ["base_not_quantized"])
        for broken in (None, {}, {**LORA, "run": True}):
            self.assertEqual(preflight(broken)["problems"], ["config_fields"])

    def test_limits_are_inclusive_and_the_size_stays_visible(self):
        size = estimate(LORA)
        self.assertEqual(config_problems(changed("budget", "max_hours", value=size["hours"])), [])
        self.assertEqual(config_problems(changed("budget", "max_memory_bytes", value=size["memory_bytes_at_least"])), [])
        self.assertEqual(config_problems(changed("settings", "dropout", value=0)), [])
        eight = changed("base", "bits", value=8)
        self.assertEqual(config_problems({**eight, "method": "qlora"}), [])
        for path, value in ((("speed",), None), (("budget", "max_hours"), 1)):
            self.assertEqual(preflight(changed(*path, value=value))["estimate"]["trained_parameters"], size["trained_parameters"])
        self.assertIsNone(preflight(changed("proposal", value=None))["estimate"])

    def test_every_draft_is_blocked(self):
        for c in drafts():
            r = preflight(c)
            self.assertEqual((r["status"], r["estimate"]), ("blocked", None))
            self.assertIn("base_fields" if c["base"] is None else "base_not_pinned", r["problems"])
            self.assertEqual(r["config_digest"], digest(c))

    def test_nothing_here_can_train_or_start_a_program(self):
        allowed = {"__future__", "collections", "dataclasses", "hashlib", "os", "pathlib", "re", "shutil", "sys", "tempfile", "typing"}
        for file in Path(dsi_eval.adaptation.__file__).parent.glob("*.py"):
            for node in ast.walk(ast.parse(file.read_text("utf-8"))):
                if isinstance(node, ast.Import):
                    self.assertLessEqual({n.name.split(".")[0] for n in node.names}, allowed, file.name)
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    self.assertIn(node.module.split(".")[0], allowed, file.name)
                elif isinstance(node, ast.Attribute):
                    self.assertNotIn(node.attr, ("system", "popen", "fork", "execv", "spawnv", "posix_spawn"), file.name)


if __name__ == "__main__":
    unittest.main()
