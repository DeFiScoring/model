"""The order of the open pull requests, and a manifest that pins every commit in it.

These functions reach nothing. The caller brings the pull requests, the branch tips and a check of ancestry.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from dsi_wire import digest

SCHEMA = "dsi.native-stack-manifest.v1"
OID = re.compile(r"[0-9a-f]{40}", re.ASCII)
REF = re.compile(r"(?!-)(?!.*\.\.)[\w./-]{1,200}", re.ASCII)
Pull = dict[str, Any]
Ancestry = Callable[[str, str], bool | None]
Foreign = Callable[[str, Sequence[str]], bool]
"""Has a commit work that is in none of the others? A merge is no work."""


class StackError(Exception):
    """A refusal with a kind and a code, never with text from a pull request."""

    def __init__(self, kind: str, code: str, detail: str = "") -> None:
        super().__init__(": ".join(x for x in (kind, code, detail) if x))
        self.kind, self.code = kind, code


def from_github(rows: Sequence[Mapping[str, Any]]) -> list[Pull]:
    """Only the fields that matter. Titles and descriptions are left out."""
    return [
        {
            "number": r["number"],
            "state": r["state"],
            "repo": (r["head"].get("repo") or {}).get("full_name"),
            "head": r["head"]["ref"],
            "tip": r["head"]["sha"],
            "base": r["base"]["ref"],
        }
        for r in rows
    ]


def topological(nodes: Sequence[Pull], last: bool = False) -> list[int]:
    """The lowest number first among those whose dependencies are done. `last` takes the highest, for a second order."""
    left = {n["number"]: n["depends_on"] for n in nodes}
    order: list[int] = []
    while left:
        ready = sorted(n for n, needs in left.items() if all(d in order for d in needs))
        if not ready:
            raise StackError("refused", "dependency_cycle", ",".join(map(str, sorted(left))))
        order.append(ready[-1] if last else ready[0])
        del left[order[-1]]
    return order


def below(nodes: Sequence[Pull], number: int) -> set[int]:
    by = {n["number"]: n["depends_on"] for n in nodes}
    seen: set[int] = set()
    queue = list(by[number])
    while queue:
        n = queue.pop()
        if n not in seen:
            seen.add(n)
            queue += by[n]
    return seen


def is_oid(value: object) -> bool:
    return isinstance(value, str) and OID.fullmatch(value) is not None


def is_ref(value: object) -> bool:
    return isinstance(value, str) and REF.fullmatch(value) is not None


def build_manifest(repo: str, root: str, pulls: Sequence[Pull], tips: Mapping[str, str], is_ancestor: Ancestry, foreign: Foreign, only: Sequence[int] | None = None) -> Pull:
    """`only` keeps some numbers and everything below them. The scope is then partial, and a partial run never passes."""
    if not is_oid(tips.get(root)):
        raise StackError("drift", "root_branch_missing")
    heads: dict[str, int] = {}
    numbers: set[int] = set()
    opened = [p for p in pulls if p["state"] == "open"]
    for p in opened:
        if type(p["number"]) is not int or not is_ref(p["head"]) or not is_ref(p["base"]) or not is_oid(p["tip"]):
            raise StackError("usage", "bad_pull_request")
        at = f"#{p['number']}"
        if p["number"] in numbers:
            raise StackError("usage", "duplicate_pull_request", at)
        # Code from a fork is not run here.
        if p["repo"] != repo:
            raise StackError("refused", "head_in_another_repository", at)
        if p["head"] in heads:
            raise StackError("refused", "two_pull_requests_share_a_branch", at)
        numbers.add(p["number"])
        heads[p["head"]] = p["number"]
    by_number = {p["number"]: p for p in opened}
    for wanted in only or []:
        if wanted not in numbers:
            raise StackError("usage", "unknown_pull_request", f"#{wanted}")
    pending = set(numbers if only is None else only)
    selected: dict[int, Pull] = {}
    while pending:
        number = min(pending)
        pending.remove(number)
        p = by_number[number]
        at = f"#{p['number']}"
        if p["head"] not in tips:
            raise StackError("drift", "branch_deleted", at)
        if tips[p["head"]] != p["tip"]:
            raise StackError("drift", "tip_moved", at)
        parent = heads.get(p["base"])
        if parent is None and p["base"] != root:
            # A branch can join several pull requests, so that another one can be based on all of them.
            if p["base"] not in tips:
                raise StackError("refused", "unknown_base", at)
            if foreign(tips[p["base"]], [tips[root], *(o["tip"] for o in opened if o is not p)]):
                raise StackError("refused", "base_has_work_of_its_own", at)
            needs = sorted(o["number"] for o in opened if o is not p and is_ancestor(o["tip"], tips[p["base"]]))
        else:
            needs = [] if parent is None else [parent]
        selected[number] = {"number": number, "head": p["head"], "tip": p["tip"], "base": p["base"], "base_tip": tips[p["base"]], "depends_on": needs}
        pending.update(n for n in needs if n not in selected)
    nodes = list(selected.values())
    topological(nodes)
    scope = "partial" if len(nodes) < len(opened) else "all_open"
    for n in nodes:
        n["contains_base_tip"] = is_ancestor(n["base_tip"], n["tip"])
        # Without the commits the graph would be a guess.
        if n["contains_base_tip"] is None:
            raise StackError("unavailable", "commit_not_fetched", f"#{n['number']}")
        under = below(nodes, n["number"])
        # Work of another pull request that this one carries without naming it as its base.
        n["undeclared"] = sorted(o["number"] for o in nodes if o is not n and o["number"] not in under and is_ancestor(o["tip"], n["tip"]))
    order = topological(nodes)
    by = {n["number"]: n for n in nodes}
    body = {"schema": SCHEMA, "repo": repo, "root": {"ref": root, "tip": tips[root]}, "scope": scope, "order": order, "pulls": [by[n] for n in order]}
    return {**body, "digest": digest(body)}


def manifest_problem(m: Any) -> str | None:
    if not isinstance(m, dict) or m.get("schema") != SCHEMA:
        return "manifest_schema"
    return None if digest({k: v for k, v in m.items() if k != "digest"}) == m.get("digest") else "manifest_changed"


def stale_reasons(manifest: Pull, pulls: Sequence[Pull], tips: Mapping[str, str], is_ancestor: Ancestry) -> list[str]:
    """Why a manifest no longer describes the repository. One reason is enough to make a report on it invalid."""
    problem = manifest_problem(manifest)
    if problem:
        return [problem]
    out = []
    if tips.get(manifest["root"]["ref"]) != manifest["root"]["tip"]:
        out.append("root_moved")
    now = {p["number"]: p for p in pulls if p["state"] == "open"}
    pinned_branches = {manifest["root"]["ref"], *(n["head"] for n in manifest["pulls"])}
    for n in manifest["pulls"]:
        at, p = f"#{n['number']}", now.get(n["number"])
        if p is None:
            out.append(f"closed_or_merged:{at}")
            continue
        if p["base"] != n["base"]:
            out.append(f"base_changed:{at}")
        elif n["base"] not in pinned_branches and tips.get(n["base"]) != n["base_tip"]:
            out.append(f"base_tip_moved:{at}")
        if p["head"] != n["head"] or p["repo"] != manifest["repo"]:
            out.append(f"head_changed:{at}")
            continue
        tip = tips.get(n["head"])
        if tip is None:
            out.append(f"branch_deleted:{at}")
        elif tip != n["tip"]:
            # A commit that was not fetched is called moved, not rewritten.
            out.append(f"{'tip_rewritten' if is_ancestor(n['tip'], tip) is False else 'tip_moved'}:{at}")
        elif p["tip"] != tip:
            # GitHub and Git disagree, for example during a push. Neither is believed.
            out.append(f"tip_unclear:{at}")
    if manifest["scope"] == "all_open":
        out += [f"new_pull_request:#{n}" for n in now if n not in manifest["order"]]
    return sorted(out)
