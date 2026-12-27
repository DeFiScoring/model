"""Runs the Go tests that need installed programs of other languages, with the real ones.

services.py PROGRAMS TREE prints the JSON of `go test`. Some of these tests run jobs in the jail of `dsi-isolation`. So the jail is probed
first on this machine, and that needs root on a machine that can be thrown away. A jail that is not qualified is an error, not a skip.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

TAGS = {"authority", "intelligence", "isolation"}


def service_tests(root: Path) -> list[str]:
    """Their names. Without a build tag these tests are not even compiled, so nothing else would notice them."""
    found: set[str] = set()
    for file in sorted(root.glob("internal/**/*_test.go")):
        source = file.read_text(encoding="utf-8")
        line = re.match(r"//go:build (.*)\n", source)
        words = set(re.findall(r"\w+", line[1])) if line else set()
        if not words & TAGS:
            continue
        if not line or words - TAGS or re.search(r"[!|]", line[1]):
            raise SystemExit(f"{file.relative_to(root)}: a build line that this check does not know")
        found.update(n for n in re.findall(r"^func (Test\w+)\(", source, re.M) if n != "TestMain")
    return sorted(found)


def main(programs: Path, tree: Path) -> int:
    names = service_tests(tree / "native/go")
    if not names:
        raise SystemExit("no test needs a service")
    revision = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    with tempfile.TemporaryDirectory() as folder:
        # In the order of its usage line. It takes no other.
        where = ["--runner", str(Path(folder) / "runner"), "--disposable-vm", "synthetic-rehearsal", "--revision", revision, "--checkout", str(tree)]
        probe = [str(programs / "dsi-isolation"), "probe", *where]
        done = subprocess.run(probe, env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        raise SystemExit(f"the jail is not qualified: {done.stderr.strip()[-300:]}")
    # Without links: some tests use the Python that stands beside the real file.
    given = {f"DSI_{n.upper()}_BIN": str((programs / f"dsi-{n}").resolve(strict=True)) for n in TAGS}
    given["DSI_ISOLATION_DIGEST"] = json.loads(done.stdout)["qualification"]["runner_digest"]
    argv = ["go", "test", "-json", "-tags", " ".join(sorted(TAGS)), "-run", f"^({'|'.join(names)})$", "./internal/..."]
    return subprocess.run(argv, cwd=tree / "native/go", env={**os.environ, **given}).returncode


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
