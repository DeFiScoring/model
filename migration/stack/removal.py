"""Runs every check on a combined tree after JavaScript was removed from a copy of it. The tree itself is not changed.

    python3 migration/stack/removal.py --tree WORK/tree --work NEW --legacy LEGACY --website WEBSITE

`migration/rehearse.py` rehearses the steps of the removal and the way back. This shows what still needs the removed files: a test that
fails or skips without them, and a workflow that names one. Use it on the same disposable machine as the rehearsal.
"""

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "contracts/clients/python")]

from checks import Checks  # noqa: E402
from combine import git  # noqa: E402

from cutover import left_behind, missing_jobs, remove  # noqa: E402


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
    removed = remove(tree)
    git(tree, "commit", "--quiet", "--message", "Rehearsal: remove JavaScript")
    checks = Checks(tree, work, o.legacy.resolve(), o.website.resolve())
    checks.all(False)
    named, lost = left_behind(tree, removed), missing_jobs(tree)
    bad = [r for r in checks.rows if r["outcome"] != "passed" or r.get("counts", {}).get("skipped")]
    print(json.dumps({"removed": len(removed), "checks": checks.rows, "workflows": named, "missing_jobs": lost}, indent=2))
    return int(bool(bad or named or lost))


if __name__ == "__main__":
    raise SystemExit(main())
