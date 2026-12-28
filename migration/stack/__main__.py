"""python3 migration/stack manifest|rehearse|verify|compare. It reads GitHub and Git, and writes only the files that you name."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "contracts/clients/python")]

from checks import rehearse  # noqa: E402
from combine import ancestry, foreign  # noqa: E402
from graph import Pull, StackError, build_manifest, from_github, manifest_problem, stale_reasons  # noqa: E402
from report import regressions, report_problem  # noqa: E402

EXIT = {"rehearsal_passed": 0, "failed": 1, "incomplete": 5}
KINDS = {k: v["exit"] for k, v in json.loads((HERE.parent.parent / "contracts/exit-codes.v1.json").read_text())["codes"].items()}


def live(repo: str, folder: Path) -> tuple[list[Pull], dict[str, str]]:
    """Open pull requests and branch tips, both read from the remote now."""
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo, re.ASCII):
        raise StackError("usage", "bad_repo")
    rows: list[Any] = []
    while len(rows) % 100 == 0:
        page = len(rows) // 100 + 1
        more = json.loads(subprocess.run(["gh", "api", f"repos/{repo}/pulls?state=open&per_page=100&page={page}"], check=True, capture_output=True).stdout)
        if not more:
            break
        rows += more
    heads = subprocess.run(["git", "-C", str(folder), "ls-remote", "--heads", "origin"], check=True, capture_output=True, text=True).stdout
    return from_github(rows), {ref.removeprefix("refs/heads/"): oid for oid, ref in (line.split("\t") for line in heads.splitlines())}


def write(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(prog="stack", description=(__doc__ or "").split("\n")[0])
    actions = parser.add_subparsers(dest="action", required=True)
    p = actions.add_parser("manifest", help="pin every open pull request")
    p.add_argument("--git", type=Path, required=True, help="a clone that has every branch")
    p.add_argument("--repo", required=True)
    p.add_argument("--root", default="main")
    p.add_argument("--only", help="numbers with commas. The run is then partial and cannot pass")
    p.add_argument("--out", type=Path, required=True)
    p = actions.add_parser("rehearse", help="merge and check them in a private directory")
    p.add_argument("--git", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--work", type=Path, required=True, help="a new directory. It keeps the logs")
    p.add_argument("--legacy", type=Path, help="checkout of the frozen JavaScript version")
    p.add_argument("--website", type=Path, help="read-only clone")
    p.add_argument("--out", type=Path, required=True)
    p = actions.add_parser("verify", help="is a report intact, and does it still describe the open pull requests?")
    p.add_argument("--git", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--expect", help="digest from another place. Anybody can write a report with a fitting digest")
    p = actions.add_parser("compare", help="checks that take much longer than in an earlier report of the same machine")
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--baseline", type=Path, required=True)
    o = parser.parse_args()
    if o.action == "manifest":
        pulls, tips = live(o.repo, o.git)
        only = [int(n) for n in o.only.split(",")] if o.only else None
        manifest = build_manifest(o.repo, o.root, pulls, tips, ancestry(o.git), foreign(o.git), only)
        write(o.out, manifest)
        print(manifest["digest"], " ".join(f"#{n}" for n in manifest["order"]), sep="\n")
        return 0
    if o.action == "rehearse":
        manifest = json.loads(o.manifest.read_text())
        problem = manifest_problem(manifest)
        if problem:
            raise StackError("drift", problem)
        r = rehearse(o.git.resolve(), manifest, o.work.resolve(), o.legacy and o.legacy.resolve(), o.website and o.website.resolve())
        write(o.out, r)
        print(r["digest"], r["result"], *r["blockers"], *(f"open {j['id']} (#{j['issue']})" for j in r["joints"] if j["state"] != "connected"), sep="\n")
        return EXIT[r["result"]]
    r = json.loads(o.report.read_text())
    if o.action == "compare":
        before = json.loads(o.baseline.read_text())
        for one in (r, before):
            wrong = report_problem(one)
            if wrong:
                raise StackError("drift", wrong)
        slower = regressions(r, before)
        print(json.dumps(slower, indent=2))
        return int(bool(slower))
    problem = report_problem(r) or ("another_report" if o.expect and o.expect != r["digest"] else None)
    if problem:
        raise StackError("drift", problem)
    stale = stale_reasons(r["manifest"], *live(r["manifest"]["repo"], o.git), ancestry(o.git))
    print(*(["invalid", *stale] if stale else ["current", r["result"]]), sep="\n")
    return KINDS["drift"] if stale else EXIT[r["result"]]


try:
    sys.exit(main())
except StackError as e:
    print(e, file=sys.stderr)
    sys.exit(KINDS[e.kind])
except (subprocess.CalledProcessError, OSError, ValueError) as e:
    # The message can hold a path or an address, so only its kind is shown.
    print(f"internal: {type(e).__name__}", file=sys.stderr)
    sys.exit(KINDS["internal"])
