"""The comparison of a chain source with the website. The source here is a stand-in, so these tests say nothing about the Rust one.

`python3 -m dsi_eval.coverage chain` runs the real program, as the README of the package says.
"""

import copy
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from dsi_eval.core.canonical import digest, is_digest, sha256
from dsi_eval.coverage import __main__ as command
from dsi_eval.coverage import chain
from dsi_eval.coverage.chain_story import NETWORKS, stages
from dsi_eval.coverage.program import Program
from tests.coverage.cases import Case
from tests.coverage.chain_source import SOURCE
from tests.coverage.test_website import CLONE, needs_website

IDS = ["eip155:1", "bip122:000000000019d6689c085ae165831e93", "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"]
IDS += [f"eip155:{n}" for n in (42161, 10, 8453, 137, 43114, 56)]
BLOCKED = {"decision": "blocked", "effective_source": "none", "reason": "no_cloudflare_native_source"}
FIRST = {"decision": "candidate-only", "effective_source": "fixture", "reason": "candidate_not_admitted"}
PROFILES = {
    "record": {"path": "docs/decisions/cloudflare-network-admission.json", "revision": "2026-12-16.1", "policy": "cloudflare-strict-source"},
    "networks": [{"network": n, "name": n, **(BLOCKED if i else FIRST)} for i, n in enumerate(IDS)],
}


class Door(Case):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.folder = Path(made.name)

    def program(self, fault="", profiles=PROFILES, **more):
        path = self.folder / "program"
        path.unlink(missing_ok=True)
        path.write_text(SOURCE.format(python=sys.executable, fault=fault, profiles=profiles))
        path.chmod(0o700)
        return Program("chain", path, sha256(path.read_bytes()), **more)


class WithTheWebsite(Door):
    def compare(self, fault="", **more):
        return chain.compare(CLONE, self.program(fault), **more)

    @needs_website
    def test_both_revisions(self):
        for revision, theirs, older in (("before", "2026-12-16.1", False), ("current", "2026-12-23.1", True)):
            with self.subTest(revision):
                r = self.compare(revision=revision)
                # Four networks with five states each. Bitcoin has no final block, so four of 17 checks do not apply to it.
                self.assertEqual((r["kit"]["stages"], r["kit"]["checks"], r["kit"]["failed"]), (20, 3 * 5 * 17 + 5 * 13, []))
                self.assertEqual((r["questions"]["asked"], r["questions"]["differ"]), (97, []))
                self.assertEqual(r["admission"], {"networks": 9, "differ": [], "record_revision": {"rust": "2026-12-16.1", "website": theirs}, "rust_record_is_older": older})
                self.assertEqual(chain.problems(r), 0)
                self.assertEqual(r, self.compare(revision=revision))

    @needs_website
    def test_each_wrong_source_is_noticed(self):
        # (failed checks of the website's kit, differing questions). The kit alone misses three of these mistakes.
        wanted = {"a_replaced_block": (0, 20), "an_older_head": (0, 3), "a_shorter_list": (0, 4), "one_log_less": (20, 0), "answers_after_a_halt": (45, 15)}
        for fault, counts in wanted.items():
            with self.subTest(fault):
                r = self.compare(fault)
                self.assertEqual((len(r["kit"]["failed"]), len(r["questions"]["differ"])), counts)
                self.assertEqual(chain.problems(r), sum(counts))

    @needs_website
    def test_a_changed_website_file_stops_the_run(self):
        for name in chain.load_lock()["revisions"]["current"]["files"]:
            lock = chain.load_lock()
            lock["revisions"]["current"]["files"][name] = "0" * 64
            with self.subTest(name), mock.patch.object(chain, "load_lock", return_value=lock):
                self.fails("digest_mismatch", self.compare, kind="drift")

    @needs_website
    def test_a_program_that_breaks_the_form(self):
        codes = {
            "chain_answer_count": "one_line_less",
            "chain_answer_unreadable": "not_json",
            "chain_source_refused": "refused",
            "chain_error_not_in_the_closed_set": "another_code",
        }
        for code, fault in {**codes, "chain_source_refused": "one_answer_less"}.items():
            with self.subTest(fault):
                self.fails(code, self.compare, fault, kind="failed")
        self.fails("chain_source_refused", self.compare, "refused", kind="failed")
        self.fails("chain_program_timeout", chain.compare, CLONE, self.program("hang", timeout_s=1), kind="failed")

    @needs_website
    def test_the_command(self):
        program = self.program()
        good = {chain.PROGRAM: str(program.path), chain.DIGEST: program.sha256, "DSI_WEBSITE_REPO": CLONE}
        cases = (
            (good, 0, ""),
            ({**good, chain.DIGEST: "0" * 64}, 4, "chain_program_changed"),
            ({**good, chain.PROGRAM: "/does/not/exist"}, 6, "chain_program_missing"),
            ({"DSI_WEBSITE_REPO": CLONE}, 6, "chain_program_missing"),
            ({**good, "DSI_WEBSITE_REPO": "/does/not/exist"}, 6, "website_clone_missing"),
            ({chain.PROGRAM: str(program.path), "DSI_WEBSITE_REPO": CLONE}, 2, "chain_program_and_digest_are_needed"),
        )
        for variables, code, why in cases:
            out, err = io.StringIO(), io.StringIO()
            clean = {k: v for k, v in os.environ.items() if k not in (chain.PROGRAM, chain.DIGEST, "DSI_WEBSITE_REPO")}
            with self.subTest(why), mock.patch.dict(os.environ, {**clean, **variables}, clear=True), redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(command.main(["chain"]), code)
            self.assertIn(why, err.getvalue())
            self.assertEqual(bool(out.getvalue()), code == 0, "a run that did not happen prints no result")
        wrong = self.program("an_older_head")
        with mock.patch.dict(os.environ, {**good, chain.DIGEST: wrong.sha256}), redirect_stdout(io.StringIO()):
            self.assertEqual(command.main(["chain", "before"]), 1)


class Parts(Door):
    def test_a_kit_that_never_stops_asking(self):
        def restless(*_):
            restless.n += 1
            return [{"ok": {"checks": [], "replies": [], "unrecorded": [json.dumps(["getBlock", {"block": restless.n}])]}}] * 47

        restless.n = 0
        rows = [s for n in NETWORKS for s in stages(n)]
        jobs = sum(bool(s.kit) for s in rows) + sum(bool(s.expected) for s in rows)
        self.assertLessEqual(jobs, 47)
        with mock.patch.object(chain, "ask_website", side_effect=lambda *a: restless(*a)[:jobs]):
            self.fails("website_kit_keeps_asking", chain._run_kit, self.folder, chain.load_lock()["revisions"]["current"], chain.Source(self.program()), rows, kind="failed")

    def test_a_kit_that_fails_or_answers_too_little(self):
        rows = stages(NETWORKS[0])
        jobs = sum(bool(x.kit) + bool(x.expected) for x in rows)
        for found in ([], [{"error": "invented"}] * jobs):
            with self.subTest(found), mock.patch.object(chain, "ask_website", return_value=found):
                self.fails("website_kit_failed", chain._run_kit, self.folder, chain.load_lock()["revisions"]["current"], chain.Source(self.program()), rows, kind="failed")

    def test_a_folder_is_no_program(self):
        self.fails("chain_program_missing", Program("chain", self.folder, "0" * 64).run, b"", max_output=1, kind="unavailable")

    def test_unknown_revisions(self):
        self.fails("unknown_lock", chain.compare, CLONE, self.program(), revision="latest", kind="usage")

    def test_the_names_of_networks(self):
        genesis = {"value": "0" * 40}
        rows = {
            "eip155:10": {"slug": "x", "family": "op-stack", "chain_id": {"value": 10}},
            "bip122:" + "0" * 32: {"slug": "bitcoin", "family": "bitcoin", "genesis": genesis},
            "solana:" + "0" * 32: {"slug": "solana", "family": "solana", "genesis": genesis},
        }
        for name, row in rows.items():
            self.assertEqual(chain.caip(row), name)
        # Aptos calls itself 1, which is Ethereum in EIP-155.
        others = [{"slug": "aptos", "family": "aptos", "chain_id": {"value": 1}}, {"slug": "monad", "family": "evm-l1", "chain_id": {"value": None}}]
        for row in [*others, {"slug": "bitcoin", "family": "bitcoin", "genesis": None}, {"slug": "near", "genesis": genesis}, {}]:
            self.assertIsNone(chain.caip(row))

    def test_admissions(self):
        ether = {"slug": "ethereum", "family": "evm-l1", "chain_id": {"value": 1}, **FIRST}
        profiles = {**PROFILES, "networks": PROFILES["networks"][:1]}
        record = {"revision": "2026-12-16.1", "policy": {"id": "cloudflare-strict-source"}, "production": [ether]}
        self.assertEqual(chain.admissions(profiles, record)["differ"], [])
        for key in FIRST:
            changed = copy.deepcopy(record)
            changed["production"][0][key] = "admitted"
            self.assertEqual(chain.admissions(profiles, changed)["differ"], [f"eip155:1:{key}"])
        self.assertEqual(chain.admissions(profiles, {**record, "production": []})["differ"], ["eip155:1:absent"])
        self.assertEqual(chain.admissions(profiles, {**record, "production": [ether, ether]})["differ"], ["eip155:1:twice"])
        self.assertEqual(chain.admissions(profiles, {**record, "policy": {"id": "other"}})["differ"], ["record"])
        moved = {**profiles, "record": {**profiles["record"], "path": "docs/other.json"}}
        self.assertEqual(chain.admissions(moved, record)["differ"], ["record"])

    def test_the_lock(self):
        lock = chain.load_lock()
        self.assertEqual(sorted(lock["revisions"]), ["before", "current"])
        for r in lock["revisions"].values():
            self.assertTrue(len(r["commit"]) == 40 and all(map(is_digest, r["files"].values())) and is_digest(digest(r)))
