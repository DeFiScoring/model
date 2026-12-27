import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from dsi_eval.portfolio.capabilities import METRICS, load, register_problems
from dsi_eval.portfolio.freshness import case_seed, commit_secret, ledger_problems, may_qualify, reveal_problems, spend
from dsi_eval.portfolio.matrix import current_sets, ledger, matrix

A, B = bytes(range(32)), bytes([9]) * 32
CANDIDATE = "a" * 64
DAYS = [f"2026-06-0{d}T00:00:00Z" for d in range(1, 5)]


class Register(unittest.TestCase):
    def test_the_committed_register_is_complete_and_only_proposed(self):
        self.assertEqual(register_problems(load()), [])
        self.assertEqual(load()["status"], "proposed")

    def test_a_weaker_register_is_refused(self):
        def changed(change):
            r = copy.deepcopy(load())
            change(r["capabilities"][0], r)
            return register_problems(r)

        name = "protocol-intelligence"
        for metric in METRICS:
            self.assertIn(f"gate_removed:{metric}:{name}", changed(lambda c, r, m=metric: c.update(gates=[g for g in c["gates"] if g["metric"] != m])))
        gate = {g["metric"]: i for i, g in enumerate(load()["capabilities"][0]["gates"])}
        cases = [
            ("accepted_task", {"target": 0.4}, "target_too_weak"),
            ("unsupported_claims", {"target": 0.2}, "target_too_weak"),
            ("invented_numbers", {"target": 1}, "target_too_weak"),
            ("invented_numbers", {"target": False}, "target_too_weak"),
            ("accepted_task", {"min_families": 72}, "too_few_families"),
            ("accepted_task", {"target": 0.99}, "too_few_families"),
            ("accepted_task", {"rule": "rate_max"}, "gate"),
        ]
        for metric, over, code in cases:
            self.assertIn(f"{code}:{metric}:{name}", changed(lambda c, r, m=metric, o=over: c["gates"][gate[m]].update(o)), over)
        self.assertIn(f"no_unanswerable_cases:{name}", changed(lambda c, r: c.update(must_include=[])))
        self.assertIn("min_effect", changed(lambda c, r: r.update(min_effect=0)))
        self.assertIn("max_age_days", changed(lambda c, r: r.update(max_age_days=365)))
        self.assertIn("duplicate_capability", changed(lambda c, r: r["capabilities"].append(c)))
        self.assertEqual(register_problems({}), ["structure"])


class Sets(unittest.TestCase):
    def test_the_kept_public_sets_did_not_change_and_can_never_qualify(self):
        self.assertEqual(ledger_problems(ledger(), current_sets()), [])
        self.assertEqual([(s["id"], s["cases"]) for s in ledger()["sets"][:3]], [("development-100", 100), ("roles-56", 56), ("roles-32-later", 32)])
        for s in ledger()["sets"]:
            self.assertIn(may_qualify(ledger(), s["digest"]), ("set_development", "set_spent"))
        self.assertEqual(may_qualify(ledger(), "b" * 64), "set_not_registered")

    def test_a_changed_or_removed_set_is_found(self):
        self.assertEqual(ledger_problems(ledger(), {**current_sets(), "roles-56": "0" * 64}), ["set_changed:roles-56"])
        self.assertEqual(ledger_problems({**ledger(), "sets": ledger()["sets"][1:]}, current_sets()), ["set_missing:development-100"])
        self.assertIn("duplicate_set", ledger_problems({**ledger(), "sets": ledger()["sets"] * 2}, current_sets()))

    def test_a_set_is_spent_by_its_use(self):
        one = {"schema": "dsi.case-sets/1", "sets": [{"id": "x", "state": "sealed", "cases": 1, "families": 1, "digest": ONE, "reason": "r"}]}
        self.assertIsNone(may_qualify(one, ONE))
        self.assertEqual(may_qualify(spend(one, "x", "opened"), ONE), "set_spent")
        with self.assertRaises(TypeError):
            spend(one, "other", "opened")


ONE = "1" * 64


class Seeds(unittest.TestCase):
    def reveal(self, **over):
        c = commit_secret(A, purpose="p", custodian="custodian-a", at=DAYS[0])
        given = {
            "secret": A,
            "seed": case_seed(A, purpose="p", candidate_digest=CANDIDATE),
            "candidate_digest": CANDIDATE,
            "frozen_at": DAYS[1],
            "measured_from": DAYS[2],
            "builders": ["b"],
        }
        return reveal_problems(over.pop("commitment", c), **{**given, **over})

    def test_a_seed_follows_from_the_secret_and_the_frozen_candidate(self):
        self.assertEqual(self.reveal(), [])
        self.assertNotEqual(case_seed(A, purpose="p", candidate_digest=CANDIDATE), case_seed(A, purpose="p", candidate_digest="b" * 64))

    def test_every_way_to_choose_the_cases_afterwards_is_refused(self):
        self.assertEqual(self.reveal(secret=B, seed=case_seed(B, purpose="p", candidate_digest=CANDIDATE)), ["other_secret"])
        self.assertEqual(self.reveal(candidate_digest="b" * 64), ["other_seed"])
        self.assertEqual(self.reveal(frozen_at=DAYS[0]), ["not_committed_before_the_candidate"])
        self.assertEqual(self.reveal(measured_from=DAYS[1]), ["not_committed_before_the_candidate"])
        self.assertEqual(self.reveal(builders=["custodian-a"]), ["custodian_not_independent"])
        self.assertEqual(self.reveal(secret=None), ["not_revealed"])
        self.assertEqual(self.reveal(commitment={}), ["commitment_missing"])
        with self.assertRaises(TypeError):
            commit_secret(b"short", purpose="p", custodian="c", at=DAYS[0])

    def test_the_commitment_does_not_show_the_secret(self):
        shown = json.dumps(commit_secret(A, purpose="p", custodian="custodian-a", at=DAYS[0]))
        self.assertNotIn(A.hex(), shown)


class Commands(unittest.TestCase):
    def call(self, *args):
        done = subprocess.run([sys.executable, "-m", "dsi_eval.portfolio", *args], capture_output=True, text=True, check=False)
        return done.returncode, done.stdout, done.stderr

    def test_the_matrix_shows_that_nothing_has_run(self):
        rows = matrix()["rows"]
        self.assertEqual({(r["status"], r["verdict"], r["qualified"]) for r in rows}, {("unrun", "defer", False)})
        self.assertEqual(len(rows), 8)
        self.assertEqual(matrix({"retrieval": {"schema": "dsi.portfolio-verdict/1", "status": "judged"}})["rows"][4]["status"], "unrun")  # not sealed

    def test_check_and_secrets(self):
        self.assertEqual(self.call("check")[0], 0)
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "secret"
            args = ("commit", "--secret-file", str(file), "--purpose", "p", "--custodian", "c", "--at", DAYS[0])
            code, out, _ = self.call(*args)
            self.assertEqual((code, file.stat().st_mode & 0o777), (0, 0o600))
            self.assertNotIn(file.read_text(), out)
            self.assertEqual(self.call(*args)[0], 3)  # it never writes over a secret
            code, out, _ = self.call("seed", "--secret-file", str(file), "--purpose", "p", "--candidate", CANDIDATE)
            self.assertEqual((code, json.loads(out)["seed"]), (0, case_seed(bytes.fromhex(file.read_text()), purpose="p", candidate_digest=CANDIDATE)))
        self.assertEqual(self.call("seed", "--secret-file", "/nowhere", "--purpose", "p", "--candidate", CANDIDATE)[0], 2)
        self.assertEqual(self.call("engine", "--seed", "s", "--count", "15", "--", "/nowhere/engine")[0], 6)


if __name__ == "__main__":
    unittest.main()
