"""Runs a unittest suite in several processes, one for each folder of tests.

parts.py TESTS runs with the interpreter of the suite, in its folder. It fails when the parts together ran another number of tests than the
whole suite has, so a test can not get lost between two parts.
"""

import re
import subprocess
import sys
import unittest
from collections import defaultdict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

PARTS = 3


def each(suite: Any) -> Iterator[Any]:
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from each(test)
        else:
            yield test


def groups(tests: list[Any]) -> dict[str, set[str]]:
    """The modules by their folder. A module that cannot be loaded has a stand-in of unittest, which would fail nowhere, so it stops here."""
    out: dict[str, set[str]] = defaultdict(set)
    for test in tests:
        module = type(test).__module__
        if module.startswith("unittest"):
            raise SystemExit(f"not loaded: {test.id()[:200]}")
        out[module.rpartition(".")[0]].add(module)
    return dict(out)


def run(modules: set[str]) -> tuple[int, str]:
    done = subprocess.run([sys.executable, "-m", "unittest", *sorted(modules)], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
    return done.returncode, done.stdout + done.stderr


def main(folder: str) -> int:
    tests = list(each(unittest.defaultTestLoader.discover(folder, top_level_dir=".")))
    with ThreadPoolExecutor(PARTS) as pool:
        ends = list(pool.map(run, groups(tests).values()))
    text = "\n".join(t for _, t in ends)
    print(text)
    ran = sum(int(n) for n in re.findall(r"^Ran (\d+) tests? in ", text, re.M))
    if ran != len(tests):
        print(f"the parts ran {ran} of {len(tests)} tests")
        return 1
    return max((abs(code) for code, _ in ends), default=1)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
