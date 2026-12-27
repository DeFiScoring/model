"""Lists what is left of the JavaScript version: every file, who still uses it, what replaces it and what is missing. It approves nothing.

    python3 migration/register.py               print docs/migration/register.md
    python3 migration/register.py --write       write it
    python3 migration/register.py --summary     only the counts

The claims come from `ledger.py`. This adds the use, which it reads from the source. A load through a computed
name is not seen, so a use can be missed. It is never a reason to remove a file.
"""

import argparse
import collections
import json
import posixpath
import re
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ledger import NEW, ROOT, Report, is_script, load, tracked  # noqa: E402

OUT = "docs/migration/register.md"
USES = {
    "active": "No recorded replacement. The JavaScript version is the only one",
    "deprecated": "Replaced. Only the old command line and the old tests still load it",
    "compatibility": "Replaced. A native test or tool names it, and compares with it in a separate checkout of the frozen version",
    "test": "A test, or a tool that a person starts by hand. Its native tests are recorded",
    "fixture": "Input or code that only tests, evaluations and measurements load",
    "removable": "Replaced and independently reviewed, and no other file that stays needs it",
}
IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\bnew URL\(\s*)['"`](\.[^'"`]+)['"`]""")
#: A path of a script in the text of another file.
NAMED = re.compile(r"[\w./-]+\.(?:mjs|cjs|js)\b")
TESTS = ("test/", "evaluation/", "benchmarks/")
#: Who works on files without a claim.
OPEN = {issue: "They run pinned JavaScript of the website and compare with it. #231 finds them another home, because Rust must not contain it (#224)" for issue in (111, 112)}


@dataclass
class Entry:
    path: str
    issue: int
    state: str
    reviewed: bool
    use: str = ""
    #: Scripts that load it.
    users: list[str] = field(default_factory=list)


def imports(texts: Mapping[str, str]) -> dict[str, set[str]]:
    """Which scripts load a script."""
    out: dict[str, set[str]] = collections.defaultdict(set)
    for path, text in texts.items():
        for target in IMPORT.findall(text) if is_script(path) else ():
            found = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            if found in texts and found != path:
                out[found].add(path)
    return out


def named(texts: Mapping[str, str]) -> set[str]:
    """Scripts that native code, native tests or the tools of the migration name with their path. Documents and lists do not count."""
    code = (t for p, t in texts.items() if p.startswith(("native/", "migration/")) and p.endswith((".py", ".go", ".rs", ".ts")))
    return {m for t in code for m in NAMED.findall(t)}


def use_of(path: str, row: Any, users: set[str], compared: set[str], rows: Mapping[str, Any]) -> str:
    if row.state in ("open", "stale"):
        return "active"
    if row.reviewed and all(rows[u].reviewed and rows[u].state in ("ported", "retired") for u in users if u in rows):
        return "removable"
    if path in compared and "/" in path:  # The tools of the migration name the files at the top only to remove them.
        return "compatibility"
    if path.startswith(TESTS):
        parts = path.split("/")
        return "fixture" if {"fixtures", "support", "heldout"} & set(parts) or (users and not path.endswith(".test.mjs")) else "test"
    return "deprecated"


def entries(report: Report, texts: Mapping[str, str]) -> list[Entry]:
    users, compared = imports(texts), named(texts)
    files = {p: r for p, r in report.files.items() if r.blob is not None and is_script(p)}
    return [Entry(p, r.issue, r.state, r.reviewed, use_of(p, r, users[p], compared, files), sorted(users[p])) for p, r in sorted(files.items())]


def missing(group: list[Entry], claim: Mapping[str, Any] | None) -> list[str]:
    """What has to happen before a person can decide about these files."""
    if claim is None:
        known = [OPEN[group[0].issue]] if group[0].issue in OPEN else []
        return ["A replacement with tests, or a reason to retire them", *known, "Then an independent review"]
    out = ["Port the later change, and compare the new blob"] if any(e.state == "stale" for e in group) else []
    # The replacement of a test is a test, and shows itself.
    if claim["state"] == "ported" and set(claim["tests"]) <= set(claim["native"]) and not all(e.path.startswith(TESTS) for e in group):
        out.append("A test. The recorded one is the replacement itself")
    return out + ([] if all(e.reviewed for e in group) else ["An independent review of the native files and tests"])


def code(names: list[str]) -> str:
    return ", ".join(f"`{n}`" for n in names)


def outside(group: list[Entry], where: Mapping[str, str]) -> list[str]:
    """Other groups that load a file of this one. They have to go before it or together with it."""
    mine = {e.path for e in group}
    return sorted({where[u] for e in group for u in e.users if u not in mine and u in where}, key=lambda n: (int(n.split(".")[0]), int(n.split(".")[1])))


def counts(rows: list[Entry]) -> str:
    total = collections.Counter(e.use for e in rows)
    lines = ["| Use | Files | Meaning |", "|---|---|---|", *(f"| {u} | {total[u]} | {text} |" for u, text in USES.items()), f"| All | {len(rows)} | |"]
    return "\n".join(lines)


def text_of(rows: list[Entry], claims: Mapping[str, Any], commit: str) -> str:
    left = {e.path: e for e in rows}
    groups: list[tuple[str, int, Mapping[str, Any] | None, list[Entry]]] = []
    for document in sorted(claims.values(), key=lambda d: int(d["issue"])):
        for number, claim in enumerate(document["claims"], 1):
            found = [left.pop(p) for p in sorted(claim["legacy"]) if p in left]
            if found:
                groups.append((f"{document['issue']}.{number}", document["issue"], claim, found))
    for issue in sorted({e.issue for e in left.values()}):
        groups.append((f"{issue}.0", issue, None, [e for e in left.values() if e.issue == issue]))
    groups.sort(key=lambda g: (g[1], int(g[0].split(".")[1])))
    where = {e.path: name for name, _, _, group in groups for e in group}
    out = []
    for name, issue, claim, group in groups:
        kinds = collections.defaultdict(list)
        for e in group:
            kinds[e.use].append(e.path)
        size = f"{len(group)} file{'s' if len(group) > 1 else ''}"
        out += ["", f"### {name}, [#{issue}](https://github.com/DeFiScoring/model/issues/{issue}): {claim['state'] if claim else 'open'}, {size}", ""]
        out += [f"- **{use}:** {code(kinds[use])}" for use in USES if kinds[use]]
        if claim:
            shown = [("Replaced by", claim.get("native", [])), ("Shown by", claim.get("tests", []))]
            out += [f"- {label}: {code(paths)}" for label, paths in shown if paths]
            out += [f"- Retired because: {claim['reason']}"] if claim.get("reason") else []
            out += [f"- Differences: {len(claim['differences'])}, see `migration/parity/{issue}.json`"] if claim.get("differences") else []
        needed = outside(group, where)
        out += [f"- Loaded by: {', '.join(needed)}"] if needed else []
        out += [f"- Missing: {'. '.join(todo)}." for todo in [missing(group, claim)] if todo]
    return HEAD.replace("COMMIT", commit) + counts(rows) + GROUPS + "\n".join(out) + "\n"


HEAD = """# What is left of the JavaScript version

`python3 migration/register.py --write` makes this file from the claims in [`migration/parity`](../../migration/parity/README.md) and the source. Do not edit it.
It was made from the files after commit `COMMIT`. Nothing checks its age, so run the command again before you use it.
It lists tracked JavaScript and the Node files of the repository. It approves nothing: [the guide](README.md#remove-javascript) says what comes before a removal.

"""
GROUPS = """

All of these files are removed in one step, with `migration/cutover.py`, and never one by one. `Loaded by` shows why: most groups need each other.
It does not show a load through a computed name. The old command line loads every `command.mjs` that way.

## Groups

A group is one claim, with its number in the file of its issue. `.0` holds the files without a claim.
"""


def read(root: Path) -> tuple[Report, dict[str, str], dict[str, Any]]:
    kinds = (".mjs", ".cjs", ".js", ".py", ".go", ".rs", ".ts")
    texts = {p: (root / p).read_text(encoding="utf-8", errors="replace") for p in tracked(root) if p.endswith(kinds) and (is_script(p) or p.startswith(NEW))}
    claims = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in (root / "migration/parity").glob("*.json")}
    return load(root), texts, claims


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--summary", action="store_true")
    o = parser.parse_args()
    report, texts, claims = read(ROOT)
    if report.problems:
        print(*report.problems, sep="\n", file=sys.stderr)
        return 1
    rows = entries(report, texts)
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
    whole = text_of(rows, claims, commit)
    if o.write:
        (ROOT / OUT).write_text(whole, encoding="utf-8")
    else:
        sys.stdout.write(counts(rows) + "\n" if o.summary else whole)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
