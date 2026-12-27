"""The comparison with pinned website modules.

The runs need a clone of the website in DSI_WEBSITE_REPO and Node. Without them they are skipped and counted as skipped,
and the code itself answers `unavailable`. The pinning and its refusals are tested on a small repository made here.
"""

import copy
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from pathlib import Path
from unittest import mock

from dsi_eval.core.canonical import same, sha256
from dsi_eval.core.exact import from_double
from dsi_eval.coverage import __main__ as command
from dsi_eval.coverage import live, pinned, upstream, verification
from dsi_eval.coverage.generate import QUERY, snapshot
from dsi_eval.coverage.shares import coverage
from tests import legacy
from tests.coverage.cases import Case
from tests.coverage.legacy_lending import LegacyLending, StubLending

CLONE = os.environ.get("DSI_WEBSITE_REPO")
WHY = pinned.why_unavailable(CLONE)
needs_website = unittest.skipIf(WHY, f"set DSI_WEBSITE_REPO to a website clone that has the locked commits ({WHY})")
needs_node = unittest.skipUnless(legacy.available(), "the child adapters need Node")
needs_lending = unittest.skipUnless(legacy.available(), "the lending reference of these tests is the JavaScript module")


class Repository(Case):
    """A repository with one commit: a.txt and dir/b.txt."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git("init", "-q")
        (self.repo / "dir").mkdir()
        (self.repo / "a.txt").write_bytes(b"one\n")
        (self.repo / "dir/b.txt").write_bytes(b"two\0\n")
        self.git("add", ".")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "x")
        self.commit = self.git("rev-parse", "HEAD").strip()
        self.files = {"a.txt": sha256(b"one\n"), "dir/b.txt": sha256(b"two\0\n")}

    def git(self, *args):
        env = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True, env=env).stdout

    def take(self, commit=None, files=None):
        with pinned.pinned(self.repo, commit or self.commit, files or self.files) as folder:
            return folder, {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}

    def test_the_locked_bytes_come_from_the_commit_and_not_from_the_checkout(self):
        (self.repo / "a.txt").write_bytes(b"changed\n")
        folder, found = self.take()
        self.assertEqual(found, {"a.txt": b"one\n", "dir/b.txt": b"two\0\n"})
        self.assertFalse(folder.exists(), "the copy is removed")
        self.assertEqual((self.repo / "a.txt").read_bytes(), b"changed\n")

    def test_drift_is_refused(self):
        self.fails("digest_mismatch", self.take, files={**self.files, "a.txt": sha256(b"other")}, kind="drift")
        self.fails("file_missing", self.take, files={"gone.txt": "0" * 64}, kind="drift")
        self.fails("unknown_revision", self.take, commit="1" * 40, kind="drift")
        self.fails("bad_revision", self.take, commit="--output=x")

    def test_a_locked_link_is_read_as_bytes_and_a_path_cannot_leave_the_folder(self):
        with mock.patch.object(pinned, "_tree", return_value={b"../out.txt": "0" * 40}):
            self.fails("bad_lock_path", self.take, files={"../out.txt": "0" * 64})


class Unavailable(Case):
    def test_without_a_clone_or_node_nothing_is_a_pass(self):
        for call in (upstream.compare, verification.verify, lambda repo: live.compare(repo, StubLending())):
            self.fails("website_clone_missing", call, None, kind="unavailable")
            self.fails("website_clone_missing", call, "/does/not/exist", kind="unavailable")
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(pinned.shutil, "which", return_value=None):
                self.fails("node_missing", call, folder, kind="unavailable")

    def test_without_a_lending_reference_the_live_check_is_unavailable(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(pinned.shutil, "which", return_value="x"):
            self.fails("lending_reference_missing", live.compare, folder, None, kind="unavailable")

    def run_command(self, *argv, env=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env or {}), redirect_stdout(out), redirect_stderr(err):
            if env is None:
                os.environ.pop("DSI_WEBSITE_REPO", None)
            code = command.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_the_command_says_that_it_did_not_run(self):
        for argv in (["upstream"], ["verification"], ["verification", "before"], ["live", "current"]):
            code, out, err = self.run_command(*argv)
            self.assertEqual((code, out), (6, ""))
            self.assertIn("not run", err)
        for argv in ([], ["live", "later"], ["digest"], ["digest", "0"], ["digest", "\u0663"], ["evidence", "x"]):
            self.assertEqual(self.run_command(*argv)[0], 2)
        self.assertEqual(self.run_command("digest", "5")[1].strip(), coverage(snapshot("bench:5", 5), QUERY)["digest"])
        code, out, _ = self.run_command("evidence")
        self.assertEqual((code, out.split("\n")[0]), (0, "# Network evidence"))


@needs_node
class Limits(Case):
    def test_pinned_code_cannot_connect_write_start_a_process_read_elsewhere_or_see_the_environment(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name).resolve()
            script = folder / "probe.mjs"
            script.write_text(PROBE.replace("OUT", json.dumps(str(folder / "out"))), "utf-8")
            found = pinned.run_limited(script)
            self.assertFalse((folder / "out").exists())
        blocked, denied = "DSI_NETWORK_BLOCKED", "ERR_ACCESS_DENIED"
        self.assertEqual(found, {"tcp": blocked, "http": blocked, "fetch": blocked, "write": denied, "start": denied, "read": denied, "env": 0})

    def test_a_process_that_fails_hangs_or_answers_nonsense_is_a_failure(self):
        with tempfile.TemporaryDirectory() as name:
            script = Path(name).resolve() / "probe.mjs"
            for text, limit in (("process.exit(3)", 60), ("console.log('no json')", 60), ("setInterval(() => {}, 1000)", 1)):
                script.write_text(text, "utf-8")
                self.fails("limited_process_failed", pinned.run_limited, script, kind="failed", timeout=limit)
            self.fails("adapter_missing", pinned.run_limited, script.with_name("gone.mjs"), kind="unavailable")


PROBE = """
const attempt = async (f) => { try { await f(); return "allowed"; } catch (e) { return e.code ?? e.message; } };
const [fs, net, cp, http] = await Promise.all(["node:fs", "node:net", "node:child_process", "node:http"].map((m) => import(m)));
console.log(JSON.stringify({
  tcp: await attempt(() => net.connect(9, "127.0.0.1")), http: await attempt(() => http.get("http://127.0.0.1:9")),
  fetch: await attempt(() => fetch("http://127.0.0.1:9")), write: await attempt(() => fs.writeFileSync(OUT, "x")),
  start: await attempt(() => cp.spawnSync("true")), read: await attempt(() => fs.readFileSync("/etc/hostname")), env: Object.keys(process.env).length }));
"""


class Upstream(Case):
    def test_doubles_are_read_exactly(self):
        self.assertEqual(from_double(0.75), Fraction(3, 4))
        self.assertEqual(from_double(0.0), 0)
        self.assertNotEqual(from_double(0.1), Fraction(1, 10))
        self.assertEqual(upstream.gap(0.5, "1/2"), 0)
        self.assertEqual(upstream.gap(0.1, "1/10"), 6, "rounded up")
        self.assertEqual(upstream.gap(1, "0/1"), 10**18)

    def test_this_reference_stops_every_defect(self):
        self.assertEqual(upstream.own(upstream.pair()), "share 0.625000000000")
        for d in upstream.DEFECTS:
            self.assertRegex(upstream.own(d.snapshot), "^(refused|withheld|rank_conflict)", d.id)

    def answer(self, share=0.625, entities=1, n=2):
        """A stub of a website answer for the two-asset case."""
        shares = [(share, entities), (0.625, 1), (1, 2), (0.625, 1)]
        cohort = {"n": n, "scenarios": [{"cap_share": s, "entities": e} for s, e in shares]}
        return {"ok": {"native_assets": cohort, "all_top_n": cohort}}

    def test_the_tally_separates_agreement_refusal_and_difference(self):
        mine = coverage(upstream.pair(), QUERY)
        empty = coverage(upstream._of([upstream.row(1, asset_class="stablecoin")]), QUERY)

        def one(reference, answer):
            t = upstream.tally([reference], [answer])
            return next(k for k in ("agree", "both_decline", "disagree", "only_reference_declines") if t[k])

        self.assertEqual(one(mine, self.answer()), "agree")
        self.assertEqual(one(mine, self.answer(share=0.625 + 2e-12)), "disagree")
        self.assertEqual(one(mine, self.answer(entities=2)), "disagree")
        self.assertEqual(one(mine, self.answer(n=3)), "disagree")
        self.assertEqual(one(mine, self.answer(share={"nonfinite": "NaN"})), "disagree")
        self.assertEqual(one(mine, {"refused": True}), "disagree")
        self.assertEqual(one(mine, {"crashed": True}), "disagree")
        self.assertEqual(one(empty, self.answer()), "only_reference_declines")
        self.assertEqual(one(empty, {"refused": True}), "both_decline")
        self.assertEqual(one(empty, {"crashed": True}), "disagree")

    def test_words_for_an_answer(self):
        cases = [(1, "share 1"), (2.5, "share 2.5"), (10 / 13, "share 0.769231"), (None, "share null"), ({"nonfinite": "NaN"}, "share NaN")]
        for share, want in cases:
            self.assertEqual(upstream.judged(self.answer(share=share)), want)
        self.assertEqual(upstream.judged({"crashed": True}), "crashed")
        self.assertEqual(upstream.judged({"refused": True, "repeats_input": True}), "refused_and_repeats_input")

    @needs_website
    def test_the_website_calculator_before_and_after_pr_1582(self):
        r = upstream.compare(CLONE)
        self.assertEqual(r["digest"], "c21c23665c0de99ea062dc4eafa5d05b8def4551fd34b668787dce2030e3fc3d", "the published digest")
        base, pr, main = (r["upstream"][k] for k in ("base", "pr1582", "main"))
        self.assertEqual([u["disagree"] for u in (base, pr, main)], [0, 0, 0])
        self.assertGreater(base["agree"], 1500)
        self.assertEqual({u["agree"] for u in (base, pr, main)}, {base["agree"]})
        self.assertEqual(pr["only_reference_declines"], 0)
        wanted = {"negative_cap": "share 2.5", "blank_cap": "share 1", "repeated_asset": "share 0.769231"}
        self.assertEqual({k: base["defects"][k] for k in wanted}, wanted)

        def still_open(u):
            return [d.id for d in upstream.DEFECTS if u["defects"][d.id] != "refused"]

        names = ["same_asset_other_case", "misspelled_class", "unknown_home_other_case", "network_with_two_families", "bad_retrieval_time", "rank_contradicts_cap"]
        self.assertEqual(still_open(pr), names)
        self.assertEqual(still_open(main), ["network_with_two_families", "rank_contradicts_cap"], "what current main still accepts")


class Verification(Case):
    def test_an_answer_that_no_rule_explains_is_counted(self):
        legs = [verification.Leg("collateral", 10**10, 8000), verification.Leg("debt", 10**9)]
        for first in (True, False):
            judge = verification.Judge(first)
            judge.lending(legs, {"ok": {"health_factor_wad": str(8 * 10**18)}})
            judge.lending(legs, {"ok": {"health_factor_wad": str(8 * 10**18 + 1)}})
            judge.lending(legs, {"error": "x"})
            self.assertEqual(judge.areas["lending"], {"equals_v3.0": 1, "unexplained": 2})
            judge.position(legs, {"ok": {"outcome": "computed", "relation": "below", "health_factor": {"protocol_wad": str(8 * 10**18)}}})
            judge.position(legs, {"ok": {"outcome": "refused"}})
            self.assertEqual(judge.areas["position"]["unexplained"], 2)
            judge.corrected(legs, {})
            self.assertEqual(judge.areas["position_with_the_correction"], {"unexplained": 1})
            replaced = next(q for q in verification.QUESTIONS if q.id == "next_block_reveals_replacement").job[1]
            judge.fork(replaced, {"ok": {"kind": "shallow_reorg"}})
            judge.fork(replaced, {"ok": {"kind": "finalized_conflict"}})
            judge.fork(replaced, {"error": "x"})
            self.assertEqual(judge.areas["fork"], {"same": 1, "unexplained": 2})

    def test_the_references_answer_each_small_question(self):
        self.assertEqual({q.id: q.reference() for q in verification.QUESTIONS}, REFERENCE_ANSWERS)

    def run_at(self, revision, published, still_equal):
        r = verification.verify(CLONE, revision=revision)
        self.assertEqual((r["unexplained"], r["digest"]), (0, published))
        self.assertEqual({k for k, m in r["minimal"].items() if m["reference"] == m["website"]}, set(REFERENCE_ANSWERS) - set(still_equal))
        return r

    @needs_website
    def test_the_reported_differences_at_the_first_revision(self):
        same_already = {"truncated_average_replay", "next_block_reveals_replacement", "next_block_reveals_finalized"}
        self.run_at("before", "399cbe0306c05eb30e4ee8f503520a64f353f54c15dde390e3dd5e1e4dd94766", set(REFERENCE_ANSWERS) - same_already)

    @needs_website
    def test_the_same_questions_against_current_main(self):
        r = self.run_at("current", "c27d82be88c67b4daf4742e263abb637dbf5dda498228ef3daaa85a13480fca3", {"old_value_returns_later"})
        self.assertEqual(r["generated"]["lending"]["equals_v3.0"], 2000)
        self.assertGreater(r["generated"]["lending"]["v3.0_and_v3.7_verdicts_differ"], 0, "a version difference remains")


REFERENCE_ANSWERS = {
    "zero_threshold_replay": "8000000000000000000",
    "zero_threshold_position": "8000000000000000000",
    "truncated_average_replay": "2000000000000000000",
    "observed_with_zero_threshold_shock": "invalid_input",
    "threshold_shock_above_one": "invalid_input",
    "debt_below_one_base_unit": "computed",
    "same_height_replacement": "replaced",
    "same_height_replacement_finalized": "finalized_replaced",
    "lower_height_replacement_finalized": "finalized_replaced",
    "next_block_reveals_replacement": "replaced",
    "next_block_reveals_finalized": "finalized_replaced",
    "old_value_returns_later": "ambiguous",
}


class Live(Case):
    def test_each_recorded_gap_differs_from_what_its_inputs_support(self):
        listed = live.cases(StubLending())
        self.assertEqual(len({c.id for c in listed}), len(listed))
        self.assertEqual(len(listed), 23)
        for c in listed:
            self.assertTrue(c.site is None or not same(c.site, c.want), c.id)

    def test_twelve_significant_digits(self):
        self.assertEqual(live._twelve(0.1 + 0.2), 0.3)
        self.assertEqual(live._twelve(1.00558659217877), 1.00558659218)
        self.assertEqual([live._twelve(x) for x in (None, True, "1", 0)], [None, True, "1", 0])

    def test_a_field_that_the_website_left_out_is_not_null(self):
        view = live._protocol("compound", "marked_read", "band")
        self.assertEqual(view([{"compound": {}, "pillar": {}}]), {"hf": None})
        self.assertEqual(view([{"compound": {"collateralRead": None}, "band": "x", "pillar": {}}]), {"hf": None, "marked_read": None, "band": "x"})

    def test_the_tally_of_verdicts(self):
        found = live.boundaries("tally", 4, StubLending())
        verdicts = [live.MorphoVerdict(101 * 10**10, 100 * 10**10, True)] * 4
        counts, over = live.tally(found, [{"ok": {"hf": 0.99}}, {"ok": {"hf": 1.0}}, {"ok": {"hf": None}}, {"error": "x"}], verdicts)
        self.assertEqual((counts["same_verdict"], counts["website_safe_contract_liquidatable"], counts["unexplained"]), (1, 1, 2))
        self.assertEqual(max(over.values()), 10_000)

    @needs_website
    @needs_lending
    def test_the_readers_that_the_product_serves_before_and_after_the_fix(self):
        published = {
            "before": "eac0eadb45eed4fd6176460b29a8c5284bc3c42c6dc818eb88537c3846ae817a",
            "current": "34c49bd8e82622d30b2724a2659a91d6b1d04b264aa9892a93da647e5102653f",
        }
        results = {name: live.compare(CLONE, LegacyLending(), revision=name) for name in published}
        for name, r in results.items():
            self.assertEqual((r["changed"], r["digest"]), ([], published[name]))
            self.assertEqual(r["morpho_boundary"]["unexplained"], 0)
            self.assertEqual(r["cases"]["compound_complete"]["website"]["hf"], 1.8)
            self.assertGreater(r["morpho_boundary"]["website_safe_contract_liquidatable"], 0)
        old, now = (results[name]["cases"] for name in ("before", "current"))
        self.assertEqual(old["compound_balance_unread"]["website"]["hf"], 0.9)
        self.assertIsNone(now["compound_balance_unread"]["website"]["hf"])
        self.assertEqual(now["compound_partial_list_is_kept"]["website"]["after_recovery"], 1.8)

    @needs_website
    @needs_lending
    def test_the_alert_check_uses_the_saved_value_or_says_partial_and_keeps_no_list(self):
        c = {name: x["website"] for name, x in live.compare(CLONE, LegacyLending(), runs=1)["cases"].items()}
        self.assertEqual(c["alert_state_nothing_answers"]["source"], "snapshot")
        self.assertEqual(c["alert_state_collateral_unread"], {"hf": 1.02, "source": "snapshot"})
        hidden = c["alert_state_healthy_chain_hides_the_unread_one"]
        self.assertIs(hidden["partial"], True)
        self.assertIs(hidden["fires"], False, "quiet, although the saved value is below the limit")
        self.assertIsNone(c["alert_compound_unread"]["stored"])
        self.assertEqual(c["alert_one_chain_unread"]["after_recovery"], 1.008)

    def test_the_alert_rule_view(self):
        def view(health, **rule):
            return live._alert_rule([{"health": health, "rule": rule}])

        health = {"healthFactor": 3, "source": "live"}
        self.assertEqual(view(health, fire=False), {"hf": 3, "source": "live", "fires": False})
        self.assertEqual(view({**health, "partial": True}, fire=True, reason="x"), {"hf": 3, "source": "live", "partial": True, "fires": True, "reason": "x"})
        self.assertEqual(view(None, fire=False, reason=None), {"hf": None, "source": None, "fires": False, "reason": None})

    @needs_lending
    def test_the_stub_and_the_old_module_build_the_same_cases(self):
        stub, real = ([c.steps for c in live.cases(x)] for x in (StubLending(), LegacyLending()))
        self.assertTrue(same(copy.deepcopy(stub), real))
