"""The nine native readers against the shared list of evaluation paths. The Go and the Python tests check their rules with the same list."""

import re
import unittest

from dsi_eval.core.canonical import loads
from dsi_eval.core.errors import ROOT
from dsi_eval.protocol.marker_trial import READER_NAMES, Copy, Trial
from dsi_eval.protocol.zones import probe_repository

from . import programs
from .readers import connect

PATHS = loads((ROOT / "native/python/tests/fixtures/evaluation-paths.v1.json").read_bytes())
SHOWN = "docs/notes/reserves.md"  # an ordinary file, which every reader has to show
NOT_IMPORTED = re.compile(r"\.jsonl?$|(?:^|/)[^./]+$")  # a direct import does not take these, so a release cannot show them


def _copy(number, path):
    marker = "marker" + "".join(chr(97 + int(d)) for d in f"{number:03d}") + "zz"  # no marker is the start of another one
    if path.endswith(".mjs"):
        return Copy("held", marker, path, f'// {marker} reserve note\nexport function {marker}() {{ return "{marker}"; }}\n')
    return Copy("held", marker, path, f"# {marker}\n\nReserve note.\n\nSee `{marker}Name` and `src/reserves.mjs`. {marker}\n")


class EvaluationPaths(unittest.TestCase):
    def test_no_reader_shows_a_path_of_the_shared_list(self):
        readers = connect(programs.go_programs(), programs.runtime_python())
        self.assertEqual(tuple(readers), READER_NAMES, programs.MISSING)
        self.assertGreaterEqual(len(PATHS["held"]), 54)
        copies = tuple(_copy(n, p) for n, p in enumerate([SHOWN, *PATHS["held"]]))
        few = tuple(c for c in copies if not NOT_IMPORTED.search(c.path))
        self.assertGreaterEqual(len(few), 46)
        for name, reader in readers.items():
            used = few if name == "research-release" else copies
            with self.subTest(name), probe_repository({c.path: c.text for c in used}) as (clone, revision):
                text = reader(Trial(clone, "example/evaluation-paths", revision, used))
                self.assertEqual([c.path for c in used if c.marker in text], [SHOWN])


if __name__ == "__main__":
    unittest.main()
