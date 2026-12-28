"""The marker trial on the native runtime: all nine readers do their work, and the report says what came out."""

import json
import unittest
from functools import lru_cache

from dsi_eval.protocol.marker_trial import KINDS, READER_NAMES, marker_trial
from tests import legacy

from . import programs
from .readers import connect

RENAMED = [k for k in KINDS if k.startswith("renamed:")]
# Without an index, planning reads constants and marks of debt from code, and no comment.
WITHOUT_COMMENT = [k for k in RENAMED if k != "renamed:comment-in-code"]


@lru_cache(maxsize=1)
def trial():
    return marker_trial(connect(programs.go_programs(), programs.runtime_python()))


class NativeReaders(unittest.TestCase):
    maxDiff = None

    def test_every_reader_is_exercised_and_shows_no_named_evaluation_file(self):
        r = trial()
        self.assertEqual(r["unavailable"], [], programs.MISSING)
        self.assertEqual((r["places"], tuple(r["readers"])), (len(KINDS), READER_NAMES))
        # The renamed copies come out, so each reader did read the repository. No path rule can stop them.
        self.assertEqual(r["readers"], {name: WITHOUT_COMMENT if name == "planning-facts-without-index" else RENAMED for name in READER_NAMES})

    def test_no_reader_is_on_record_for_a_leak_by_name(self):
        """The old list held assistant-evidence, engineering-memory, repair-writer and research-release. The native runtime needs none of them."""
        self.assertEqual(trial()["unavailable"], [], programs.MISSING)
        self.assertEqual(trial()["leaks_by_name"], [])
        self.assertNotRegex(json.dumps(trial()), "marker[a-z]{8}|canary-7c")

    @unittest.skipUnless(legacy.available(), "needs Node and the legacy tree")
    def test_the_native_readers_show_what_the_old_ones_showed_and_less_to_the_writer(self):
        """The old reader of the writer was the tree before the rule of the writer, although the old workbench had that rule too."""
        old = legacy.one("evaluation/protocol/marker-trial.mjs", "markerTrial")
        self.assertEqual(old["readers"].pop("repair-writer"), list(KINDS))
        self.assertEqual({k: v for k, v in trial()["readers"].items() if k != "repair-writer"}, old["readers"])
        self.assertEqual((trial()["content_scan"], trial()["places"]), (old["content_scan"], old["places"]))

    def test_a_reader_without_its_program_is_unavailable_and_not_clean(self):
        go, python = programs.go_programs(), programs.runtime_python()
        self.assertEqual(marker_trial(connect(None, None))["unavailable"], list(READER_NAMES))
        self.assertEqual(set(connect(go, None)), {"code-index", "planning-facts", "planning-facts-without-index", "repair-writer"})
        self.assertEqual(set(connect(None, python)), {"assistant-evidence", "research-release", "engineering-memory"})


if __name__ == "__main__":
    unittest.main()
