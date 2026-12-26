"""Whole reports of the port and of the old code, compared by digest. Temporary: it goes at cutover (#110).

`tests/legacy.py` can pass values but no functions, and these reports need a scoring function. The script below runs
the old modules with the old table engine and the old integer reference, on inputs that this side made.
"""

import json
import subprocess
import unittest
from copy import deepcopy

from dsi_eval.core.canonical import canonical, digest
from dsi_eval.core.errors import ROOT
from dsi_eval.core.prng import Rng
from dsi_eval.finance.compare import compare_all
from dsi_eval.finance.packet import governance_packet
from dsi_eval.finance.point_in_time import observation_problems, reconstruct
from dsi_eval.finance.replay import manifest_diff, manifest_problems, replay
from dsi_eval.finance.robustness import boundary_cases, mutants, mutation_report, sensitivity, subject_of, version_stability
from dsi_eval.finance.table_model import evaluate, model_problems
from dsi_eval.finance.walk_forward import auc, brier, survivorship_gaps, walk_forward
from tests import legacy
from tests.finance import test_walk_forward as wf
from tests.finance.fixtures import COHORT, FIELDS, METRICS, MODEL, UNITS, member, obs, observations, reference, repin, setup
from tests.finance.test_replay import BASE, CASES, EQUIVALENT, LIMITS, OLD, READY, study

V = "src/validation/"
_SCRIPT = """
const at=(p)=>import(new URL(p,'file://'+process.cwd()+'/').href);
const [R,T,M,W,P,F,C]=await Promise.all(['src/validation/replay.mjs','src/validation/table-model.mjs','src/validation/robustness.mjs','src/validation/walk-forward.mjs','src/validation/packet.mjs','test/validation/fixtures.mjs','src/validation/kernel/canonical.mjs'].map(at));
const results=(m,cases)=>Object.fromEntries(cases.map((c)=>[c.id,T.evaluate(m,c)]));
const constant=(p)=>Object.fromEntries(Object.entries(p).map(([k,v])=>[k,()=>v]));
const ops={
  replay:(q)=>R.replay(q.manifest,q.artifacts,{run:T.evaluate,reference:F.reference}),
  mutation:(q)=>M.mutationReport(q.model,T.evaluate,q.cases,{units:q.units,equivalent:q.equivalent}),
  sensitivity:(q)=>M.sensitivity(q.model,T.evaluate,q.cases,{units:q.units,directions:q.directions}),
  stability:(q)=>M.versionStability(results(q.a,q.cases),results(q.b,q.cases),q.limits,{from:q.before,to:q.after}),
  walk:(q)=>W.walkForward({...q,predictors:constant(q.predictors)}),
  packet:(q)=>P.governancePacket(q),
};
let text='';for await(const c of process.stdin)text+=c;
process.stdout.write(JSON.stringify(JSON.parse(text).map(({op,q})=>C.canonicalJson(ops[op](q)))));
"""


def old_reports(rows):
    argv = ["node", "--no-warnings", "--input-type=module", "-e", _SCRIPT]
    run = subprocess.run(argv, input=json.dumps([{"op": op, "q": q} for op, q in rows]), capture_output=True, text=True, cwd=ROOT, timeout=300, check=True)
    return json.loads(run.stdout)


def random_pair(g):
    """A manifest and artifacts with gaps, revisions, late knowledge and other levels of the model."""
    entities, rows = ["alpha", "beta", "gone", "later", "\U0001f600x", "9", "10"], []
    for e in entities:
        for f in FIELDS:
            for revision in range(g.int(0, 2)):
                late = g.int(0, 3) == 0
                v = g.pick(["0.9", "1", "1.5", "2", "2.01", "250", "10000", "0.8", "0.81", None, "7/4"])
                known = "2026-03-05T00:00:00Z" if late else "2026-03-01T00:05:00Z"
                rows.append(obs(e, f, v, revision=revision, known_at=known, unit=g.pick([FIELDS[f]["unit"]] * 6 + ["other"])))
    manifest, artifacts = setup(rows, known_by=g.pick(["2026-03-01T12:00:00Z", "2026-06-02T00:00:00Z"]))
    artifacts["cohort"]["members"] += [member("10"), member("9")]
    model = artifacts["model"]
    model["pillars"][0]["steps"][1]["value"] = str(g.int(0, 100))
    if g.int(0, 4) == 0:
        model["scale"]["max"] = "250"
    return repin(manifest, artifacts), artifacts


def random_observation(g):
    o = obs("alpha", "health_factor", "1", id=f"r{g.int(0, 1000)}")
    for _ in range(g.int(0, 2)):
        o[g.pick(list(o))] = g.pick([None, "", 1, -1, 1.5, True, "x", "2026-03-01T00:00:00Z", 2**53, "1/3", "1e3"])
    return o


@unittest.skipUnless(legacy.available(), "the JavaScript reference is not installed")
class Reports(unittest.TestCase):
    def same(self, rows, mine):
        for (op, _), old, new in zip(rows, old_reports(rows), mine, strict=True):
            self.assertEqual(old, canonical(new), op)

    def test_replays_are_the_same_bytes(self):
        g = Rng("replays")
        pairs = [setup(), setup([]), setup(rounding="down"), setup(assumptions=[])] + [random_pair(g) for _ in range(150)]
        mine = [replay(*p, run=evaluate, reference=reference) for p in pairs]
        self.assertGreater(sum(r["status"] == "reproduced" for r in mine), 20)
        self.assertGreater(sum(r["status"] == "blocked" for r in mine), 5)
        self.same([("replay", {"manifest": m, "artifacts": a}) for m, a in pairs], mine)

    def test_robustness_reports_are_the_same_bytes(self):
        want = {"health_factor": "increasing", "value_usd": "increasing", "top_share": "decreasing"}
        rows, mine = [], []
        for equivalent in ({}, EQUIVALENT, {"scale.max": "x"}):
            for cases in (CASES, [{"id": "one", "inputs": BASE}], []):
                rows.append(("mutation", {"model": MODEL, "cases": cases, "units": UNITS, "equivalent": equivalent}))
                mine.append(mutation_report(MODEL, evaluate, cases, units=UNITS, equivalent=equivalent))
        odd = deepcopy(MODEL)
        odd["adjustments"][0]["delta"] = "-200"
        for m in (MODEL, odd):
            rows.append(("sensitivity", {"model": m, "cases": CASES, "units": UNITS, "directions": want}))
            mine.append(sensitivity(m, evaluate, CASES, units=UNITS, directions=want))
        self.same(rows, mine)

    def test_stability_reports_are_the_same_bytes(self):
        after = deepcopy(MODEL)
        after["id"], after["bands"][0]["floor"], after["pillars"][0]["otherwise"] = "synthetic-credit@1.1.0", "780", "90"
        rows, mine = [], []
        for a, b in ((MODEL, after), (OLD, MODEL), (after, after)):
            for cases in (CASES, CASES[:3], []):
                for limits in (LIMITS, LIMITS | {"max_grade_changes_share": "1", "max_abs_score_change": "550", "max_state_changes_share": "1"}, LIMITS | {"min_entities": 0}):
                    names = {"before": subject_of(a), "after": subject_of(b)}
                    rows.append(("stability", {"a": a, "b": b, "cases": cases, "limits": limits} | names))
                    mine.append(version_stability({c["id"]: evaluate(a, c) for c in cases}, {c["id"]: evaluate(b, c) for c in cases}, limits, **names))
        self.same(rows, mine)

    def test_walk_forward_reports_are_the_same_bytes(self):
        rows, mine, g = [], [], Rng("walks")
        for i in range(30):
            q = {
                "rows": wf.make(),
                "cohort": wf.COHORT,
                "plan": wf.PLAN | {"embargo_s": g.int(0, 20) * wf.DAY},
                "min_events": g.int(1, 60),
                "subject": g.pick([None, subject_of(MODEL)]),
            }
            for r in q["rows"]:
                r["label"] = g.pick([r["label"], r["label"], 0, 1])
                if g.int(0, 9) == 0:
                    del r["window"]
            if i % 5 == 4:
                q["rows"].pop(g.int(0, 300))
            predictors = {"incumbent": g.pick(["0.2", "1/3", "2"]), "9": "0.1", "10": "0.7"}
            rows.append(("walk", q | {"predictors": predictors}))
            mine.append(walk_forward(**q, predictors={k: lambda *_, v=v: v for k, v in predictors.items()}))
        self.assertGreater(sum(r["status"] == "completed" for r in mine), 5)
        self.same(rows, mine)

    def test_packets_are_the_same_bytes(self):
        packets = [READY]
        for change in (
            {"mutation": None},
            {"author_role": None},
            {"conclusions": [{"claim": "predicts_defaults"}, None]},
            {"observations": []},
            {"walkForward": study(["dead1"])},
            {"replay": None},
        ):
            packets.append(READY | change)
        packets.append(READY | {"replay": READY["replay"] | {"results": {}}})
        self.same([("packet", q) for q in packets], [governance_packet(q) for q in packets])


@unittest.skipUnless(legacy.available(), "the JavaScript reference is not installed")
class Parts(unittest.TestCase):
    def same(self, module, export, calls, mine, shapeless=()):
        """`shapeless`: numbers of calls with an object where text belongs or the reverse. The port may refuse them in other words, but never less."""
        for i, (args, old, new) in enumerate(zip(calls, legacy.call([{"module": V + module, "export": export, "args": a} for a in calls]), mine, strict=True)):
            if i in shapeless:
                self.assertTrue(new or not old.get("ok", True), args)
                continue
            self.assertIn("ok", old, (old, args))
            self.assertEqual(canonical(old["ok"]), canonical(new), args)

    def test_the_table_engine(self):
        g, calls = Rng("table"), [[MODEL, c] for c in CASES]
        for _ in range(500):
            inputs = {k: f"{g.int(0, 3)}.{g.int(0, 99999):05d}" for k in UNITS if g.int(0, 5)}
            calls.append([MODEL, {"inputs": inputs, "gaps": {k: g.pick(["stale", "missing"]) for k in UNITS if k not in inputs and g.int(0, 1)}}])
        self.same("table-model.mjs", "evaluate", calls, [evaluate(*c) for c in calls])

    def test_problems_of_damaged_models(self):
        g, models, shapeless = Rng("models"), [MODEL], set()
        for _ in range(600):
            m = deepcopy(MODEL)
            spot = g.pick([m, m["scale"], *m["pillars"], *m["adjustments"], *m["bands"], *(s for p in m["pillars"] for s in p["steps"]), *(p["on_gap"] for p in m["pillars"])])
            key = g.pick(list(spot))
            if isinstance(spot[key], dict | list):
                shapeless.add(len(models))
            if g.int(0, 3) == 0:
                del spot[key]
            else:
                spot[key] = g.pick([None, "", "0", "1", "-1", "2.5", "900", 1, True, "lt", "withhold", "neutral", "skip", "x"])
            models.append(m)
        mine = [model_problems(m) for m in models]
        self.assertGreater(sum(map(bool, mine)), 300)
        self.same("table-model.mjs", "modelProblems", [[m] for m in models], mine, shapeless)
        self.same("robustness.mjs", "mutants", [[MODEL, UNITS]], [mutants(MODEL, UNITS)])
        self.same("robustness.mjs", "boundaryCases", [[MODEL, BASE, UNITS]], [boundary_cases(MODEL, BASE, UNITS)])

    def test_problems_of_damaged_manifests(self):
        g, manifests, shapeless = Rng("manifests"), [], set()
        for _ in range(600):
            m = setup([])[0]
            spot = g.pick([m, m["model"], m["fields"], m["metrics"], m["metrics"]["coverage"], m["artifacts"]])
            key = g.pick(list(spot))
            if g.int(0, 3) == 0:
                del spot[key]
            else:
                new = g.pick([None, "", "0", "0.1", 1, True, "main", "2026-02-01T00:00:00Z", {}, "ratio", "grade"])
                if isinstance(spot[key], dict | list) or new == {}:
                    shapeless.add(len(manifests))
                spot[key] = new
            manifests.append(m)
        self.same("replay.mjs", "manifestProblems", [[m] for m in manifests], [manifest_problems(m) for m in manifests], shapeless)
        base = setup([])[0]
        self.same("replay.mjs", "manifestDiff", [[base, m] for m in manifests], [manifest_diff(base, m) for m in manifests])

    def test_observations_and_what_was_known(self):
        g = Rng("observations")
        rows = [random_observation(g) for _ in range(800)]
        rows = [r for r in rows if all(isinstance(r[k], str) for k in ("id", "entity", "field"))]  # other names are refused by the port alone
        self.same("point-in-time.mjs", "observationProblems", [[r] for r in rows], [observation_problems(r) for r in rows])
        pairs = [random_pair(g)[1] for _ in range(150)]
        q = [
            {
                "observations": a["observations"],
                "cohort": a["cohort"],
                "fields": FIELDS,
                "as_of": "2026-03-01T12:00:00Z",
                "known_by": g.pick(["2026-03-01T12:00:00Z", "2026-03-06T00:00:00Z"]),
            }
            for a in pairs
        ]
        self.same("point-in-time.mjs", "reconstruct", [[x] for x in q], [reconstruct(**x) for x in q])

    def test_comparisons(self):
        g, calls, mine = Rng("compare"), [], []
        metrics = METRICS | {"loss": {"kind": "money", "unit": "USD"}, "share": {"kind": "ratio", "unit": "ratio", "abs": "0.01", "rel": "0.1"}}
        for _ in range(500):
            sides = [{e: {k: g.pick([None, "1", "1.0", 1, "0.99", "1.2", True, "A", 0.1, "0.1"]) for k in metrics if g.int(0, 7)} for e in ("a", "b")} for _ in range(2)]
            calls.append([metrics, *sides])
            compared, mismatches = compare_all(metrics, *sides)
            mine.append({"compared": compared, "mismatches": mismatches})
        self.same("compare.mjs", "compareAll", calls, mine)

    def test_scores_of_predictions(self):
        g = Rng("auc")
        sets = [[[g.pick(["0", "0.1", "1/3", "0.5", "1"]), g.int(0, 1), g.int(0, 2)] for _ in range(g.int(1, 25))] for _ in range(300)]
        calls = [{"module": V + "walk-forward.mjs", "export": n, "args": [s]} for s in sets for n in ("brier", "auc")]
        for i, old in enumerate(legacy.call(calls)):
            new = (brier, auc)[i % 2](sets[i // 2])
            self.assertEqual(old["ok"], None if new is None else str(new))
        self.same("walk-forward.mjs", "survivorshipGaps", [[wf.make()[7:], wf.COHORT, wf.DATES]], [survivorship_gaps(wf.make()[7:], wf.COHORT, wf.DATES)])

    def test_the_fixture_model_is_the_old_one(self):
        old = legacy.call([{"module": "test/validation/fixtures.mjs", "export": n} for n in ("MODEL", "COHORT", "METRICS")])
        self.assertEqual([digest(r["ok"]) for r in old], [digest(x) for x in (MODEL, COHORT, METRICS)])
        self.assertEqual(len(observations()), 5)
