import base64
import json
import random
import struct
import unittest

from dsi_eval.core.canonical import CanonicalError, canonical, digest, indented, loads, pretty, same, seal, sealed, sha256
from dsi_eval.core.errors import ROOT
from tests import legacy

VECTORS = loads((ROOT / "native/python/eval/tests/vectors/canonical.v1.json").read_bytes())


class Canonical(unittest.TestCase):
    def test_vectors(self):
        self.assertGreater(len(VECTORS["cases"]), 30)
        for case in VECTORS["cases"]:
            with self.subTest(case["name"]):
                self.assertEqual(canonical(json.loads(case["json"])), case["canonical"])
                self.assertEqual(digest(json.loads(case["json"])), case["digest"])
                self.assertEqual(pretty(json.loads(case["json"])), case["pretty"])

    def test_what_has_no_canonical_form_is_refused(self):
        for value, code in [
            (float("nan"), "non_finite_number"), (float("inf"), "non_finite_number"), (2**53, "unsafe_integer"), (-(2**53), "unsafe_integer"),
            ({1: 1}, "key_is_not_text"), ({"a": {1, 2}}, "unsupported_type"), (b"x", "unsupported_type"), ({"\ud83d\ude00": 1, "\U0001f600": 2}, "duplicate_key"),
        ]:  # fmt: skip
            with self.subTest(code), self.assertRaises(CanonicalError) as e:
                canonical(value)
            self.assertEqual(str(e.exception), code)

    def test_a_document_is_read_strictly(self):
        for text, code in [
            ('{"a":1,"a":2}', "duplicate_name"), ("NaN", "malformed_json"), ("[1e999]", "number_out_of_range"), ("9007199254740992", "unsafe_integer"),
            ("1" * 100_000, "number_out_of_range"), ("{'a':1}", "malformed_json"), ("1 2", "malformed_json"), ("", "malformed_json"), (b"\xff", "invalid_utf8"), ("[" * 200_000, "nested_too_deep"),
        ]:  # fmt: skip
            with self.subTest(code), self.assertRaises(CanonicalError) as e:
                loads(text)
            self.assertEqual(str(e.exception), code)
        with self.assertRaises(CanonicalError):
            loads("[1,2,3]", max_bytes=3)

    def test_the_shared_vectors(self):
        docs = loads((ROOT / "migration/contracts/vectors/documents.v1.json").read_bytes())
        for c in docs["accepted"] + docs["refused"]:
            data = c["text"].encode() if "text" in c else base64.b64decode(c["base64"])
            with self.subTest(c["name"]):
                if c["strict"] is not None:
                    with self.assertRaises(CanonicalError) as e:
                        loads(data)
                    self.assertEqual(str(e.exception), c["strict"])
                else:
                    value = loads(data)
                    self.assertEqual([canonical(value), digest(value), pretty(value)], [c["canonical"], c["digest"], c["pretty"]])
        self.assertGreater(len(docs["accepted"]) + len(docs["refused"]), 60)

    def test_true_is_not_one(self):
        self.assertFalse(same(True, 1))
        self.assertFalse(same([0], [False]))
        self.assertTrue(same({"a": 1.0, "b": (1, 2)}, {"b": [1, 2], "a": 1}))

    def test_a_seal_breaks_with_any_change(self):
        s = seal({"a": 1, "b": [None]})
        self.assertTrue(sealed(s))
        self.assertFalse(sealed({**s, "a": 2}))
        self.assertFalse(sealed({**s, "c": 0}))
        self.assertFalse(sealed({"a": 1}))
        self.assertFalse(sealed(None))

    @unittest.skipUnless(legacy.available(), "the JavaScript reference is not installed")
    def test_random_values_match_the_reference(self):
        g = random.Random(20261226)  # noqa: S311
        doubles = [struct.unpack("<d", g.randbytes(8))[0] for _ in range(3000)]
        doubles = [d for d in doubles if d == d and abs(d) != float("inf")] + [g.uniform(-1, 1) * 10 ** g.randint(-9, 23) for _ in range(3000)]
        letters = ["a", "B", "é", "\u2028", "\U0001f600", "\ue000", "\x7f", "\x01", '"', "\\", "0", "10", "9", "/"]
        objects = [{"".join(g.choices(letters, k=g.randint(0, 3))): i for i in range(6)} for _ in range(400)]
        for value in (doubles, objects):
            self.assertEqual(sha256(canonical(value)), legacy.one("src/lib/canonical.mjs", "digest", value))
            self.assertEqual(sha256(pretty(value)), sha256(legacy.one("src/lib/canonical.mjs", "pretty", value)))
        self.assertEqual(indented({"b": [], "2": {}, "1": [1]}), '{\n "1": [\n  1\n ],\n "2": {},\n "b": []\n}')
