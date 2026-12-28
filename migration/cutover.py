"""Removes JavaScript from this checkout, when everything that has to come first is done.

    python3 migration/cutover.py ready --repo OWNER/NAME    names what is missing
    python3 migration/cutover.py apply --repo OWNER/NAME    asks the same, then changes the files and commits nothing

It cannot see whether a person approved the removal. `docs/migration/README.md` says who has to. `rehearse.py` and `stack/removal.py`
use the same change on a copy, where nothing has to be ready.
"""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from check_legacy import LEGACY_ROOT, SUFFIXES  # noqa: E402

CI = ".github/workflows/ci.yml"
REPLACED = ("check", "isolation", "compatibility")
# The old check ran the tests of everything. Now each language has its own job, so main has to require all of them.
REQUIRED = (
    *("Check", "Isolation", "Website lock", "Native contracts", "Native core", "Native dependencies", "Native integration", "Rust", "Rust isolation", "Go"),
    *("Python 3.12", "Python 3.13", "Evaluator, Python 3.12", "Evaluator, Python 3.13", "TypeScript client"),
)
COMMAND = re.compile(r"\bnpm (?:ci|run|test)\b|\bnode (?:--|bin/)|[\w/-]+\.mjs\b")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def tracked(repo: Path) -> list[str]:
    return [p for p in git(repo, "ls-files", "-z").split("\0") if p]


def legacy_files(repo: Path) -> list[str]:
    return [p for p in tracked(repo) if Path(p).suffix.lower() in SUFFIXES or p.lower() in LEGACY_ROOT]


def jobs(text: str) -> tuple[str, dict[str, str]]:
    """What stands before the jobs, and each job with the comment above it. The text stays as it is, so a review shows only what changed."""
    head, found, rest = text.partition("\njobs:\n")
    if not found:
        raise SystemExit("a workflow without jobs")
    blocks: dict[str, str] = {}
    key, above = "", ""
    for line in rest.splitlines(keepends=True):
        start = re.fullmatch(r"  ([\w-]+):\n", line)
        if start:
            key = start[1]
            if key in blocks:
                raise SystemExit(f"two jobs with the key {key}")
            blocks[key], above = above + line, ""
        elif line.startswith("  #"):
            above += line
        elif line.strip() and (above or not key or not line.startswith("    ")):
            raise SystemExit("a workflow that this program does not understand")
        elif key:
            blocks[key] += line
    if above or not blocks:
        raise SystemExit("a workflow that this program does not understand")
    return head + found, blocks


def new_ci(old: str, prepared: str) -> str:
    """The three old jobs are replaced. In the others only the Node version changes its place."""
    head, blocks = jobs(old)
    _, native = jobs(prepared)
    if set(native) != set(REPLACED) or not set(native) <= set(blocks):
        raise SystemExit("the jobs to replace are not there")
    ends = {name: block.rstrip("\n") + "\n" for name, block in {**blocks, **native}.items()}
    return head + "\n".join(ends.values()).replace("node-version-file: .nvmrc", "node-version: 22")


def left_behind(repo: Path, removed: list[str]) -> list[str]:
    """Lines of workflows that name a removed file, or a pattern that now finds nothing."""
    kept, found = tracked(repo), []
    for file in sorted((repo / ".github/workflows").glob("*.y*ml")):
        for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
            names = {n.removeprefix("./") for n in re.findall(r"[\w./*@-]+", line.split(" #")[0])}
            if any(any(fnmatchcase(p, n) for p in removed) and not any(fnmatchcase(p, n) for p in kept) for n in names):
                found.append(f"{file.name}:{number}: {line.strip()}")
    return found


def missing_jobs(repo: Path) -> list[str]:
    """Checks that main has to require but that no workflow has. A pull request would wait for them forever."""
    names: set[str] = set()
    for file in (repo / ".github/workflows").glob("*.y*ml"):
        for name in re.findall(r"(?m)^    name: (.+)$", file.read_text(encoding="utf-8")):
            names.update(name.replace("${{ matrix.python }}", v) for v in ("3.12", "3.13"))
    return sorted(set(REQUIRED) - names)


def guides(repo: Path) -> list[str]:
    """Documents of the old version that tell a reader to use Node. A person has to rewrite them. New ones name Node for the comparison."""
    return [
        p for p in tracked(repo) if p.endswith(".md") and not p.startswith(("native/", "migration/", "docs/migration/")) and COMMAND.search((repo / p).read_text(encoding="utf-8"))
    ]


def remove(repo: Path) -> list[str]:
    """Changes the files and the index. It returns what it removed."""
    files = legacy_files(repo)
    if not files:
        raise SystemExit("there is no JavaScript to remove")
    ci = repo / CI
    text = new_ci(ci.read_text(encoding="utf-8"), (repo / "migration/cutover.yml").read_text(encoding="utf-8"))
    git(repo, "rm", "--quiet", "--", *files)
    ci.write_text(text, encoding="utf-8")
    git(repo, "add", "--", CI)
    return files


def not_required(branch: Any) -> list[str]:
    """Checks that GitHub does not require on main. An answer without them counts as none."""
    rules = (branch.get("protection") or {}).get("required_status_checks") or {}
    on = branch.get("protected") is True and rules.get("enforcement_level") in ("non_admins", "everyone")
    return sorted(set(REQUIRED) - set(rules.get("contexts") or [] if on else []))


def unready(repo: Path, name: str) -> list[str]:
    out = []
    if git(repo, "status", "--porcelain").strip():
        out.append("this checkout has changes of its own")
    # GitHub is asked each time, because a review can be taken back.
    with tempfile.TemporaryDirectory() as folder:
        file = str(Path(folder) / "reviews.json")
        steps = (["migration/reviews.py", "fetch", "--repo", name, "--out", file], ["migration/ledger.py", "--complete", "--evidence", file])
        if any(subprocess.run([sys.executable, *step], cwd=repo, capture_output=True).returncode for step in steps):
            out.append("the ledger is not complete: see python3 migration/reviews.py report")
    out += [f"no workflow has the check: {n}" for n in missing_jobs(repo)]
    asked = subprocess.run(["gh", "api", f"repos/{name}/branches/main"], capture_output=True, text=True)
    if asked.returncode:
        return [*out, "GitHub did not say which checks main requires"]
    return out + [f"main does not require the check: {n}" for n in not_required(json.loads(asked.stdout))]


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("action", choices=("ready", "apply"))
    parser.add_argument("--repo", required=True)
    o = parser.parse_args()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", o.repo, re.ASCII):
        parser.error("--repo OWNER/NAME")
    root = HERE.parent
    bad = unready(root, o.repo)
    print(*bad, sep="\n", end="\n" if bad else "")
    if bad:
        return 1
    if o.action == "ready":
        print("The machine finds nothing missing. Whether a person approved it is not checked here.")
        return 0
    files = remove(root)
    problems = left_behind(root, files)
    print(f"removed {len(files)} files. Nothing is committed", *problems, *(f"rewrite by hand: {p}" for p in guides(root)), sep="\n")
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
