"""Builds and installs this commit, and runs the tests in which programs of several languages work together, with the real ones.

    python3 migration/stack/integration.py --work NEW --legacy LEGACY --website WEBSITE

Every other test uses a stand-in for the program of another language, or is skipped without it. Nothing here has a network.
It needs root on a machine that can be thrown away. A missing step, a failed test and a skipped test are each a failure.
"""

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "contracts/clients/python")]

from checks import ROOT, Checks, program_of, rust_programs  # noqa: E402
from combine import git  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--work", type=Path, required=True, help="a new directory. It keeps the logs")
    parser.add_argument("--legacy", type=Path, required=True, help="checkout of the frozen JavaScript version")
    parser.add_argument("--website", type=Path, required=True, help="read-only clone")
    o = parser.parse_args()
    work = o.work.resolve()
    work.mkdir(parents=True)
    tree = work / "tree"
    git(work, "clone", "--quiet", "--no-hardlinks", str(ROOT), str(tree))
    checks = Checks(tree, work, o.legacy.resolve(), o.website.resolve())
    with checks.temporary:
        checks.packages()
        programs = checks.install()
        # The tests use the installed programs, not those from a build for tests. python_with_go() adds the Go program.
        for name in rust_programs(tree):
            checks.env[name] = str(programs and programs / program_of(name))
        checks.python()
        checks.python_with_go(programs)
        checks.services(programs)
        dsi = work / "dsi/bin/dsi" if programs else None
        checks.command_line(dsi)
        checks.scenarios(dsi)
        checks.installed_specialist(programs is not None)
        checks.comparisons()
    bad = [r for r in checks.rows if r["outcome"] != "passed" or r.get("counts", {}).get("skipped")]
    print(json.dumps(checks.rows, indent=2))
    # The data of these tests is made up, so the text of a failure can be shown.
    for row in bad:
        skipped = row.get("counts", {}).get("skipped", 0)
        print(f"::error title=Native integration::{row['id']} ended {row['outcome']} (exit={row['exit_code']}, skipped={skipped})")
        log = work / f"{row['id']}.log"
        print(f"\n== {row['id']}", log.read_text()[-6000:] if log.exists() else "not run", sep="\n")
    return int(bool(bad))


if __name__ == "__main__":
    raise SystemExit(main())
