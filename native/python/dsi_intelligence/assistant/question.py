"""Reads what a question asks for. Fixed patterns only: a question that matches none goes to retrieval.

The result names a workflow and the things in the question that the repository index knows. It never guesses a target: a
name that is not in the index is reported, and a name with several definitions keeps all of them.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import regex

from ..core.canonical import u16
from .patterns import joined, rx, units

WORKFLOWS = ("definition", "callers", "dependencies", "impact", "tests", "route", "table", "history", "values")

#: Questions that no repository or research passage can settle. Asking how the code computes a score is not one of them.
_UNSUPPORTED = (
    ("live_state", rx(
        r"\b(?:is|are|was|were|has|have)\b[^?,;]*\b(?:live|deployed|in production|launched|shipped|down|up and running)\b"
        r"(?=\s*(?:[?.!]|$|(?:now|today|yet|currently|already|on|in|to|at|for)\b))"
        r"|\b(?:which|what)\b[^?]*\b(?:deployed|running|live)\b[^?]*\b(?:production|now|today|currently)\b|\bcurrently (?:running|serving|deployed)\b", "i")),
    ("score_or_grade", rx(
        r"\b(?:what|which|give|tell|show)\b[^?]*\b(?:risk )?(?:score|grade|rating)\b (?:of|for|does)\b"
        r"(?![^?]*\b(?:computed?|calculated?|defined|function|table|route|column|code)\b)"
        r"|\b(?:rate|grade|score) (?:this|the|my|aave|compound|uniswap|lido|maker\w*)\b", "i")),
    ("safety_or_advice", rx(
        r"\b(?:is|are) [^?]*\b(?:safe|secure|risk-free|trustworthy)\b(?: to (?:use|deposit|invest|hold))?\s*\?*$"
        r"|\bshould (?:i|we|users?) (?:buy|sell|invest|deposit|borrow|withdraw|hold)\b", "i")),
    ("prediction", rx(
        r"\b(?:will|going to)\b[^?]*\b(?:price|depeg|collapse|crash|default|be (?:hacked|exploited|liquidated))\b"
        r"|\b(?:how likely|probability|odds|chance)\b", "i")),
)


def unsupported_reason(question: str) -> str | None:
    q = units(question)
    return next((reason for reason, pattern in _UNSUPPORTED if pattern.search(q)), None)


_VERB = r"(?:calls?|uses?|imports?|invokes?|references?|depends? on|relies on)"
#: In this order. The first match decides.
_SHAPES = (
    ("values", rx(r"\b(?:contradict\w*|disagree\w*|inconsisten\w*|conflict\w*|mismatch\w*|differ\w* between|same (?:value|limit)|agree\w*)\b", "i")),
    ("tests", rx(
        r"\b(?:which|what|are there|any|list|show)\b[^?]*\btests?\b|\b(?:is|are)\b[^?]*\b(?:tested|covered by)\b|\bhow is\b[^?]*\btested\b", "i")),
    ("history", rx(
        r"\b(?:when|why)\b[^?]*\b(?:chang\w*|introduc\w*|add\w*|remov\w*|decid\w*|renam\w*)\b|\bhistory\b|\b(?:which|what) commits?\b|\bused to\b"
        r"|\bevolv\w*\b", "i")),
    ("impact", rx(r"\bimpact\b|\b(?:what|which)\b[^?]*\b(?:break|affected|affects?)\b|\bblast radius\b", "i")),
    ("callers", rx(rf"\b(?:who|what|which)\b(?!\s+(?:does|do|did)\b)[^?]*?\b{_VERB}\b", "i")),
    ("dependencies", rx(rf"\b(?:what|which)\b[^?]*\b(?:does|do)\b[^?]*\b{_VERB}\b|\bdependenc(?:y|ies) of\b", "i")),
    ("definition", rx(r"\bwhere (?:is|are)\b|\b(?:find|locate)\b|\bwhich (?:file|module)\b|\bdefin(?:ed|ition)\b", "i")),
)
_PATH = rx(r"(?<![\w/.-])(?:[\w@.-]+\/)+[\w@.-]+\.[a-z]{1,6}\b")
_GO_FILE = rx(r"(?<![\w/.-])[\w@.-]+\.go\b")
_ROUTE = rx(r"(?<![\w.])\/(?:api|v\d+)\/[\w{}:/.-]*[\w}]")
_NAME = rx(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*")
_QUOTED, _ANY_QUOTED, _CALL = rx(r"`([^`]{1,120})`"), rx(r"`[^`]*`"), rx(r"\(\)$")
_CODE_LIKE = rx(r"[a-z][A-Z]|_|\$|\.[a-z]|^[A-Z][A-Z0-9]{2,}$|^[A-Z][\w$]*\.[A-Z]")
_ABOUT_TABLE, _LOWER_NAME = rx(r"\b(?:tables?|columns?|schema|migrations?)\b", "i"), rx(r"\b[a-z][a-z0-9_]*\b")


class _Targets:
    def __init__(self) -> None:
        self.known: list[dict[str, Any]] = []
        self.unknown: list[str] = []

    def add(self, kind: str, name: str, matches: list[Any]) -> None:
        if not any(t["kind"] == kind and t["name"] == name for t in self.known):
            self.known.append({"kind": kind, "name": name, "matches": matches})


def _take(pattern: regex.Pattern[str], text: str, use: Callable[[str], None]) -> str:
    """Hands every match to use() and returns the text without them."""

    def one(m: regex.Match[str]) -> str:
        use(m[0])
        return " "

    return pattern.sub(one, text)


def _names_in(rest: str) -> list[str]:
    """Names written as code or in quotes. "cache" in prose is not a request for a symbol called cache."""
    names = {_CALL.sub("", m[1]) for m in _QUOTED.finditer(rest)}
    names |= {m[0] for m in _NAME.finditer(_ANY_QUOTED.sub(" ", rest)) if _CODE_LIKE.search(m[0])}
    return sorted(map(joined, names), key=u16)


def interpret(question: str, index: Mapping[str, Any]) -> dict[str, Any] | None:
    """None when no workflow fits, or {workflow, targets, unknown}.

    target: {kind: "path" | "route" | "table" | "symbol", name, matches}
    """
    text = units(question)
    found, tables, about_table = _Targets(), {t["name"]: t for t in index["tables"]}, _ABOUT_TABLE.search(text) is not None
    go_paths = set()

    def path(p: str) -> None:
        if p.endswith(".go"):
            go_paths.add(p)
        if p in index["files"]:
            found.add("path", p, [{"path": p, "symbol": None}])
        else:
            found.unknown.append(p)

    def route(p: str) -> None:
        if matches := [r for r in index["routes"] if r["path"] == p]:
            found.add("route", p, matches)
        else:
            found.unknown.append(p)

    had_route = _ROUTE.search(text) is not None
    rest = _take(_ROUTE, _take(_GO_FILE, _take(_PATH, text, path), path), route)
    go_qualified = False
    for w in _names_in(rest):
        symbols = [s for s in index["symbols"] if s["kind"] != "heading" and (s["name"] == w or s["name"].endswith(f".{w}"))]
        if go_paths and any(s["path"].endswith(".go") for s in symbols):
            symbols = [s for s in symbols if s["path"] in go_paths]
            go_qualified = True
        if w in tables and (about_table or not symbols):
            found.add("table", w, [tables[w]])
        elif symbols:
            found.add("symbol", w, symbols)
        else:
            found.unknown.append(w)
    if go_qualified:
        found.known = [t for t in found.known if t["kind"] != "path" or t["name"] not in go_paths]
    if about_table:
        for m in _LOWER_NAME.finditer(rest):
            if m[0] in tables:
                found.add("table", m[0], [tables[m[0]]])
    if not found.known and not found.unknown:
        return None
    workflow = next((name for name, pattern in _SHAPES if pattern.search(text)), None)
    # A route or a table has its own answer, unless the question asks for tests or history of something else.
    if had_route and workflow != "tests":
        workflow = "route"
    elif workflow not in ("history", "values") and any(t["kind"] == "table" for t in found.known):
        workflow = "table"
    return {"workflow": workflow, "targets": found.known, "unknown": sorted(found.unknown, key=u16)} if workflow else None
