"""The same input to the frozen JavaScript protocol and to this package. Skipped, and counted as skipped, without Node."""

import json
import unittest
from copy import deepcopy

from dsi_eval.core.prng import Rng
from dsi_eval.protocol import cli
from dsi_eval.protocol.contamination import scan
from dsi_eval.protocol.gates import approvable_digest, assess, dictionary_problems, evaluate_gate
from dsi_eval.protocol.holdout import registry_problems
from dsi_eval.protocol.record import record
from dsi_eval.protocol.split import assign_splits
from dsi_eval.protocol.stages import assess_stage, criteria_digest, register, stage_evidence
from dsi_eval.protocol.suite import development_digest, development_records, families, manifest_problems, suite
from dsi_eval.protocol.zones import ZONES, hidden_siblings, zone_of
from tests import legacy

from .helpers import NOW, accepted_dictionary, case, cut, dictionary, material, put, rework, words, world
from .test_stages import BASE, T0, T1, T2, subject

HERE = "evaluation/protocol/"


def old(module, export, *args):
    return legacy.one(f"{HERE}{module}.mjs", export, *args)


def old_many(module, export, argument_lists):
    return [r.get("ok", r.get("error")) for r in legacy.call([{"module": f"{HERE}{module}.mjs", "export": export, "args": list(a)} for a in argument_lists], 300)]


@unittest.skipUnless(legacy.available(), "needs Node and the legacy tree")
class Legacy(unittest.TestCase):
    maxDiff = 2000

    def test_the_suite_with_its_answers_is_the_same(self):
        s = legacy.one(f"{HERE}suite.mjs", "suite")
        self.assertEqual(json.dumps([s["manifest"], s["tasks"], s["answers"]]), json.dumps([suite().manifest, suite().tasks, suite().answers]))
        self.assertEqual(old("suite", "developmentRecords"), development_records())
        self.assertEqual(old("suite", "developmentDigest"), development_digest())
        self.assertEqual(old("stages", "criteriaDigest"), criteria_digest())

    def test_every_family_makes_the_same_instances_and_answers(self):
        """Two instances of each case beyond the suite, through both oracles of both languages."""
        for category, members in families().items():
            calls, mine = [], []
            for n, f in enumerate(members):
                for i in range(f.count):
                    x = f.make(Rng(f"legacy:{f.family}"), i)
                    mine += [f.reference(x), f.check(x)]
                    module = f"{HERE}eval-answers/families/{category}.mjs"
                    calls += [{"module": module, "export": "default", "then": [[str(n), None], [oracle, [x]]]} for oracle in ("reference", "check")]
            self.assertEqual([r.get("ok", r) for r in legacy.call(calls)], mine, category)

    def test_scans_are_the_same(self):
        _, given, _ = material()
        answers = suite().answers["answers"]
        cyrillic = {"text": "s\u0430me text \u043ever h\u0435re", "code": ["const a = `x ${b} y`; /* c */ let q = 'it\\'s'; // end"]}
        leaks = [json.dumps(answers[60]["expected"]), list(answers[2]["reference"].values())[0], development_records()[50]["prompt"], '{"n":1e400} [1,2', "\u4f60\u597d", ""]
        inputs = [
            {"cases": []},
            {"cases": None},
            {"cases": [case("a", "development", **cyrillic), case("b", "heldout", **cyrillic)]},
            {"cases": [case("a", "development"), case("a", "heldout")]},
            {"cases": [case("a", "heldout"), case("b", "heldout", text=words("a")), case("c", "heldout", lineage="lin-a")]},
            {**given, "corpora": [{"id": "x", "text": given["answers"][0]["canary"].upper()}, {"id": "y", "text": given["cases"][-1]["text"]}]},
            {**given, "answers": given["answers"][:-3]},
            {"cases": development_records(), "answers": answers, "corpora": [{"id": f"c{i}", "text": text} for i, text in enumerate(leaks)]},
        ]
        self.assertEqual(old_many("contamination", "scan", [[x] for x in inputs]), [scan(**x) for x in inputs])

    def test_splits_and_siblings_are_the_same(self):
        cases = [case(f"c{i}", "x", as_of=f"2026-0{1 + i % 5}-01T00:00:00Z", family=f"f{i % 7}", lineage=f"l{i % 11}") for i in range(20)]
        self.assertEqual(old("split", "assignSplits", cases, {"cutoff": "2026-03-01T00:00:00Z"}), assign_splits(cases, cutoff="2026-03-01T00:00:00Z"))
        self.assertEqual(old("zones", "hiddenSiblings", cases), hidden_siblings(cases))
        self.assertEqual(legacy.call([{"module": f"{HERE}zones.mjs", "export": "ZONES"}])[0]["ok"], dict(ZONES))

    def test_zones_of_paths_are_the_same(self):
        paths = ["evaluation/a", "test/evaluation/a", "a/eval-answers/b", "x/BLIND/y", "answer-key", "a/answer-key/b", "tools/intel/replay/data/x", "src/a", "evaluation"]
        self.assertEqual(old_many("zones", "zoneOf", [[p] for p in paths]), [zone_of(p) for p in paths])
        self.assertIsNone(old("zones", "zoneOf", "a/eval_answers/b"))  # the one difference: the underscore form is caught here

    def test_manifest_registry_and_dictionary_problems_are_the_same(self):
        manifests = []
        for change in (put("slots", 0, "status", value="empty"), put("slots", 1, "oracle_owner", value=""), put("allocation", value={}), put("slots", 3, "id", value="eng-001")):
            m = deepcopy(suite().manifest)
            change(m)
            manifests.append(m)
        self.assertEqual(old_many("suite", "manifestProblems", [[m] for m in manifests]), [manifest_problems(m) for m in manifests])

        registries = []
        entry = ("entries", 0)
        for change in (
            put("status", value="x"),
            put(*entry, "id", value="q"),
            put(*entry, "kind", value="security"),
            put("closed_at", value=None),
            put("custodian_role", value="builder"),
        ):
            r = deepcopy(material()[0])
            change(r)
            registries.append(r)
        self.assertEqual(old_many("holdout", "registryProblems", [[r] for r in registries]), [registry_problems(r) for r in registries])

        dictionaries = [dictionary(), accepted_dictionary()]
        gate = ("gate_sets", "supervised", 0)
        for change in (
            put(*gate, "target", value=0.1),
            put(*gate, "rule", value="all_pass"),
            cut(*gate),
            cut(*gate, "min_families"),
            put("levels", 0, "attestations", value=[]),
            put("prerequisites", value=[]),
        ):
            dictionaries.append(accepted_dictionary(change))
        self.assertEqual(old_many("gates", "dictionaryProblems", [[d] for d in dictionaries]), [dictionary_problems(d) for d in dictionaries])
        self.assertEqual(old("gates", "approvableDigest", dictionaries[1]), approvable_digest(dictionaries[1]))

    def test_gate_outcomes_are_the_same(self):
        g, asks = Rng("gates"), []
        for _ in range(120):
            rule = g.pick(["rate_min", "rate_max", "all_pass", "zero_count"])
            gate = {"metric": "m", "rule": rule, "target": {"all_pass": 1, "zero_count": 0}.get(rule, g.int(1, 19) / 20), "min_families": g.int(1, 80)}
            counting, n = rule in ("rate_max", "zero_count"), g.int(1, 120)
            result = {"count": 0} if counting else {"outcome": "pass"}
            rows = [{"case": f"c{i}", "family": f"f{g.int(0, n)}", **result} for i in range(n)]
            for _ in range(g.int(0, 3)):
                g.pick(rows).update({"count": g.pick([None, 1, 2])} if counting else {"outcome": g.pick(["fail", "missing", "abstained", "not_accepted"])})
            asks.append((gate, rows, {"accepted_only": g.int(0, 1) == 1}))
        self.assertEqual(old_many("gates", "evaluateGate", asks), [evaluate_gate(gate, rows, **options) for gate, rows, options in asks])

    def test_assessments_are_the_same(self):
        calc = ("evidence", "rows", "mandatory_domain_calculation_correctness")
        worlds = [
            world(),
            world(dictionary()),
            rework(put(*calc, 5, "outcome", value="fail")),
            rework(cut(*calc, 3)),
            rework(put("evidence", "operator", value="builder")),
            rework(put("now", value="2027-01-01T00:00:00Z")),
            rework(put("registry", "entries", 0, "status", value="used")),
            {**world(), "attestations": {}},
            {**world(), "scope": " "},
            {**world(), "level": "L4"},
        ]

        def as_legacy(w):
            return {("developmentDigest" if k == "development_digest" else k): v for k, v in w.items()}

        self.assertEqual(old_many("gates", "assess", [[as_legacy(w)] for w in worlds]), [assess(w) for w in worlds])

    def test_stage_assessments_and_records_are_the_same(self):
        tasks = [{"task": f"t{i}", "family": f"f{i}", "classes": [], "not_applicable": []} for i in range(10)]
        registration = register(stage=2, runs={"baseline": tasks}, registered_by="custodian", registered_at=T0)
        self.assertEqual(old("stages", "register", {"stage": 2, "runs": {"baseline": tasks}, "registered_by": "custodian", "registered_at": T0}), registration)
        body = {
            "stage": 2, "subject": subject(), "registration_digest": registration["digest"], "source": "measured", "split": "heldout", "contamination_digest": None,
            "measured_from": T1, "measured_at": T2, "operator": "operator", "evaluator": "evaluator", "builders": ["builder"], "attachments": {}, "comparison": None,
            "runs": {"baseline": [{"task": f"t{i}", "outcome": "pass" if i < 8 else "fail", "checks": {}} for i in range(9)]},
        }  # fmt: skip
        evidence = stage_evidence(body)
        self.assertEqual(old("stages", "stageEvidence", body), evidence)
        mine, asks = [], []
        for over in (
            {},
            {"evidence": evidence, "registration": registration},
            {"evidence": evidence},
            {"evidence": evidence, "registration": registration, "open_prerequisites": [47]},
        ):
            given = {"open_prerequisites": [], "now": NOW, **over}
            asks.append((2, given))
            mine.append(assess_stage(2, **given))
        self.assertEqual(old_many("stages", "assessStage", asks), mine)
        self.assertEqual(old("record", "record", BASE), record(**BASE))

    def test_the_schemas_find_the_same_problems(self):
        answers, tasks = deepcopy(suite().answers), deepcopy(suite().tasks)
        next(a for a in answers["answers"] if a["type"] == "repair")["f2p"] = {}
        del tasks["tasks"][0]["prompt"]
        for kind, document in (("answers", answers), ("tasks", tasks)):
            theirs = old("cli", "schemaProblems", kind, document)
            self.assertTrue(theirs)
            self.assertEqual(sorted(cli.schema_problems(kind, document)), sorted(theirs))
