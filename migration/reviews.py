"""Says whether the review of a claim in `migration/parity` still counts. It approves nothing.

    python3 migration/reviews.py lines ISSUE                    the lines that a reviewer writes in a GitHub review
    python3 migration/reviews.py fetch --repo OWNER/NAME --out FILE    asks GitHub about each recorded review
    python3 migration/reviews.py report [--evidence FILE]       every gap, by issue, with the next action

A review counts when all of this is true: GitHub says that it is an approval that nobody took back, a person wrote it who wrote none of the
files, its text names this claim with this digest, and the reviewed commit has the same files. Everything else is a gap. Without a fresh
answer of GitHub a review is `unverified`, never `verified`.
"""

import argparse
import datetime
import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

Json = dict[str, Any]
SCHEMA = "dsi.migration.review-evidence.v2"
REPO = "DeFiScoring/model"
OID = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
URL = re.compile(r"https://github\.com/DeFiScoring/model/pull/([1-9][0-9]*)#pullrequestreview-([1-9][0-9]*)")
#: One line for each claim. `approve` is the decision of a person. `repeat` says only that somebody ran the tests again.
LINE = re.compile(r"^dsi-review (approve|repeat) (\S+) (sha256:[0-9a-f]{64})\s*$", re.M)
#: How long an answer of GitHub can be used. A review can be dismissed, and a reviewer can lose the right to review.
HOURS = 24
STANDING = ("admin", "maintain", "write")
NEXT = {
    "missing": "another person reviews it, see `reviews.py lines`",
    "malformed": "correct the record, or set it to null",
    "stale": "a covered file or the claim changed, so another person reviews it again",
    "unverified": "run `reviews.py fetch`, and pass its file",
    "refused": "this review does not count. Another person reviews it",
}


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def claim_id(issue: int, claim: Json, store: bool = False) -> str:
    """A legacy file is in one claim only, so the first one names the claim. The order in the document does not matter."""
    return f"{issue}/store/{claim['path']}" if store else f"{issue}/{min(claim['legacy'])}"


def files(targets: Iterable[str], index: Mapping[str, str]) -> Json:
    """Every tracked file that a claim names, with its blob. A new file in a named directory changes this too."""
    wanted = list(targets)
    exact, folders = set(wanted), tuple(t for t in wanted if t.endswith("/"))
    return {p: b for p, b in index.items() if p in exact or (folders and p.startswith(folders))}


def scope(issue: int, claim: Json, index: Mapping[str, str], store: bool = False) -> str:
    """The digest of all that a review is about. No commit is in it, because a claim cannot name the commit that adds it."""
    covered = {k: v for k, v in claim.items() if k not in ("review", "native", "tests")}
    covered |= {"id": claim_id(issue, claim, store), "native": files(claim.get("native", []), index), "tests": files(claim.get("tests", []), index)}
    # Also the names: a directory in place of its files covers more later.
    covered["names"] = [sorted(claim.get("native", [])), sorted(claim.get("tests", []))]
    return "sha256:" + hashlib.sha256(canonical(covered)).hexdigest()


def parts(review: Any) -> tuple[int, int] | None:
    """The numbers of the pull request and the review, when the record has the right form."""
    if not isinstance(review, dict) or set(review) != {"url", "revision", "scope"} or not all(isinstance(v, str) for v in review.values()):
        return None
    found = URL.fullmatch(review["url"])
    return (int(found[1]), int(found[2])) if found and OID.fullmatch(review["revision"]) and DIGEST.fullmatch(review["scope"]) else None


def fresh(evidence: Any, now: datetime.datetime) -> bool:
    if not isinstance(evidence, dict) or evidence.get("schema") != SCHEMA or evidence.get("repo") != REPO or not isinstance(evidence.get("reviews"), dict):
        return False
    try:
        age = now - datetime.datetime.fromisoformat(str(evidence.get("at")))
    except (ValueError, TypeError):
        return False
    return datetime.timedelta(0) <= age <= datetime.timedelta(hours=HOURS)


def refusal(review: Json, told: Any, name: str) -> str | None:
    """Why the answer of GitHub does not support this record. None when it does."""
    if not isinstance(told, dict):
        return "not_on_github"
    who, writers = told.get("reviewer"), told.get("writers")
    if told.get("state") != "APPROVED":
        return "not_an_approval"
    if told.get("later") is not False:
        return "taken_back_later"
    if told.get("commit") != review["revision"]:
        return "another_revision"
    if told.get("person") is not True or not isinstance(who, str) or not who:
        return "not_a_person"
    if told.get("standing") not in STANDING:
        return "no_right_to_review"
    if not isinstance(writers, list) or not writers or not all(isinstance(w, str) and w for w in writers):
        return "writer_unknown"
    if who.lower() in {w.lower() for w in writers}:
        return "own_work"
    said = [(what, value) for what, about, value in LINE.findall(str(told.get("body", "")).replace("\r\n", "\n")) if about == name]
    approvals = {value for what, value in said if what == "approve"}
    if not approvals:
        return "only_repeated" if said else "another_scope"
    return None if approvals == {review["scope"]} else "another_scope"


def legacy_changed(claim: Json, index: Mapping[str, str]) -> bool:
    """Compare retained legacy files with the claim. A cutover tree can omit them."""
    return any(p in index and index[p].rsplit(" ", 1)[-1] != blob for p, blob in claim.get("legacy", {}).items())


def state(
    issue: int,
    claim: Json,
    index: Mapping[str, str],
    evidence: Any = None,
    now: datetime.datetime | None = None,
    at_revision: Callable[[str], Mapping[str, str] | None] = lambda _: None,
    store: bool = False,
    dirty: frozenset[str] = frozenset(),
) -> tuple[str, str | None]:
    """`verified`, or the kind of gap and its reason. `at_revision` returns the files of a commit."""
    review = claim.get("review")
    if review is None:
        return "missing", None
    numbers = parts(review)
    if numbers is None:
        return "malformed", None
    now_covered = scope(issue, claim, index, store)
    if review["scope"] != now_covered:
        return "stale", None
    if legacy_changed(claim, index):
        return "stale", "legacy_blob_changed"
    if dirty_scope(claim, dirty):
        return "stale", "covered_worktree_has_changes"
    if now is None or not fresh(evidence, now):
        return "unverified", "no_fresh_evidence"
    reason = refusal(review, evidence["reviews"].get(f"{numbers[0]}/{numbers[1]}"), claim_id(issue, claim, store))
    if reason:
        return "refused", reason
    then = at_revision(review["revision"])
    if then is None:
        return "unverified", "revision_not_here"
    if legacy_changed(claim, then):
        return "refused", "revision_has_other_legacy_bytes"
    return ("verified", None) if scope(issue, claim, then, store) == now_covered else ("refused", "revision_has_other_files")


def dirty_paths(root: Path) -> frozenset[str]:
    """Tracked paths different from the index and new paths visible to Git."""
    out = subprocess.check_output(["git", "ls-files", "-m", "-d", "-o", "--exclude-standard", "-z"], cwd=root)
    return frozenset(p for p in out.decode().split("\0") if p)


def dirty_scope(claim: Json, dirty: frozenset[str]) -> bool:
    paths = (*claim.get("native", []), *claim.get("tests", []), *claim.get("legacy", []))
    return any(p in dirty or (p.endswith("/") and any(d.startswith(p) for d in dirty)) for p in paths)


def tree(root: Path) -> Callable[[str], Mapping[str, str] | None]:
    """Path and blob of every file of a commit, or None when this checkout does not have it."""
    known: dict[str, dict[str, str] | None] = {}

    def read(revision: str) -> Mapping[str, str] | None:
        if revision not in known:
            done = subprocess.run(["git", "ls-tree", "-r", "-z", "--end-of-options", revision], cwd=root, capture_output=True)
            rows = (r.split("\t", 1) for r in done.stdout.decode().split("\0") if r)
            known[revision] = {path: f"{meta.split()[0]} {meta.split()[2]}" for meta, path in rows} if done.returncode == 0 else None
        return known[revision]

    return read


def ask(path: str) -> Any:
    done = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    return json.loads(done.stdout) if done.returncode == 0 else None


def pages(path: str, asked: Callable[[str], Any]) -> list[Any] | None:
    """Every page. A page that is missing makes the whole answer unusable."""
    out: list[Any] = []
    for page in range(1, 101):
        rows = asked(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        if not isinstance(rows, list):
            return None
        out += rows
        if len(rows) < 100:
            return out
    return None


def login(user: Any) -> str | None:
    return user["login"] if isinstance(user, dict) and isinstance(user.get("login"), str) else None


def look(repo: str, number: int, review: int, revision: str, targets: Iterable[str], asked: Callable[[str], Any] = ask) -> Json | None:
    """What GitHub says about one review. A name that it does not know stays None, and then the review does not count."""
    all_of = pages(f"repos/{repo}/pulls/{number}/reviews", asked)
    pull = asked(f"repos/{repo}/pulls/{number}")
    mine = next((r for r in all_of or [] if r.get("id") == review), None)
    if all_of is None or mine is None or not isinstance(pull, dict):
        return None
    head = pull.get("head")
    if not isinstance(head, dict):
        return None
    if head.get("sha") != revision:
        commits = pages(f"repos/{repo}/pulls/{number}/commits", asked)
        if not commits or not any(isinstance(c, dict) and c.get("sha") == revision for c in commits):
            return None
    who = login(mine.get("user"))
    permission = asked(f"repos/{repo}/collaborators/{quote(who, safe='')}/permission") if who else None
    if not isinstance(permission, dict) or login(permission.get("user")) != who:
        return None
    # A comment takes nothing back. A new approval says what it covers itself.
    later = any(
        (login(r.get("user")) or "").casefold() == (who or "").casefold() and r.get("state") in ("CHANGES_REQUESTED", "DISMISSED")
        for r in all_of[all_of.index(mine) + 1 :]
    )
    writers: set[str | None] = {login(pull.get("user"))}
    for target in sorted(set(targets)):
        commits = pages(f"repos/{repo}/commits?sha={revision}&path={target.rstrip('/')}", asked)
        writers |= {login(c.get("author")) for c in commits} if commits else {None}
    return {
        "state": mine.get("state"),
        "later": later,
        "commit": mine.get("commit_id"),
        "reviewer": who,
        "person": (mine.get("user") or {}).get("type") == "User",
        "standing": permission.get("permission"),
        "writers": sorted(writers, key=str) if None not in writers else [None],
        "body": "\n".join(m[0] for m in LINE.finditer((mine.get("body") or "").replace("\r\n", "\n"))),
    }


def entries(claims: Mapping[str, Json]) -> list[tuple[int, Json, bool]]:
    """Every claim and every store of all documents."""
    return [(d["issue"], c, store) for _, d in sorted(claims.items()) for key, store in (("claims", False), ("stores", True)) for c in d.get(key, []) if store or c.get("legacy")]


def fetch(repo: str, claims: Mapping[str, Json], at: datetime.datetime, asked: Callable[[str], Any] = ask) -> Json:
    if repo.casefold() != REPO.casefold():
        raise ValueError(f"review evidence must come from {REPO}")
    wanted: dict[str, tuple[int, int, str, set[str]]] = {}
    conflicting: set[str] = set()
    for _, claim, _ in entries(claims):
        numbers = parts(claim.get("review"))
        if numbers:
            key = f"{numbers[0]}/{numbers[1]}"
            revision = claim["review"]["revision"]
            row = wanted.setdefault(key, (*numbers, revision, set()))
            if row[2] != revision:
                conflicting.add(key)
            row[3].update([*claim.get("native", []), *claim.get("tests", [])])
    # One review can cover several claims. Whoever wrote a file of one of them cannot be the reviewer of the others in it.
    answers = {key: None if key in conflicting else look(repo, *row, asked=asked) for key, row in sorted(wanted.items())}
    return {"schema": SCHEMA, "repo": REPO, "at": at.isoformat(), "reviews": answers}


def report(rows: Iterable[tuple[str, str, str | None]]) -> str:
    """Grouped by issue. The result does not depend on the order of the claims."""
    groups: dict[str, list[tuple[str, str, str | None]]] = {}
    for row in rows:
        groups.setdefault(row[0].split("/")[0], []).append(row)
    out = []
    for issue in sorted(groups, key=int):
        out.append(f"#{issue}")
        for name, found, reason in sorted(groups[issue], key=lambda r: r[0]):
            out.append(f"  {name}: {found}{f' ({reason})' if reason else ''}{f'. Next: {NEXT[found]}' if found in NEXT else ''}")
    return "\n".join(out)


def main() -> int:
    from ledger import ROOT, documents, tracked

    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("lines").add_argument("issue", type=int)
    asks = actions.add_parser("fetch")
    asks.add_argument("--repo", required=True)
    asks.add_argument("--out", type=Path, required=True)
    actions.add_parser("report").add_argument("--evidence", type=Path)
    o = parser.parse_args()
    claims, index, now = documents(ROOT), tracked(ROOT, include_mode=True), datetime.datetime.now(datetime.UTC)
    dirty = dirty_paths(ROOT)
    if o.action == "lines":
        selected = [(i, c, s) for i, c, s in entries(claims) if i == o.issue]
        if any(dirty_scope(c, dirty) for _, c, _ in selected):
            print("Covered worktree files differ from the index", file=sys.stderr)
            return 1
        found = [f"dsi-review approve {claim_id(i, c, s)} {scope(i, c, index, s)}" for i, c, s in selected]
        print("\n".join(sorted(found)))
        return int(not found)
    if o.action == "fetch":
        if o.repo.casefold() != REPO.casefold():
            parser.error(f"--repo {REPO}")
        o.out.write_text(json.dumps(fetch(o.repo, claims, now), indent=2) + "\n", encoding="utf-8")
        return 0
    evidence = json.loads(o.evidence.read_text(encoding="utf-8")) if o.evidence else None
    at = tree(ROOT)
    rows = [(claim_id(i, c, s), *state(i, c, index, evidence, now, at, s, dirty)) for i, c, s in entries(claims)]
    print(report(rows))
    bad = sum(r[1] != "verified" for r in rows)
    print(f"{len(rows) - bad} of {len(rows)} reviews are verified. This approves no removal")
    return int(bool(bad))


if __name__ == "__main__":
    raise SystemExit(main())
