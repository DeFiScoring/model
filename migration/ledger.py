"""The parity ledger: for every legacy file, command and store, what replaces it and which test shows that.

    python3 migration/ledger.py                      check the claims and print the state for each issue
    python3 migration/ledger.py --open [ISSUE]       list what has no claim yet
    python3 migration/ledger.py --fill ISSUE PATH... print the entries of these files for a claim
    python3 migration/ledger.py --complete --evidence FILE    fail unless nothing is open and everything is reviewed
    python3 migration/ledger.py --recorded           for after the removal: the same, but a review only has to be recorded

Each issue writes its claims in migration/parity/ISSUE.json. A claim names the exact content of each legacy file. When a reviewed fix
changes that file later, the claim is stale until its issue ports the fix too. `reviews.py` says which reviews count. A claim is no proof and no approval.
"""

import argparse
import collections
import datetime
import json
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reviews  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = {".js", ".mjs", ".cjs", ".jsx", ".es6"}
MANIFESTS = {"package.json", "package-lock.json", "npm-shrinkwrap.json", ".npmrc", ".nvmrc"}
# A command is native when its program is in the repository, not only when the list says so.
PROGRAMS = {
    "dsi": "native/rust/crates/dsi-cli/src/main.rs",
    "dsi-anomaly": "native/rust/crates/dsi-anomaly/bin/main.rs",
    "dsi-authority": "native/rust/crates/dsi-authority/src/main.rs",
    "dsi-engineering": "native/go/cmd/dsi-engineering/main.go",
    "dsi-exercise": "native/go/cmd/dsi-exercise/main.go",
    "dsi-intelligence": "native/python/dsi_intelligence/entrypoints/cli.py",
}
NEW = ("native/", "migration/", "docs/migration/")
OID = re.compile(r"[0-9a-f]{40}")
STATES = ("ported", "kept", "retired", "open", "stale")


@dataclass
class Row:
    """One legacy file."""

    issue: int
    blob: str | None
    removed_later: bool
    state: str = "open"
    reviewed: bool = False


@dataclass
class Store:
    """One private store. Claimed means that its new writer and its tests are named."""

    issue: int
    claimed: bool = False
    reviewed: bool = False


@dataclass
class Report:
    files: dict[str, Row]
    commands: dict[str, tuple[int, bool]]
    stores: dict[str, Store]
    problems: list[str] = field(default_factory=list)

    def complete(self) -> list[str]:
        """What is still missing before a person can decide on the cutover."""
        out = [f"{path}: {row.state}" for path, row in self.files.items() if row.state in ("open", "stale")]
        out += [f"{path}: not reviewed" for path, row in self.files.items() if row.state in ("ported", "retired") and not row.reviewed]
        out += [f"command {name}: not ported" for name, (_, done) in self.commands.items() if not done]
        out += [f"store {path}: no migration" for path, s in self.stores.items() if not s.claimed]
        out += [f"store {path}: not reviewed" for path, s in self.stores.items() if s.claimed and not s.reviewed]
        return self.problems + out


def tracked(root: Path, *, include_mode: bool = False) -> dict[str, str]:
    """Path and blob of every file in the index, with modes when binding review scope."""
    out = subprocess.run(["git", "ls-files", "-s", "-z"], cwd=root, check=True, stdout=subprocess.PIPE).stdout.decode()
    rows = (entry.split("\t", 1) for entry in out.split("\0") if entry)
    return {path: " ".join(meta.split()[:2]) if include_mode else meta.split()[1] for meta, path in rows}


def is_script(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in SCRIPTS or path in MANIFESTS


def nearest(path: str, issues: dict[str, int]) -> int | None:
    """The issue that has most files in the closest directory. A file that came later has no entry in the inventory."""
    for parent in PurePosixPath(path).parents:
        prefix = "" if str(parent) == "." else f"{parent}/"
        found = collections.Counter(issue for p, issue in issues.items() if p.startswith(prefix)) if prefix else None
        if found:
            return found.most_common(1)[0][0]
    return None


Counts = Callable[[int, dict[str, Any], bool], bool]


def build(index: dict[str, str], inventory: Any, commands: Any, stores: Any, claims: dict[str, Any], counts: Counts = lambda *_: False) -> Report:
    """Everything is an argument, so that a test needs no repository. `counts` says whether the review of a claim or a store counts, see reviews.py."""
    issues: dict[str, int] = {path: issue for path, _, issue, _ in inventory["files"]}
    issues |= {row["path"]: row["issue"] for row in inventory["pending_candidates"] if row["path"] not in issues}
    problems: list[str] = []
    files: dict[str, Row] = {}
    baseline = {row[0]: row[1] for row in inventory["files"]}
    for path in sorted({*baseline, *(p for p in index if not p.startswith(NEW))}):
        issue = issues.get(path) or nearest(path, issues)
        if issue is None:
            # New files at the top belong to the ownership map and are no legacy, unless they are scripts.
            if is_script(path):
                problems.append(f"{path}: no issue is responsible")
            continue
        files[path] = Row(issue, index.get(path), path not in index)
        if not is_script(path) and path in index:
            files[path].state, files[path].reviewed = "kept", True
    here = {program for program, file in PROGRAMS.items() if file in index}
    listed = [c for c in commands["commands"] if c["legacy"]]
    names: dict[str, tuple[int, bool]] = {c["name"]: (c["issue"], c["state"] == "native" and c["program"] in here) for c in listed}
    kept: dict[str, Store] = {s["path"]: Store(s["issue"]) for s in stores["stores"]}
    seen: set[str] = set()
    for source, document in sorted(claims.items()):
        problems += [f"{source}: {p}" for p in apply(document, source, index, files, kept, seen, counts)]
    return Report(files, names, kept, problems)


def exists(target: Any, index: dict[str, str]) -> bool:
    if not isinstance(target, str) or not target.startswith(("native/", "migration/", "contracts/")):
        return False
    return target in index or (target.endswith("/") and any(p.startswith(target) for p in index))


def apply(document: Any, source: str, index: dict[str, str], files: dict[str, Row], stores: dict[str, Store], seen: set[str], counts: Counts) -> Iterable[str]:
    """Marks what a document claims, and yields what is wrong with it."""
    if not isinstance(document, dict) or document.get("schema") != "dsi.migration.parity.v1" or f"{document.get('issue')}.json" != source:
        yield "no claim document of this issue"
        return
    issue = document["issue"]
    removed = not any(is_script(p) for p in index if not p.startswith(NEW))
    for number, claim in enumerate(document.get("claims", [])):
        at = f"claim {number}"
        state, native, tests = claim.get("state"), claim.get("native", []), claim.get("tests", [])
        if state not in ("ported", "retired") or not claim.get("legacy"):
            yield f"{at}: needs a state and legacy files"
            continue
        if state == "ported" and not (native and tests):
            yield f"{at}: a ported file needs its native files and tests"
            continue
        if state == "retired" and not claim.get("reason"):
            yield f"{at}: a retired file needs a reason"
            continue
        missing = [t for t in [*native, *tests] if not exists(t, index)]
        if missing:
            yield f"{at}: not tracked: {', '.join(map(str, missing))}"
            continue
        if state_of(claim) == "malformed":
            yield f"{at}: the review needs url, revision and scope, or null"
        accepted = counts(issue, claim, False)
        for path, blob in claim["legacy"].items():
            if path not in files and removed:
                # It came after the inventory, so after the removal only this claim still names it.
                files[path] = Row(issue, None, removed_later=True)
            row = files.get(path)
            if row is None or row.issue != issue:
                yield f"{at}: {path} does not belong to issue {issue}"
            elif path in seen:
                yield f"{at}: {path} is claimed twice"
            elif not OID.fullmatch(str(blob)):
                yield f"{at}: {path} needs the blob that was compared"
            else:
                seen.add(path)
                row.state = "stale" if row.blob is not None and row.blob != blob else state
                row.reviewed = row.state != "stale" and accepted
    for number, claim in enumerate(document.get("stores", [])):
        path, native, tests = claim.get("path"), claim.get("native", []), claim.get("tests", [])
        if path not in stores or stores[path].issue != issue:
            yield f"store {number}: not a store of issue {issue}"
        elif not native or not tests or not all(exists(t, index) for t in [*native, *tests]):
            yield f"store {number}: needs tracked native files and tests"
        else:
            if state_of(claim) == "malformed":
                yield f"store {number}: the review needs url, revision and scope, or null"
            stores[path] = Store(issue, claimed=True, reviewed=counts(issue, claim, True))


def state_of(claim: dict[str, Any]) -> str | None:
    """The form of a review only. Whether it counts is for `counts`."""
    review = claim.get("review")
    return None if review is None or reviews.parts(review) else "malformed"


def documents(root: Path) -> dict[str, Any]:
    return {p.name: json.loads(p.read_text(encoding="utf-8")) for p in (root / "migration/parity").glob("*.json")}


def load(root: Path, evidence: Any = None, now: datetime.datetime | None = None, recorded: bool = False) -> Report:
    """Without evidence that is fresh at `now`, no review counts. `recorded` is for after the removal, when the native files change again."""

    def read(path: str) -> Any:
        return json.loads((root / path).read_text(encoding="utf-8"))

    index, at = tracked(root), reviews.tree(root)
    current = {} if recorded else tracked(root, include_mode=True)
    dirty = frozenset() if recorded else reviews.dirty_paths(root)
    commands = read("native/rust/crates/dsi-cli/commands.v1.json")

    def counts(issue: int, claim: dict[str, Any], store: bool) -> bool:
        if recorded:
            return reviews.parts(claim.get("review")) is not None
        return reviews.state(issue, claim, current, evidence, now, at, store, dirty)[0] == "verified"

    return build(index, read("migration/legacy-inventory.v1.json"), commands, read("migration/stores.v1.json"), documents(root), counts)


def table(report: Report) -> str:
    lines = ["| Issue | " + " | ".join(s.capitalize() for s in STATES) + " | Reviewed | Commands | Stores | Stores reviewed |", "|---" * (len(STATES) + 5) + "|"]
    issues = sorted({r.issue for r in report.files.values()})
    for issue in [*issues, None]:
        rows = [r for r in report.files.values() if issue in (None, r.issue)]
        states = collections.Counter(r.state for r in rows)
        claimed = [r for r in rows if r.state in ("ported", "retired")]

        def done(items: list[tuple[int, bool]], issue: int | None = issue) -> str:
            mine = [d for i, d in items if issue in (None, i)]
            return f"{sum(mine)}/{len(mine)}" if mine else ""

        stores = report.stores.values()
        kept = f"{done([(s.issue, s.claimed) for s in stores])} | {done([(s.issue, s.reviewed) for s in stores])}"
        lines.append(
            f"| {f'#{issue}' if issue else 'All'} | {' | '.join(str(states[s]) for s in STATES)} "
            f"| {sum(r.reviewed for r in claimed)}/{len(claimed)} | {done(list(report.commands.values()))} | {kept} |"
        )
    return "\n".join(lines)


def main() -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    p.add_argument("--open", nargs="?", const=0, type=int, metavar="ISSUE")
    p.add_argument("--fill", nargs="+", metavar=("ISSUE", "PATH"))
    gate = p.add_mutually_exclusive_group()
    gate.add_argument("--complete", action="store_true")
    gate.add_argument("--recorded", action="store_true")
    p.add_argument("--evidence", type=Path, metavar="FILE", help="what `reviews.py fetch` wrote. Without it no review counts")
    a = p.parse_args()
    evidence = json.loads(a.evidence.read_text(encoding="utf-8")) if a.evidence else None
    report = load(ROOT, evidence, datetime.datetime.now(datetime.UTC), a.recorded)
    if a.fill:
        issue, wanted = int(a.fill[0]), a.fill[1:]
        entries = {p: r.blob for p, r in report.files.items() if r.issue == issue and r.blob and is_script(p) and any(p == w or p.startswith(w) for w in wanted)}
        print(json.dumps(entries, indent=2))
        return 0 if entries else 1
    if a.open is not None:
        for path, row in report.files.items():
            if row.state in ("open", "stale") and a.open in (0, row.issue):
                print(f"#{row.issue}\t{row.state}\t{path}")
        return 0
    print(table(report))
    missing = report.complete() if a.complete or a.recorded else report.problems
    for text in missing[:50]:
        print(text, file=sys.stderr)
    if a.complete:
        print(f"{len(missing)} things are missing before a person can decide on the cutover" if missing else "Nothing is missing. A person decides on the cutover")
    elif a.recorded:
        print(f"{len(missing)} things are missing" if missing else "Every claim names a review. Nobody asked GitHub about them")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
