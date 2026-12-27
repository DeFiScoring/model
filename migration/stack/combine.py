"""Merges a manifest in a private clone. The source is only read, and the clone has no remote to push to."""

import os
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from graph import Ancestry, Foreign, StackError, manifest_problem

LOCK = "native/rust/Cargo.lock"
WHO = {"NAME": "Rehearsal", "EMAIL": "rehearsal@example.invalid", "DATE": "2026-01-01T00:00:00Z"}
# A fixed identity and time, so the same manifest gives the same commits.
ENVIRONMENT = {
    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
    "HOME": "/nonexistent",
    "LC_ALL": "C",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ALLOW_PROTOCOL": "file",
    **{f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER") for key, value in WHO.items()},
}
OPTIONS = ["-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", "-c", "gc.auto=0", "-c", "maintenance.auto=false"]


def git(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(folder), *OPTIONS, *args], env=ENVIRONMENT, check=True, capture_output=True, stdin=subprocess.DEVNULL)
    return done.stdout.decode().strip()


def lines(text: str) -> list[str]:
    return [x for x in text.split("\n") if x]


def ancestry(repo: Path) -> Ancestry:
    """True, False, or None when a commit is not here. Git answers no with exit code 1."""

    def ask(older: str, newer: str) -> bool | None:
        argv = ["git", "-C", str(repo), "merge-base", "--is-ancestor", older, newer]
        return {0: True, 1: False}.get(subprocess.run(argv, env=ENVIRONMENT, capture_output=True).returncode)

    return ask


def foreign(repo: Path) -> Foreign:
    def ask(commit: str, known: Sequence[str]) -> bool:
        return git(repo, "rev-list", "--no-merges", "--max-count=1", commit, "--not", *known) != ""

    return ask


def overlaps(repo: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Paths that more than one pull request changes, each compared with its own base."""
    by: dict[str, list[int]] = {}
    for n in manifest["pulls"]:
        base = git(repo, "merge-base", n["base_tip"], n["tip"])
        for p in lines(git(repo, "diff", "--name-only", "--no-renames", f"{base}..{n['tip']}")):
            by.setdefault(p, []).append(n["number"])
    return [{"path": p, "pulls": sorted(v)} for p, v in sorted(by.items()) if len(v) > 1]


def combine(source: Path, folder: Path, manifest: dict[str, Any], order: Sequence[int] | None = None) -> dict[str, Any]:
    """A pull request with a conflict is left out, and everything above it is blocked.

    Two branches that each add a Rust crate always meet in Cargo.lock. That file is calculated, so it keeps the first
    version here, is named in the row, and the checks write it again before anything is built.
    """
    problem = manifest_problem(manifest)
    if problem:
        raise StackError("drift", problem)
    if folder.exists():
        raise StackError("refused", "work_directory_exists")
    git(source, "clone", "--quiet", "--shared", "--no-checkout", "--no-tags", str(source), str(folder))
    git(folder, "remote", "remove", "origin")
    for oid in [manifest["root"]["tip"], *(p["tip"] for p in manifest["pulls"])]:
        try:
            git(folder, "cat-file", "-e", f"{oid}^{{commit}}")
        except subprocess.CalledProcessError:
            raise StackError("unavailable", "commit_not_fetched", oid) from None
    git(folder, "checkout", "--quiet", "--detach", manifest["root"]["tip"])
    by = {p["number"]: p for p in manifest["pulls"]}
    lost: set[int] = set()
    merges = []
    for number in manifest["order"] if order is None else order:
        n = by[number]
        row: dict[str, Any] = {"number": number, "tip": n["tip"], "outcome": "merged", "conflicts": [], "recalculated": []}
        merges.append(row)
        if lost.intersection(n["depends_on"]):
            lost.add(number)
            row["outcome"] = "blocked"
            continue
        try:
            git(folder, "merge", "--quiet", "--no-ff", "--no-edit", "-m", f"rehearse #{number}", n["tip"])
        except subprocess.CalledProcessError:
            conflicts = sorted(lines(git(folder, "diff", "--name-only", "--diff-filter=U")))
            if not conflicts:
                raise StackError("internal", "merge_failed_without_conflict", f"#{number}") from None
            if conflicts == [LOCK] and git(folder, "ls-files", "--unmerged", "--", LOCK).count("\n") >= 1:
                git(folder, "checkout", "--quiet", "--ours", "--", LOCK)
                git(folder, "add", "--", LOCK)
                git(folder, "commit", "--quiet", "--no-edit")
                row["recalculated"] = conflicts
                continue
            git(folder, "merge", "--abort")
            lost.add(number)
            row.update(outcome="conflict", conflicts=conflicts)
    # The lock is left out of the comparison of two orders, because its first version depends on the order.
    listing = [x for x in lines(git(folder, "ls-tree", "-r", "HEAD")) if not x.endswith(f"\t{LOCK}")]
    return {"merges": merges, "commit": git(folder, "rev-parse", "HEAD"), "tree": git(folder, "rev-parse", "HEAD^{tree}"), "listing": listing}
