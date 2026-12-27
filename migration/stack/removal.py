"""Runs every check on a combined tree after JavaScript was removed from a copy of it. The tree itself is not changed.

    python3 migration/stack/removal.py --tree WORK/tree --work NEW --legacy LEGACY --website WEBSITE

`migration/rehearse.py` rehearses the steps of the removal and the way back. This shows what still needs the removed files: a test that
fails or skips without them, and a workflow that names one. Use it on the same disposable machine as the rehearsal.
"""

import argparse
import json
import re
import sys
from fnmatch import fnmatchcase
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "contracts/clients/python")]

from checks import Checks  # noqa: E402
from combine import git  # noqa: E402

from rehearse import legacy_files  # noqa: E402


def left_behind(tree: Path, removed: list[str]) -> list[str]:
    """Lines of workflows that name a removed file, or a pattern that now finds nothing."""
    kept, found = git(tree, "ls-files").split("\n"), []
    for file in sorted((tree / ".github/workflows").glob("*.y*ml")):
        for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
            names = {n.removeprefix("./") for n in re.findall(r"[\w./*@-]+", line.split(" #")[0])}
            if any(any(fnmatchcase(p, n) for p in removed) and not any(fnmatchcase(p, n) for p in kept) for n in names):
                found.append(f"{file.name}:{number}: {line.strip()}")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--tree", type=Path, required=True, help="the combined tree of a rehearsal")
    parser.add_argument("--work", type=Path, required=True, help="a new directory. It keeps the logs")
    parser.add_argument("--legacy", type=Path, required=True, help="checkout of the frozen JavaScript version")
    parser.add_argument("--website", type=Path, required=True, help="read-only clone")
    o = parser.parse_args()
    work = o.work.resolve()
    work.mkdir(parents=True)
    tree = work / "tree"
    git(work, "clone", "--quiet", "--no-hardlinks", str(o.tree.resolve()), str(tree))
    removed = legacy_files(tree)
    if not removed:
        parser.error("there is no JavaScript to remove")
    git(tree, "rm", "--quiet", "--", *removed)
    git(tree, "commit", "--quiet", "--message", "Rehearsal: remove JavaScript")
    checks = Checks(tree, work, o.legacy.resolve(), o.website.resolve())
    checks.all(False)
    named = left_behind(tree, removed)
    bad = [r for r in checks.rows if r["outcome"] != "passed" or r.get("counts", {}).get("skipped")]
    print(json.dumps({"removed": len(removed), "checks": checks.rows, "workflows": named}, indent=2))
    return int(bool(bad or named))


if __name__ == "__main__":
    raise SystemExit(main())
