import io
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dsi_eval.core.canonical import digest, sha256
from dsi_eval.finance import upstream, website
from dsi_eval.finance.upstream import at_tie, compare_upstream, normal, sample_facts, to_upstream
from dsi_eval.finance.wallet_credit import reference_score
from tests import legacy

NONE = {"lending": None, "portfolio": None, "liquidity": None, "votes": None, "age": None}
CLONE = os.environ.get("DSI_WEBSITE_CHECKOUT")
KEYS = ("state", "score", "grade", "coverage", "adjustments", "pillars")


def answer(facts):
    r = reference_score(facts)
    return {k: r[k] for k in KEYS} | ({"coverage": None} if r["score"] is None else {})


def stub_runner(change=lambda facts, out: out):
    """A stub: it answers with the reference itself. It proves the comparison and nothing about the website."""
    return lambda _root, cases, **_: [change(c["facts"], answer(c["facts"])) for c in cases]


class Reference(unittest.TestCase):
    def test_published_behaviour_at_its_boundaries(self):
        def score(**facts):
            r = reference_score(NONE | facts)
            return r["score"], r["grade"]

        def loan(hf):
            return {"lending": {"lowest_health_factor": hf, "has_debt": True}}

        # One observed pillar; the other four count as a neutral 50. 300 + (0.35 v + 0.65 x 50) / 100 x 550.
        self.assertEqual(score(**loan("0.9999")), ("329", "poor"))  # 478.75 becomes 479, less 150
        self.assertEqual(score(**loan("1")), ("517", "poor"))  # 517.25
        self.assertEqual(score(**loan("2")), ("642", "fair"))  # 642.375, and no bonus at exactly 2
        self.assertEqual(score(**loan("2.0001")), ("692", "good"))

        def rules(top):
            return reference_score(NONE | {"portfolio": {"total_usd": "10000", "top_position_usd": top, "active_chains": 1, "tokens": 1}})["adjustments"]

        # 80.04% rounds to 0.800 and 80.05% to 0.801
        self.assertEqual([rules("8000"), rules("8004"), rules("8005"), rules("8010")], [[], [], ["over_concentrated"], ["over_concentrated"]])

    def test_no_observation_has_no_score(self):
        def state(**facts):
            return reference_score(NONE | facts)["state"]

        self.assertEqual([state(), state(age={"days": 900, "remembered": True}), state(votes=0, age={"days": None, "remembered": False})], ["unscored"] * 3)

        def unpriced(tokens):
            return reference_score(NONE | {"votes": 0, "portfolio": {"total_usd": "0", "top_position_usd": None, "active_chains": 3, "tokens": tokens}})

        r = unpriced(3)  # tokens without a price still show use
        self.assertEqual((r["score"], r["grade"], r["adjustments"], unpriced(0)["state"]), ("564", "poor", [], "unscored"))
        self.assertEqual(reference_score(NONE | {"votes": 1})["coverage"], "1/10")


class Sample(unittest.TestCase):
    def test_the_sample_reaches_ties_and_every_kind_of_missing_input(self):
        facts = sample_facts("s", 3000)
        self.assertEqual(digest(facts), "2f5cfded46e61e71cbb4f68decd24ee70e3ebca33511956b329c0893258c9da1")
        self.assertTrue(any(map(at_tie, facts)))
        for k in NONE:
            self.assertEqual({f[k] is None for f in facts}, {True, False}, k)
        held = [f["portfolio"] for f in facts if f["portfolio"]]
        self.assertTrue(any(p["total_usd"] == "0" and p["tokens"] for p in held))
        self.assertTrue(any(p["tokens"] and p["top_position_usd"] is None for p in held))
        ages = [f["age"] for f in facts if f["age"]]
        self.assertTrue(any(a["days"] is None for a in ages) and any(a["days"] is not None and not a["remembered"] for a in ages))

    @unittest.skipUnless(legacy.available(), "the JavaScript reference is not installed")
    def test_facts_shapes_and_scores_are_those_of_the_old_code(self):
        module = "src/validation/upstream.mjs"
        facts = sample_facts("legacy", 1500)
        self.assertEqual(digest(facts), digest(legacy.one(module, "sampleFacts", "legacy", 1500)))
        rows = [normal(f) for f in facts]
        calls = [{"module": module, "export": "toUpstream", "args": [f]} for f in rows]
        calls += [{"module": "src/validation/wallet-credit-reference.mjs", "export": "referenceScore", "args": [f]} for f in rows]
        got = [r["ok"] for r in legacy.call(calls)]
        self.assertEqual(digest(got[:1500]), digest([to_upstream(f) for f in rows]))
        self.assertEqual(digest(got[1500:]), digest([reference_score(f) for f in rows]))


class Upstream(unittest.TestCase):
    def clone(self, folder, body=b"synthetic code"):
        """A repository with one commit of invented files at the paths that the comparison reads."""
        root = Path(folder)
        (root / "worker/lib").mkdir(parents=True)
        (root / "worker/lib/score.js").write_bytes(body)
        (root / "package.json").write_text("{}")
        git = ["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
        for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"]):
            subprocess.run([*git, *args], check=True, capture_output=True)
        return subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    def compared(self, run, *, files=None, body=b"synthetic code", **options):
        with tempfile.TemporaryDirectory() as folder:
            commit = self.clone(folder, body)
            pins = {"worker/lib/score.js": sha256(b"synthetic code")} if files is None else files
            (Path(folder) / "worker/lib/score.js").write_text("changed in the working tree")
            with mock.patch.multiple(upstream, COMMIT=commit, FILES=pins):
                return compare_upstream(Path(folder), run=run, **options)

    def test_a_clone_without_the_pinned_commit_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            for path in (Path(folder), Path(folder) / "no-such-clone"):
                self.assertEqual(compare_upstream(path, run=stub_runner(), n=5), {"status": "refused", "reason": "commit_not_readable"})

    def test_nothing_connected_is_unavailable_and_never_agreement(self):
        self.assertEqual(compare_upstream(None), {"status": "unavailable", "reason": "no_website_clone"})
        self.assertEqual(self.compared(None), {"status": "unavailable", "reason": "no_runner"})

    def test_other_code_and_an_unusable_count_are_refused_before_anything_runs(self):
        def never(*_, **__):
            raise AssertionError("it ran")

        self.assertEqual(self.compared(never, body=b"other"), {"status": "refused", "reason": "digest:worker/lib/score.js"})
        for n in (0, True, 1.5, -1):
            self.assertEqual(self.compared(never, n=n), {"status": "refused", "reason": "case_count"})

    def test_the_files_come_from_the_commit_and_not_from_the_working_tree(self):
        seen = []

        def run(root, cases, **_):
            seen.append((root / "worker/lib/score.js").read_bytes())
            return stub_runner()(root, cases)

        r = self.compared(run, n=50)
        self.assertEqual((r["status"], r["mismatches"], r["cases"], seen), ("agrees", 0, 50, [b"synthetic code"]))

    def test_a_difference_is_judged_by_where_it_is(self):
        def off(where):
            return stub_runner(lambda f, out: out | {"score": str(int(out["score"]) + 7)} if out["score"] and where(f) else out)

        ties = self.compared(off(at_tie), n=600)
        self.assertEqual((ties["status"], ties["max_score_difference"]), ("agrees_except_exact_ties", 7))
        self.assertGreater(ties["mismatches"], 0)
        self.assertEqual(self.compared(off(lambda _: True), n=50)["status"], "differs")
        self.assertEqual(self.compared(lambda *_, **__: [], n=5), {"status": "refused", "reason": "results_missing"})

    def test_an_archive_cannot_write_outside_its_folder(self):
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w") as t:
            info = tarfile.TarInfo("../escaped")
            info.size = 1
            t.addfile(info, io.BytesIO(b"x"))
        with mock.patch.object(website, "_git", return_value=packed.getvalue()), self.assertRaises(tarfile.TarError), website.tree(Path("."), "0" * 40):
            self.fail("it was unpacked")

    @unittest.skipUnless(CLONE and Path(CLONE).exists() and legacy.available(), "set DSI_WEBSITE_CHECKOUT to run")
    def test_the_authoritative_implementation_differs_only_at_exact_ties(self):
        """The old runner executes the pinned code. The facts and every wanted value of it are compared with this port."""
        r = legacy.one("src/validation/upstream.mjs", "compareUpstream", CLONE, {"n": 5000, "examples": 5000})
        self.assertEqual(r["status"], "agrees_except_exact_ties")
        self.assertGreater(r["states"]["unscored"], 0)
        facts = [normal(f) for f in sample_facts("wallet-credit-upstream", 5000)]
        self.assertEqual((r["facts_digest"], r["commit"], r["tie_cases"]), (digest(facts), upstream.COMMIT, sum(map(at_tie, facts))))
        got = {digest(m["facts"]): m["got"] for m in r["examples"]}
        self.assertEqual(len(r["examples"]), r["mismatches"])
        with mock.patch.multiple(upstream, tree=mock.MagicMock(), FILES={}):
            mine = compare_upstream(Path(CLONE), run=stub_runner(lambda f, out: got.get(digest(f), out)), n=5000, examples=5000)
        self.assertEqual({k: mine[k] for k in mine if k != "examples"}, {k: r[k] for k in r if k != "examples"})
        self.assertEqual(digest(mine["examples"]), digest(r["examples"]))
