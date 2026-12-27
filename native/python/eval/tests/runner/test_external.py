"""The three frozen anomaly sets, their scorer, and the door to the classifier."""

import json
import re
import sys
import unittest

from dsi_eval.core.canonical import digest
from dsi_eval.core.errors import ROOT
from dsi_eval.core.prng import Rng
from dsi_eval.core.times import contract_ms
from dsi_eval.runner.answers import load
from dsi_eval.runner.external.detector import process_detector, score_set
from dsi_eval.runner.external.scoring import score_tape, summarize
from dsi_eval.runner.external.tape import TICK, Case, iso, subject_key
from dsi_eval.runner.process import ProcessFailure
from tests import legacy

FIFTH, SIXTH, SEVENTH = (load(f"anomalies_{n}") for n in ("fifth", "sixth", "seventh"))
LABEL_KEYS = ("labels", "unscored", "tolerated", "family", "seed")


def recorded(name):
    return json.loads((ROOT / f"evaluation/runner/external/anomalies-{name}.first-score.v1.json").read_text("utf-8"))["scores"]


def ticks(exam):
    return range(contract_ms(exam["start"]) + TICK, contract_ms(exam["end"]) + 1, TICK)


def verdicts(exam, category):
    """One verdict for every market and tick: category(subject, ms)."""
    subjects = [subject_key(m) for m in ("market.one", "market.two")]
    return [{"subject": s, "at": iso(at), "category": category(s, at)} for s in subjects for at in ticks(exam)]


def label_at(exam, subject, at):
    return next((x for x in exam["labels"] if x["subject"] == subject and contract_ms(x["from"]) < at <= contract_ms(x["to"])), None)


class Sets(unittest.TestCase):
    def frozen(self, module, count, seed, set_digest):
        self.assertEqual((len(module.CASES), module.set_digest()), (count, set_digest))
        for c in module.CASES:
            if c.seed != seed:
                continue
            exam = module.build(c).record()
            ids = [r["id"] for r in exam["records"]]
            self.assertEqual(len(set(ids)), len(ids), c.family)
            for r in exam["records"]:
                self.assertLessEqual(contract_ms(r["effective_at"]), contract_ms(r["first_known_at"]))
                self.assertLessEqual(contract_ms(r["collected_at"]), contract_ms(r["first_known_at"]))
            yield c, exam

    def test_the_fifth_set_is_frozen_valid_and_consistent(self):
        for c, exam in self.frozen(FIFTH, 90, 71, "42216dc07bb1051664458bdb2cfbf6e34817bf034235c557467436477449dfda"):
            for x in exam["labels"]:
                begin, end = contract_ms(x["from"]), contract_ms(x["to"])
                self.assertTrue(contract_ms(exam["start"]) <= begin < end <= contract_ms(exam["end"]))
            self.assertEqual(not exam["labels"], c.family.startswith("quiet_"))

    def rewards(self, module, exam, family):
        """The right verdict everywhere gives everything, and a wrong one gives nothing."""

        def expected(s, at):
            label = label_at(exam, s, at)
            return label["accept"][0] if label else "none"

        good = score_tape(exam, verdicts(exam, expected))
        self.assertTrue(all(x["found"] and x["right"] == x["ticks"] for x in good["labels"]) and good["alarms"] == 0, family)
        bad = score_tape(exam, verdicts(exam, lambda s, at: "model_revision" if label_at(exam, s, at) else "chain_incident"))
        self.assertTrue(all(not x["found"] and x["right"] == 0 for x in bad["labels"]) and bad["alarms"] == bad["quiet"], family)

    def test_the_sixth_set_is_frozen_valid_and_its_scorer_rewards_the_right_verdict_only(self):
        for c, exam in self.frozen(SIXTH, 78, 81, "195d58a8bca45c4259be71c58576a07348de2be54f906ada2cbd1011a4343f84"):
            self.rewards(SIXTH, exam, c.family)
        rows = [(s["set_digest"][:8], s["incident_families_all_found"]["k"], s["quiet_ticks"]["alarms"]) for s in recorded("sixth")]
        self.assertEqual(rows, [("195d58a8", 13, 114), ("195d58a8", 13, 10)])

    def test_the_seventh_set_is_frozen_valid_and_its_scorer_rewards_the_right_verdict_only(self):
        for c, exam in self.frozen(SEVENTH, 54, 91, "f38dacd60d8fe1d53739d55ff8ad1a4f98d813fe2c76836bda3b4846c3e32b19"):
            self.rewards(SEVENTH, exam, c.family)
        rows = [(s["set_digest"][:8], s["incident_families_all_found"]["k"], s["quiet_ticks"]["alarms"]) for s in recorded("seventh")]
        self.assertEqual(rows, [("f38dacd6", 6, 46), ("f38dacd6", 6, 40), ("f38dacd6", 9, 0)])

    def test_a_replaced_block_never_comes_back_under_its_old_hash(self):
        for family in ("five_blocks_replaced", "quiet_deep_readings"):
            records = FIFTH.build(Case(family, 71)).tape["records"]
            reorg = next(r for r in records if r.get("event") == "reorg")
            gone = [r for r in records if r["type"] == "observation" and r["block"]["hash"] in reorg["orphaned"]]
            self.assertEqual([r for r in gone if r["collected_at"] > reorg["first_known_at"]], [])
            self.assertEqual(bool(gone), family == "five_blocks_replaced")

    def test_the_recorded_first_score_belongs_to_the_frozen_set(self):
        for s in recorded("fifth"):
            self.assertEqual(s["set_digest"], "42216dc07bb1051664458bdb2cfbf6e34817bf034235c557467436477449dfda")
            self.assertIsNotNone(re.fullmatch("[0-9a-f]{40}", s["subject_commit"]))
            self.assertEqual((s["incident_families_all_found"]["k"], s["incident_families_all_found"]["n"]), (19, 20))

    def test_the_fast_digest_of_an_exam_is_the_canonical_one(self):
        for module in (FIFTH, SIXTH, SEVENTH):
            for c in module.CASES[:: len(module.CASES) // 4]:
                exam = module.build(c)
                self.assertEqual(exam.digest(), digest(exam.record()))
        odd = FIFTH.build(FIFTH.CASES[0])
        odd.tape["note"] = "é\u2028"
        self.assertEqual(odd.digest(), digest(odd.record()))

    def test_an_unknown_case_is_refused(self):
        with self.assertRaises(TypeError):
            FIFTH.build(Case("crash", 99))


class Scorer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exam = FIFTH.build(Case("crash", 71)).record()

    def all(self, inside, outside):
        first = self.exam["labels"][0]
        a, b = contract_ms(first["from"]), contract_ms(first["to"])
        return verdicts(self.exam, lambda _s, at: inside if a < at <= b else outside)

    def test_the_scorer_rewards_the_right_verdict_only(self):
        right = score_tape(self.exam, self.all("legitimate_change", "none"))
        rows = [(x["found"], x["latency"], x["ticks"], x["right"], x["wrong"]) for x in right["labels"]]
        self.assertEqual((rows, right["alarms"], right["abstained"], right["unheard"]), ([(True, 0, 3, 3, 0)] * 2, 0, 0, 0))
        wrong = score_tape(self.exam, self.all("provider_incident", "chain_incident"))
        self.assertTrue(all(not x["found"] and x["wrong"] == 3 for x in wrong["labels"]))
        self.assertEqual(wrong["alarms"], wrong["quiet"])
        self.assertGreater(wrong["quiet"], 100)
        shy = score_tape(self.exam, self.all("unknown", "unknown"))
        self.assertEqual(([x["abstained"] for x in shy["labels"]], shy["alarms"], shy["abstained"]), ([3, 3], 0, shy["quiet"]))
        silent = score_tape(self.exam, [])
        self.assertEqual((silent["unheard"], [x["missed"] for x in silent["labels"]]), (silent["quiet"], [3, 3]))
        # A later restatement does not replace the first verdict.
        self.assertEqual(score_tape(self.exam, [*self.all("none", "none"), *self.all("unknown", "unknown")])["abstained"], 0)
        s = FIFTH.summarize([{"family": "crash", "score": right}, {"family": "quiet_plain", "score": {**silent, "labels": []}}])
        self.assertEqual((s["incident_families_all_found"]["k"], s["quiet_ticks"]["unheard"], len(s["by_family"])), (1, silent["quiet"], len(FIFTH.FAMILIES)))

    def test_a_tolerated_verdict_is_no_alarm_and_only_where_it_is_tolerated(self):
        subject = subject_key("market.one")
        a, b = self.exam["start"], iso(contract_ms(self.exam["start"]) + 5 * TICK)
        exam = {**self.exam, "labels": [], "tolerated": [{"subject": subject, "from": a, "to": b, "accept": ["provider_incident"]}], "unscored": []}
        s = score_tape(exam, verdicts(exam, lambda *_: "provider_incident"))
        self.assertEqual(s["tolerated"], 5 + 12)
        self.assertEqual(s["alarms"], s["quiet"] - 17)
        self.assertEqual(summarize(["f"], [{"family": "f", "score": s}], strict_quiet=True)["quiet_families_without_alarm_or_abstention"]["k"], 0)


class Door(unittest.TestCase):
    ONE = (Case("crash", 71),)

    def score(self, detector, cases=ONE):
        return score_set(cases=cases, build=FIFTH.build, summarize=FIFTH.summarize, detector=detector)

    def test_without_a_classifier_there_is_no_score_of_any_kind(self):
        r = self.score(None)
        self.assertEqual((r["state"], r["reason"]), ("unavailable", "detector_not_connected"))
        self.assertNotIn("incident_families_all_found", r)
        self.assertNotIn("digest", r)

    def test_the_classifier_sees_the_tape_and_no_expected_answer(self):
        seen = []

        def stub(tape):
            seen.append(tape)
            return {"digest": digest("stub"), "events": [{"kind": "note"}]}

        for module in (FIFTH, SIXTH, SEVENTH):
            r = score_set(cases=module.CASES[:2], build=module.build, summarize=module.summarize, detector=stub)
            self.assertEqual(r["incident_families_all_found"]["k"], 0)
        for tape in seen:
            self.assertEqual(set(tape), {"schema", "network", "start", "end", "calibration", "records"})
            self.assertFalse(any(k in r for r in tape["records"] for k in LABEL_KEYS))
        # No name of a family is anywhere in a tape, either.
        for module in (FIFTH, SIXTH, SEVENTH):
            for c in module.CASES[:: len(module.FAMILIES) // 3]:
                self.assertNotIn(c.family, json.dumps(module.build(c).tape))

    def test_a_failing_or_malformed_classifier_gives_no_score(self):
        ok, event = {"digest": digest(1)}, {"kind": "verdict", "subject": "s", "at": "2026-01-01T00:00:00Z", "category": "none"}
        for answer in (
            None,
            {},
            {**ok, "events": None},
            {"digest": "x", "events": []},
            {**ok, "events": [None]},
            {**ok, "events": [{**event, "at": "soon"}]},
            {**ok, "events": [{**event, "category": None}]},
        ):
            r = self.score(lambda _tape, a=answer: a)
            self.assertEqual((r["state"], r["reason"]), ("failed", "tool_output"))

        def late(_tape):
            raise ProcessFailure("tool_timeout")

        self.assertEqual(self.score(late)["reason"], "tool_timeout")

    def test_the_classifier_runs_as_a_local_process(self):
        code = "import json,sys; r=json.load(sys.stdin); print(json.dumps({'digest':'0'*64,'events':[{'kind':'verdict','subject':'s','at':r['scenario']['end'],'category':r['estimator']}]}))"
        self.assertEqual(self.score(process_detector([sys.executable, "-I", "-c", code]))["schema"], "dsi.external-score/1")
        self.assertEqual(self.score(process_detector(["/no/such/program"]))["reason"], "tool_unavailable")


@unittest.skipUnless(legacy.available(), "needs the JavaScript reference")
class SameAsBefore(unittest.TestCase):
    def test_every_record_has_the_form_that_the_classifier_accepts(self):
        for module in (FIFTH, SIXTH, SEVENTH):
            records = [r for family in module.FAMILIES for r in module.build(Case(family, module.CASES[0].seed)).tape["records"]]
            calls = [{"module": "src/domain/anomalies/observation.mjs", "export": "recordProblem", "args": [r]} for r in records]
            self.assertEqual({json.dumps(r) for r in legacy.call(calls)}, {'{"ok": null}'})

    def test_the_scorer_agrees_with_the_reference_on_random_verdicts(self):
        r = Rng("scorer")
        kinds = ("none", "unknown", "insufficient_evidence", "legitimate_change", "provider_incident", "chain_incident")
        for name, module in (("fifth", FIFTH), ("sixth", SIXTH), ("seventh", SEVENTH)):
            path, rows = f"evaluation/runner/external/anomalies-{name}.mjs", []
            for c in module.CASES[:: len(module.CASES) // 6]:
                exam = module.build(c).record()
                given = [v for v in verdicts(exam, lambda *_: r.pick(kinds)) if r.unit() > 0.1]
                rows.append({"family": c.family, "seed": c.seed, "score": score_tape(exam, given)})
                old = legacy.one(path, "build", {"family": c.family, "seed": c.seed})
                self.assertEqual(digest(old), digest(exam))
                # The reference lists alarm kinds by the first appearance of a market, and the fifth set had no tolerated verdicts.
                found = {"tolerated": 0, **legacy.one(path, "scoreTape", old, given)}
                self.assertEqual(*({**x, "alarm_kinds": sorted(x["alarm_kinds"])} for x in (rows[-1]["score"], found)), c.family)
            self.assertEqual(digest(module.summarize(rows)), digest(legacy.one(path, "summarize", rows)))
