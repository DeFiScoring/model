"""The door to the Rust lending program. The programs here are stand-ins, so these tests prove the door and not the library.

The real program is checked by `python3 -m dsi_eval.coverage live`, as the README of the package says.
"""

import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from dsi_eval.core.canonical import same, sha256
from dsi_eval.coverage import __main__ as command
from dsi_eval.coverage import live, native_lending, pinned, program
from dsi_eval.coverage.live import INDEX_SCALE, Accrual, CometAsset, CometPosition, MorphoMarket, MorphoPosition
from dsi_eval.coverage.native_lending import DIGEST, MAX_ROWS, PROGRAM, NativeLending, from_environment
from tests.coverage.cases import Case
from tests.coverage.legacy_lending import StubLending
from tests.coverage.lending_program import SOURCE

EVAL = Path(__file__).resolve().parents[2]
WAD = 10**18
POSITIONS = [CometPosition(), CometPosition(principal=1900 * 10**6), CometPosition(principal=7, borrow_index=INDEX_SCALE + 1)]
MARKET = MorphoMarket(10**12, 9 * 10**17, 8 * WAD // 10)


class Door(Case):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()

    def program(self, fault="", source=None):
        path = self.folder / "program"
        path.write_text(source or SOURCE.format(python=sys.executable, root=str(EVAL), fault=fault))
        path.chmod(0o700)
        return path, sha256(path.read_bytes())

    def lending(self, fault="", **more):
        return NativeLending(*self.program(fault), **more)


class Answers(Door):
    def test_the_numbers_and_the_record(self):
        lending = self.lending()
        debts = [(v.debt, v.liquidatable) for v in lending.comet(POSITIONS)]
        self.assertEqual(debts, [(1000 * 10**6, False), (1900 * 10**6, True), (7, False)])
        accrual = Accrual(MARKET, 10**9, 86400, 9 * 10**16)
        ((after, debt),) = lending.morpho_accrued([accrual])
        # By hand: x = 86400 * 10**9 / 10**18, and the interest is 10**12 * (x + x**2 / 2 + x**3 / 6), rounded down.
        self.assertEqual(after, MorphoMarket(10**12 + 86_403_732, 9 * 10**17, MARKET.lltv))
        self.assertEqual(debt, 100_008_640_373 + 1)
        (verdict,) = lending.morpho([MorphoPosition(9 * 10**16, 10**12, 10**36, MARKET)])
        self.assertEqual((verdict.debt, verdict.limit, verdict.liquidatable), (10**11, 8 * 10**11, False))
        record = lending.record()
        self.assertEqual([(b["kind"], b["rows"]) for b in record["batches"]], [("comet", 3), ("morpho", 1), ("morpho", 1)])
        again = self.lending()
        again.comet(POSITIONS)
        self.assertEqual(again.record()["batches"][0], record["batches"][0])

    def test_the_exact_boundary(self):
        """One unit of debt more than the limit is liquidatable, and a debt equal to the limit is not."""
        market = MorphoMarket(10**12 - 1, 10**18 - 10**6, WAD // 2)  # one share is 10**-6 of a unit
        at, over = (MorphoPosition(shares, 2 * 10**6, 10**36, market) for shares in (10**12, 10**12 + 1))
        found = self.lending().morpho([at, over])
        self.assertEqual([(v.debt, v.limit, v.liquidatable) for v in found], [(10**6, 10**6, False), (10**6 + 1, 10**6, True)])

    def test_it_builds_the_same_cases_as_the_stub(self):
        self.assertTrue(same([c.steps for c in live.cases(StubLending())], [c.steps for c in live.cases(self.lending())]))

    def test_an_empty_batch_starts_nothing(self):
        lending = NativeLending(Path("/does/not/exist"), "0" * 64)
        self.assertEqual((lending.comet([]), lending.morpho([]), lending.morpho_accrued([]), lending.record()["batches"]), ([], [], [], []))

    def test_a_batch_of_twice_the_usual_size(self):
        accruals = [Accrual(MARKET, i, 12, 10**16 + i) for i in range(4000)]
        self.assertEqual(len(self.lending().morpho_accrued(accruals)), 4000)


class Refusals(Door):
    def test_every_wrong_answer_stops_the_run(self):
        codes = {
            "lending_answer_differs": ("debt_down", "verdict", "truth_as_number", "plain_number", "field_missing", "misordered", "capacity", "absorb", "unexpected_money"),
            "lending_answer_count": ("short", "long", "empty", "cut"),
            "lending_answer_refused": ("refused", "a_list"),
            "lending_answer_unreadable": ("not_json",),
            "lending_program_failed": ("exit",),
            "lending_answer_too_large": ("flood",),
        }
        for code, faults in codes.items():
            for fault in faults:
                with self.subTest(fault):
                    lending = self.lending(fault)
                    self.fails(code, lending.comet, POSITIONS, kind="failed")
                    self.assertEqual(lending.record()["batches"], [])

    def test_another_method_is_noticed(self):
        accrual = Accrual(MARKET, 10**9, 86400, 9 * 10**16)
        self.fails("lending_answer_differs", self.lending("no_interest").morpho_accrued, [accrual], kind="failed")
        self.fails("lending_answer_differs", self.lending("capacity").morpho_accrued, [accrual], kind="failed")

    def test_a_program_that_hangs(self):
        self.fails("lending_program_timeout", self.lending("hang", timeout_s=2).comet, POSITIONS, kind="failed")

    def test_the_program_file(self):
        path, digest = self.program()
        self.fails("lending_program_changed", NativeLending(path, "0" * 64).comet, POSITIONS, kind="drift")
        path.write_text(path.read_text() + "# changed\n")
        self.fails("lending_program_changed", NativeLending(path, digest).comet, POSITIONS, kind="drift")
        for missing in (self.folder, self.folder / "absent", Path(os.path.relpath(path))):
            self.fails("lending_program_missing", NativeLending(missing, digest).comet, POSITIONS, kind="unavailable")
        self.fails("lending_program_cannot_start", NativeLending(*self.program(source="#!/does/not/exist\n")).comet, POSITIONS, kind="unavailable")
        with mock.patch.object(program, "MAX_PROGRAM_BYTES", 10):
            self.fails("lending_program_too_large", self.lending().comet, POSITIONS, kind="failed")

    def test_questions_that_are_not_asked(self):
        with mock.patch.object(native_lending, "MAX_ROWS", len(POSITIONS)):
            self.assertEqual(len(self.lending().comet(POSITIONS)), len(POSITIONS))
        self.fails("lending_batch_too_large", self.lending().comet, [CometPosition(assets=())] * (MAX_ROWS + 1), kind="refused")
        for bad in (CometPosition(assets=(CometAsset(price=0),)), CometPosition(borrow_index=1)):
            self.fails("lending_question_not_checkable", self.lending().comet, [bad], kind="refused")
        self.fails("lending_question_not_checkable", self.lending().morpho, [MorphoPosition(1, 2**200, 2**200, MARKET)], kind="refused")


class Command(Door):
    def live(self, variables, answers=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"DSI_WEBSITE_REPO": str(self.folder), **variables}), redirect_stdout(out), redirect_stderr(err):
            for name in {PROGRAM, DIGEST} - variables.keys():
                os.environ.pop(name, None)
            with mock.patch.object(pinned.shutil, "which", return_value="x"), mock.patch.object(live, "ask_website", side_effect=answers):
                return command.main(["live", "before"]), out.getvalue(), err.getvalue()

    def test_the_command_reaches_the_program(self):
        path, digest = self.program()
        given = {PROGRAM: str(path), DIGEST: digest}

        def answers(*args):
            return [{"error": "invented"} for _ in args[-1]]

        code, out, err = self.live(given, answers)
        self.assertEqual(err, "")
        result = json.loads(out)
        self.assertEqual((code, len(result["changed"])), (1, 23), "a website that answers nothing is no agreement")
        self.assertEqual([(b["kind"], b["rows"]) for b in result["lending"]["batches"]], [("comet", 3), ("morpho", 2000), ("morpho", 2000)])
        self.assertEqual(result["lending"]["program_sha256"], digest)

    def test_the_exit_codes(self):
        path, digest = self.program("verdict")
        cases = (
            ({}, 6, "lending_reference_missing"),
            ({PROGRAM: "/does/not/exist", DIGEST: digest}, 6, "lending_program_missing"),
            ({PROGRAM: str(path), DIGEST: "0" * 64}, 4, "lending_program_changed"),
            ({PROGRAM: str(path), DIGEST: digest}, 1, "lending_answer_differs"),
            ({PROGRAM: str(path)}, 2, "lending_program_and_digest_are_needed"),
        )
        for variables, code, why in cases:
            with self.subTest(why):
                got, out, err = self.live(variables)
                self.assertEqual((got, out), (code, ""))
                self.assertIn(why, err)

    def test_a_program_needs_its_digest(self):
        self.assertIsNone(from_environment({}))
        for variables in ({PROGRAM: "/x"}, {DIGEST: "0" * 64}, {PROGRAM: "/x", DIGEST: "0" * 63}, {PROGRAM: "/x", DIGEST: "A" * 64}):
            self.fails("lending_program_and_digest_are_needed", from_environment, variables, kind="usage")
