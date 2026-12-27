"""Keeps memory in step with Git: a reverted commit ends the experience that came from it.

Commit messages are data that anyone with write access can author. The only thing taken from one is the ID after
"This reverts commit". A false statement can therefore end an entry early, and it can never add or restore one.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..core.errors import fail
from ..core.git import git_read, is_ancestor, list_tree, resolve_commit
from ..core.jsre import SPACE
from ..core.kit import trim
from ..core.times import is_utc

# Only ASCII letters ignore case here, and a line starts after any of these characters.
_FLAGS = re.ASCII | re.IGNORECASE
_BREAK = r"\n\r\u2028\u2029"
_REVERTS = re.compile(rf"(?:\A|(?<=[{_BREAK}]))This reverts commits? ([^\n]*)", _FLAGS)
_BY_NUMBER = re.compile(rf"(?:\A|(?<=[{_BREAK}]))Reverts (?:[\w.-]+/[\w.-]+)?#\d+[{SPACE}]*(?:(?=[{_BREAK}])|\Z)", _FLAGS)
_REVERSING = re.compile("reversing", _FLAGS)
_COMMIT = re.compile(r"\b[0-9a-f]{7,40}\b", _FLAGS)
_FILE = re.compile(r"[\w./-]+\.(?:[cm]?[jt]s|py|sol|rs|go)", re.ASCII)


def _ids_in(message: str) -> list[list[str]]:
    """The IDs after each "This reverts commit". The text after "reversing" names the other side of a merge."""
    return [[c.lower() for c in _COMMIT.findall(_REVERSING.split(m[1], maxsplit=1)[0])] for m in _REVERTS.finditer(message)]


def files_of(argv: Sequence[Any]) -> list[str]:
    """Files that a test command names."""
    return [a.removeprefix("./") for a in argv if isinstance(a, str) and _FILE.fullmatch(a)]


def revision_id(repo: str, sha: str) -> str:
    """Names one commit of one repository in the impact map. A revert of that commit then reaches everything built on it."""
    return f"{repo}@{sha}"


def _has(clone: str | Path, sha: str) -> bool:
    return git_read(clone, ["cat-file", "-e", f"{sha}^{{commit}}"], ok=(0, 1, 128))[0] == 0


def _commits_in(clone: str | Path, *selection: str) -> set[str]:
    return set(git_read(clone, ["rev-list", *selection, "--"])[1].decode("latin-1").split())


def revert_of(clone: str | Path, reverts: Sequence[dict[str, str]], *, pre: str, post: str) -> dict[str, str] | None:
    """The first revert that undid a part of the change from pre to post, or None.

    A reverted merge undoes every commit that it brought in. A revert inside the change itself does not count, because
    the proof was made after it.
    """
    own = _commits_in(clone, post, f"^{pre}")

    def undid(r: dict[str, str]) -> bool:
        if r["by"] in own:
            return False
        if r["reverted"] in own:
            return True
        _, *parents = git_read(clone, ["rev-list", "--parents", "-n", "1", r["reverted"], "--"])[1].decode("latin-1").split()
        return len(parents) > 1 and post in _commits_in(clone, r["reverted"], f"^{parents[0]}")

    return next((r for r in reverts if undid(r)), None)


def read_reverts(*, clone: str | Path, branch: str, since: str | None = None) -> dict[str, Any]:
    """Reverts on the accepted branch, newest first. since limits the range to commits after that one."""
    head = resolve_commit(clone, branch)
    start = None if since is None else resolve_commit(clone, since)
    if start and not is_ancestor(clone, start, head):
        fail("drift", "history_rewritten", "the last commit that was read is not on the branch any more")
    log = git_read(clone, ["log", "-z", "--format=%H%x01%B", f"{start}..{head}" if start else head, "--"])[1].decode("utf-8", "replace")
    reverts: list[dict[str, str]] = []
    unresolved: list[dict[str, str]] = []
    for record in filter(None, log.split("\0")):
        by, _, message = record.partition("\x01")
        by, said = trim(by), _ids_in(message)
        if any(not ids for ids in said):
            unresolved.append({"by": by, "reason": "no_commit_id"})
        for short in (i for ids in said for i in ids):
            status, out = git_read(clone, ["rev-parse", "--verify", "--quiet", "--end-of-options", f"{short}^{{commit}}"], ok=(0, 1, 128))
            sha = out.decode("latin-1").strip()
            if status == 0 and sha != by and is_ancestor(clone, sha, by):
                reverts.append({"reverted": sha, "by": by})
            else:
                unresolved.append({"by": by, "reason": "unknown_commit"})
        # A pull request number does not say which commits it had. Someone has to look.
        if not said and _BY_NUMBER.search(message):
            unresolved.append({"by": by, "reason": "only_a_pull_request_number"})
    return {"head": head, "reverts": reverts, "unresolved": unresolved}


def _would_change(before: Sequence[dict[str, Any]], reverted: Sequence[str]) -> list[str]:
    """Current entries that build on a reverted one, at any distance. A correction of an entry does not build on it."""
    gone = dict.fromkeys(reverted)
    while more := [
        e["id"] for e in before
        if e["id"] not in gone and e["status"] == "current" and any(p != e["supersedes"] and p in gone for p in e["parents"])
    ]:
        gone.update(dict.fromkeys(more))
    return [id for id in gone if id not in reverted]


def sync_history(
    memory: Any, *, clone: str | Path, repo: str, branch: str, since: str | None = None, at: str, dry_run: bool = False,
) -> dict[str, Any]:
    """Applies the reverts to memory and reports what a person has to check. Running it again changes nothing.

    A revert of a revert does not bring an entry back: the code has to be proven again on its new base.
    With dry_run, nothing is written, and the result says what would change.
    """
    if not is_utc(at):
        fail("usage", "as_of_required")
    found = read_reverts(clone=clone, branch=branch, since=since)
    head, reverts, unresolved = found["head"], found["reverts"], found["unresolved"]
    files = {e.path for e in list_tree(clone, head)}
    before = [e for e in memory.entries(as_of=at) if e["repo"] == repo]
    reverted: list[str] = []
    check: list[dict[str, str]] = []
    for e in before:
        if e["status"] in ("reverted", "withdrawn"):
            continue
        hit = next((r for r in reverts if r["reverted"] == e["revision"] or revision_id(repo, r["reverted"]) in e["parents"]), None)
        if hit is None and e["revision"]:
            if _has(clone, e["revision"]) and _has(clone, e["base"]):
                hit = revert_of(clone, reverts, pre=e["base"], post=e["revision"])
            else:
                check.append({"id": e["id"], "reason": "source_commit_unknown"})
        if hit is not None:
            if not dry_run:
                memory.revert(id=e["id"], reverted_by=hit["by"], reason="The source commit was reverted.", at=at)
            reverted.append(e["id"])
        elif e["status"] == "current" and e["revision"] and any(f not in files for f in files_of(e["argv"])):
            check.append({"id": e["id"], "reason": "regression_test_removed"})
    if dry_run:
        dependents = _would_change(before, reverted)
    else:
        was = {e["id"]: e["status"] for e in before}
        dependents = [e["id"] for e in memory.entries(as_of=at) if e["status"] == "parent_changed" and was.get(e["id"]) != "parent_changed"]
    return {"head": head, "reverted": reverted, "dependents": dependents, "check": check, "unresolved": unresolved}
