import copy
import random
import re
import unittest

from dsi_eval.core import contracts, schema, state
from dsi_eval.core.canonical import canonical, digest, loads
from dsi_eval.core.errors import EXIT, ROOT, DsiError
from dsi_eval.core.times import contract_ms, iso, utc_ms
from tests import legacy

SAMPLES = loads((ROOT / "native/python/eval/tests/vectors/contract-samples.v1.json").read_bytes())


def places(value, at=()):
    yield at
    for k, v in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
        yield from places(v, (*at, k))


def mutated(g, value):
    out = copy.deepcopy(value)
    at = g.choice([p for p in places(out) if p])
    parent = out
    for k in at[:-1]:
        parent = parent[k]
    match g.randint(0, 5):
        case 0:
            del parent[at[-1]]
        case 1 if isinstance(parent, dict):
            parent["extra"] = 1
        case _:
            parent[at[-1]] = g.choice(
                [
                    None,
                    True,
                    0,
                    -1,
                    1.5,
                    "",
                    "a\n",
                    "2026-02-30T00:00:00Z",
                    "2025-01-01T00:00:00.123Z",
                    [],
                    {},
                    "model",
                    "human",
                    "failed",
                    "running",
                    "verified",
                    "x" * 600,
                    "a/../b",
                    copy.deepcopy(parent[at[-1]]),
                    [parent[at[-1]]] * 2,
                ]
            )
    return out


class Contracts(unittest.TestCase):
    def test_samples_are_valid_and_a_change_is_seen(self):
        self.assertEqual(set(SAMPLES), set(contracts.CONTRACTS))
        for name, value in SAMPLES.items():
            self.assertEqual(contracts.problems(name, value), [], name)
            self.assertIn("schema:/:additionalProperties", contracts.problems(name, {**value, "surprise": 1}))
            self.assertIn("schema:/schema:const", contracts.problems(name, {**value, "schema": "dsi.other.v9"}))
            for wrong in (None, [], "x", 1, True):
                self.assertNotEqual(contracts.problems(name, wrong), [])
        with self.assertRaises(DsiError) as e:
            contracts.assert_contract("task", {**SAMPLES["task"], "goal": "SECRET" * 1000})
        self.assertEqual((e.exception.kind, e.exception.exit), ("usage", 2))
        self.assertNotIn("SECRET", str(e.exception))

    def test_a_skipped_check_is_not_a_pass(self):
        r = copy.deepcopy(SAMPLES["receipt"])
        r["checks"][0].update(outcome="skipped", exit_code=None)
        r["counts"] = {"passed": 0, "failed": 0, "skipped": 1, "not_run": 0}
        self.assertEqual(contracts.problems("receipt", {**r, "result": "passed"}), ["rule:result_does_not_follow_from_checks"])
        self.assertEqual(contracts.problems("receipt", {**r, "result": "incomplete"}), [])

    def test_a_decision_covers_one_subject_for_a_time(self):
        subject = {"patch": 1}
        d = copy.deepcopy(SAMPLES["decision"])
        d["subject"]["digest"] = digest(subject)
        ask = {"kind": d["kind"], "subject_kind": d["subject"]["kind"], "subject": subject, "at": d["decided_at"]}
        self.assertEqual(contracts.decision_allows(d, **ask), (True, "allowed"))
        for change, reason in [
            ({"at": d["expires_at"]}, "decision_expired"),
            ({"at": "2001-01-01T00:00:00Z"}, "not_yet_valid"),
            ({"at": "soon"}, "invalid_time"),
            ({"subject": {}}, "subject_changed"),
            ({"kind": "permission"}, "wrong_decision_kind"),
        ]:
            self.assertEqual(contracts.decision_allows(d, **{**ask, **change}), (False, reason))
        self.assertEqual(contracts.decision_allows({**d, "outcome": "deny"}, **ask), (False, "not_allowed"))
        self.assertEqual(contracts.decision_allows({**d, "decided_by": {**d["decided_by"], "kind": "model"}}, **ask), (False, "invalid_decision"))

    @unittest.skipUnless(legacy.available(), "the JavaScript reference is not installed")
    def test_random_changes_give_the_same_problems_as_the_reference(self):
        g, calls, own, broken = random.Random(3), [], [], 0  # noqa: S311
        for name, value in SAMPLES.items():
            for _ in range(700):
                changed = mutated(g, value)
                if g.random() < 0.3:
                    changed = mutated(g, changed)
                calls.append({"module": "src/contracts/index.mjs", "export": "problems", "args": [name, changed]})
                own.append(contracts.problems(name, changed))
                broken += bool(own[-1])
        self.assertGreater(broken, 2000)
        for c, theirs, mine in zip(calls, legacy.call(calls), own, strict=True):
            if theirs["ok"] != mine:
                self.fail(f"{theirs['ok']} != {mine} for {canonical(c['args'])[:1500]}")

    def test_scope_and_time(self):
        self.assertTrue(contracts.in_scope("src/a.py", ["src/"]))
        for path in ("src/../b", "/src/a", "src//a", "src/a\n", "src", 3, "src\\a"):
            self.assertFalse(contracts.in_scope(path, ["src/", "/", ""]), path)
        self.assertEqual(utc_ms("1970-01-01T00:00:01Z"), 1000)
        self.assertEqual(iso(-1), "1969-12-31T23:59:59.999Z")
        for bad in ("2026-02-30T00:00:00Z", "2026-01-01T24:00:00Z", "2026-01-01T00:00:60Z", "2026-01-01T00:00:00Z\n", "٢٠٢٦-01-01T00:00:00Z", None):
            self.assertIsNone(contract_ms(bad), bad)
        self.assertIsNone(utc_ms("2026-01-01T00:00:00.000Z"))

    def test_an_unknown_schema_keyword_stops(self):
        with self.assertRaises(TypeError):
            schema.Schemas().add("x", {"properties": {"a": {"format": "email"}}})
        self.assertIsNone(schema.ecma("^a$").search("a\n"))
        self.assertIsNone(schema.ecma("^a.b$").search("a\u2028b"))
        self.assertIsNotNone(schema.ecma(r"^[$.[]$").search("["))


class State(unittest.TestCase):
    def test_private_files_stay_outside_a_checkout(self):
        for home, code in ((ROOT / "native", "state_dir_inside_checkout"),):
            with self.assertRaises(DsiError) as e:
                state.state_root({"DSI_HOME": str(home)})
            self.assertEqual((e.exception.code, e.exception.exit), (code, EXIT["refused"]))
        for name in ("blind", "research", "../x"):
            with self.assertRaises(DsiError):
                state.store_dir(name, {"DSI_HOME": "/nonexistent-dsi"})


class Policy(unittest.TestCase):
    def test_no_shell_no_runtime_import_and_no_float_parse(self):
        for file in sorted((ROOT / "native/python/eval/dsi_eval").rglob("*.py")):
            text = file.read_text("utf-8")
            self.assertNotRegex(text, r"shell\s*=\s*True|os\.system|os\.popen|\beval\(|\bexec\(", file.name)
            self.assertNotRegex(text, r"(?m)^\s*(?:from|import)\s+dsi_intelligence", f"{file.name}: the evaluator must not depend on the runtime")
        for file in sorted((ROOT / "native").rglob("*.py")):
            if "eval" not in file.relative_to(ROOT / "native").parts:
                self.assertIsNone(re.search(r"(?m)^\s*(?:from|import)\s+dsi_eval", file.read_text("utf-8")), f"{file.name}: the runtime must not import the evaluator")
