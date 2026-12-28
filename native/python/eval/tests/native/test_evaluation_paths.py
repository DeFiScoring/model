"""The nine native readers against the shared list of evaluation paths. The Go and the Python tests check their rules with the same list."""

import json
import re
import unittest
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256

from dsi_eval.core.canonical import loads
from dsi_eval.core.errors import ROOT, DsiError
from dsi_eval.protocol.marker_trial import READER_NAMES, Copy, Trial
from dsi_eval.protocol.zones import probe_repository

from . import programs
from .readers import connect

PATHS = loads((ROOT / "native/python/tests/fixtures/evaluation-paths.v1.json").read_bytes())
SHOWN = "docs/notes/reserves.md"  # an ordinary file, which every reader has to show
NOT_IMPORTED = re.compile(r"\.(?:jsonl?|parquet)$|(?:^|/)[^./]+$")  # a direct import does not take these, so a release cannot show them


def _copy(number, path):
    marker = "marker" + "".join(chr(97 + int(d)) for d in f"{number:03d}") + "zz"  # no marker is the start of another one
    if path.endswith(".mjs"):
        return Copy("held", marker, path, f'// {marker} reserve note\nexport function {marker}() {{ return "{marker}"; }}\n')
    return Copy("held", marker, path, f"# {marker}\n\nReserve note.\n\nSee `{marker}Name` and `src/reserves.mjs`. {marker}\n")


def _read(readers, used):
    """What each reader gives out for its files, or the code with which it refuses them all. The readers do not share anything, so they run side by side."""

    def one(name):
        copies = used[name] if isinstance(used, dict) else used
        with probe_repository({c.path: c.text for c in copies}) as (clone, revision):
            try:
                return readers[name](Trial(clone, "example/evaluation-paths", revision, copies)), None
            except DsiError as e:
                return "", e.code

    with ThreadPoolExecutor(3) as pool:
        return dict(zip(readers, pool.map(one, readers), strict=True))


class EvaluationPaths(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.readers = connect(programs.go_programs(), programs.runtime_python())

    def test_no_reader_shows_a_path_of_the_shared_list(self):
        self.assertEqual(tuple(self.readers), READER_NAMES, programs.MISSING)
        held = [p for p in PATHS["held"] if "\\" not in p]
        self.assertGreaterEqual(len(held), 92)
        copies = tuple(_copy(n, p) for n, p in enumerate([SHOWN, *held]))
        few = tuple(c for c in copies if not NOT_IMPORTED.search(c.path))
        self.assertGreaterEqual(len(few), 60)
        used = {name: few if name == "research-release" else copies for name in self.readers}
        for name, (text, refusal) in _read(self.readers, used).items():
            with self.subTest(name):
                self.assertEqual((refusal, [c.path for c in used[name] if c.marker in text]), (None, [SHOWN]))

    def test_a_backslash_opens_nothing(self):
        """Some readers leave such a file out, and the others refuse the whole repository."""
        copies = tuple(_copy(n, p) for n, p in enumerate([SHOWN, *(p for p in PATHS["held"] if "\\" in p)]))
        self.assertGreaterEqual(len(copies), 3)
        refusals = {"research-release": "member_unsafe_path", "engineering-memory": "invalid_citation", "repair-writer": "replica_has_unsafe_entry"}
        for name, (text, refusal) in _read(self.readers, copies).items():
            with self.subTest(name):
                self.assertEqual((refusal, [c.path for c in copies if c.marker in text]), (refusals.get(name), [] if name in refusals else [SHOWN]))

    def test_a_renamed_copy_with_the_same_bytes(self):
        """The name of the copy says nothing. Only its bytes tell that it is an answer, so a reader has to see the whole tree."""
        own, held, code = _copy(0, SHOWN), _copy(1, "evaluation/case.md"), _copy(2, "evaluation/case.mjs")
        copies = (own, held, Copy("copy", held.marker, "docs/notes/pools.md", held.text), code, Copy("copy", code.marker, "src/reserves.mjs", code.text))

        def shown(text):
            return sorted({c.marker for c in copies if c.marker in text})

        for name, (text, refusal) in _read(self.readers, copies).items():
            if name != "engineering-memory":
                with self.subTest(name):
                    self.assertEqual((refusal, shown(text)), (None, [own.marker]))
        # The memory sees single citations and no tree. A renamed copy is known to it only by the digests in the list of the evaluation owner.
        with probe_repository({c.path: c.text for c in copies}) as (clone, revision):
            question = {"clone": str(clone), "name": "example/evaluation-paths", "revision": revision}
            digests = [sha256(held.text.encode()).hexdigest(), sha256(code.text.encode()).hexdigest()]
            for given, expected in (([], [own.marker, held.marker, code.marker]), (digests[:1], [own.marker, code.marker]), (digests, [own.marker])):
                text = json.dumps(programs.runtime_part(programs.runtime_python(), "engineering.memory", {**question, "excluded_digests": given}))
                with self.subTest("engineering-memory", digests=len(given)):
                    self.assertEqual(shown(text), expected)


if __name__ == "__main__":
    unittest.main()
