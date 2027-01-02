"""Answers that need no model: facts of the code index and of Git history, each with the lines that show it.

    answer(question, as_of=) -> None | {workflow, targets, items, facts, found, gaps, answers, reason}
    fact: {text, basis, confidence, evidence: id, note?}

The sentences are templates filled with index facts, so a sentence cannot say more than the index does. Confidence is the
index's own. An empty result is never reported as "there is none": the index cannot see every link.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any

from ..core.canonical import digest, sha256, u16
from ..core.errors import DsiError, fail
from ..core.git import git_read, is_ancestor, list_tree, read_blobs
from ..core.times import iso
from ..knowledge.release.exclusion import excluded
from .code_index import Index, held_blobs, impact, key_of
from .evidence import citation_problem, git_citation, held_out_path, source_evidence
from .patterns import rx, units
from .plain_text import shown_text
from .question import interpret
from .values import stated_values

_TOOL = MappingProxyType({"id": "tool.repository-facts", "role": "repository-analyst", "kind": "tool"})
_LOW = frozenset(("test", "fixture", "test-support"))
#: A name with more definitions than this is too vague to follow links from.
_MAX_DEFINITIONS = 3
_COMMIT = rx(r"[0-9a-f]{40}")
_VALUE_NAME = rx(r"^[\w$.]+$")
_VALUE_FILE = rx(r"\.(?:m?js|cjs|ts|tsx|json|jsonc|md|sql|toml|ya?ml|py|rs)$")
_LINKED = {
    "calls": ("calls", "appears to call"), "imports": ("imports", "appears to import"), "runs": ("runs", "appears to run"), "cites": ("mentions", "mentions"),
}
_READS, _WRITES = rx(r"\bread", "i"), rx(r"\bwrit", "i")
Row = dict[str, Any]
#: (path, language, bytes) -> the facts of one file, as the extractor of the index gives them. {"symbols": [{name, span}]} is what is read.
ExtractFacts = Callable[[str, Any, bytes], Mapping[str, Any]]


def _name_of(n: Mapping[str, Any]) -> str:
    if route := n.get("route"):
        return f"route {_or(route.get('method'), 'ANY')} {route['path']}"
    if table := n.get("table"):
        return f"table `{table}`"
    return f"`{n['symbol']}` in {n['path']}" if n.get("symbol") else n["path"]


def _or(value: Any, other: str) -> Any:
    return other if value is None else value


def _sure(e: Mapping[str, Any], plain: str, hedged: str) -> str:
    return plain if e["confidence"] >= 0.85 else hedged


def _at(e: Mapping[str, Any]) -> Row:
    return {"path": e["source"], "line": e["span"]["line"], "end_line": e["span"]["end_line"]}


def _row(e: Mapping[str, Any], text: str) -> Row:
    return {"text": text, "basis": e["basis"], "confidence": e["confidence"], "at": _at(e)}


def _definitions(target: Mapping[str, Any]) -> list[Row]:
    out = []
    for s in target["matches"]:
        kind, span = "a function" if s["kind"] == "function" else f"a {s['kind']}", s["span"]
        out.append({
            "text": f"`{s['name']}` is defined as {kind} in {s['path']}, lines {span['line']} to {span['end_line']}.", "basis": "definition", "confidence": 1,
            "at": {"path": s["path"], "line": span["line"], "end_line": span["end_line"]},
        })
    return out


class _Nodes:
    """The files and symbols that a question names."""

    def __init__(self, targets: Iterable[Mapping[str, Any]]) -> None:
        self.list: list[dict[str, Any]] = []
        for t in targets:
            if t["kind"] == "path":
                self.list.append({"path": t["name"], "symbol": None})
            elif t["kind"] == "symbol":
                self.list += [{"path": s["path"], "symbol": s["name"]} for s in t["matches"]]
        self._keys = {key_of(n) for n in self.list}
        self._files = {n["path"] for n in self.list if not n["symbol"]}

    def hit(self, n: Mapping[str, Any]) -> bool:
        return bool(n.get("path")) and (key_of(n) in self._keys or n["path"] in self._files)


class RepositoryFacts:
    """See create_repository_facts()."""

    def __init__(
        self, *, index: Index, clone: str | Path, exclusion: Any, now: str, limit: int, max_history: int, extract_facts: ExtractFacts | None,
    ) -> None:
        self.commit: str = index["commit"]
        self._index, self._clone, self._exclusion, self._now = index, clone, exclusion, now
        self._limit, self._max_history, self._extract = limit, max_history, extract_facts
        self._blobs: dict[str, bytes] = {}

    # --- the port of ask() ---

    def historical(self, citation: Mapping[str, Any]) -> bool:
        """An older version is accepted only when its commit is part of the history of the pinned one."""
        return citation["commit"] != self.commit and is_ancestor(self._clone, citation["commit"], self.commit)

    def verify(self, citation: Mapping[str, Any], text: str, *, as_of: str | None = None) -> str | None:
        if citation["kind"] != "git":
            return "document_not_verifiable"
        commit = citation["commit"]
        if not isinstance(commit, str) or _COMMIT.fullmatch(commit) is None:
            return "citation_unreadable"
        try:
            if self._protected(citation["path"], citation["blob"], commit):
                return "evaluation_material"
        except DsiError:
            return "citation_unreadable"
        return citation_problem(self._clone, citation, text)

    def _protected(self, path: str, blob: str, commit: str) -> bool:
        return held_out_path(path) or blob in held_blobs(self._clone, self.commit) or blob in held_blobs(self._clone, commit)

    def answer(self, question: str, *, as_of: str | None = None) -> dict[str, Any] | None:
        q = interpret(question, self._index)
        if q is None:
            return None
        workflow, gaps = q["workflow"], ["name_not_in_index"] if q["unknown"] else []
        targets = [{**t, "matches": self._mainly(t["matches"])} if t["kind"] == "symbol" else t for t in q["targets"]]
        if workflow == "values":
            return self._values_answer(targets, q["unknown"], gaps)
        if not targets:
            return self._collect(workflow, [], [], gaps, reason="name_not_in_index")
        vague = next((t for t in targets if t["kind"] == "symbol" and (
            len(t["matches"]) > _MAX_DEFINITIONS or (len(t["matches"]) > 1 and any(s["path"].endswith(".go") for s in t["matches"]))
        )), None)
        if vague and workflow != "definition":
            return self._collect(workflow, targets, _definitions(vague), [*gaps, "ambiguous_name"], answers=False, reason="ambiguous_name")
        nodes = _Nodes(targets)
        if workflow == "history":
            rows, more = self._history(nodes, as_of)
            return self._collect("history", targets, rows, [*gaps, *more])
        rows = self._rows(workflow, targets, nodes, question)
        own = {n["path"] for n in nodes.list}
        if workflow in ("callers", "impact", "tests") or any(u["from"].get("path") in own for u in self._index["unresolved"]):
            gaps.append("index_cannot_see_every_link")
        return self._collect(workflow, targets, rows, gaps)

    # --- from rows to cited facts ---

    def _role(self, path: str) -> str | None:
        return (self._index["files"].get(path) or {}).get("role")

    def _load(self, oids: Iterable[str]) -> None:
        if need := [o for o in dict.fromkeys(oids) if o not in self._blobs]:
            self._blobs.update(read_blobs(self._clone, need))

    def _blob_of(self, at: Mapping[str, Any]) -> str:
        """The blob of an older version, or the one of the indexed commit."""
        return at.get("blob") or self._index["files"][at["path"]]["blob"]

    def _item(self, row: Row) -> dict[str, Any]:
        at, blob = row["at"], self._blob_of(row["at"])
        self._load([blob])
        data = self._blobs[blob]
        where = {"path": at["path"], "blob": blob, "start_line": at["line"], "end_line": at["end_line"]}
        citation = git_citation(repo=self._index["repo"], commit=at.get("commit", self.commit), data=data, **where)
        text = data[citation["start_byte"] : citation["end_byte"]].decode("utf-8", "replace")
        item = {
            "evidence": source_evidence(citation=citation, text=text, summary="Source lines at a pinned commit.", tool=_TOOL, now=self._now),
            "text": text, "proposal": None, "conflicts_with": [],
        }
        return {**item, "historical": True} if row.get("historical") else item

    def _ordered(self, rows: Sequence[Row]) -> list[Row]:
        """Code first, then documents and decisions, then tests. Within a group the surest link comes first."""
        if all("order" in r for r in rows):
            return sorted(rows, key=lambda r: r["order"])

        def rank(r: Row) -> int:
            role = self._role(r["at"]["path"])
            return 2 if role in _LOW else 1 if role in ("doc", "decision") else 0

        return sorted(rows, key=lambda r: (rank(r), -r["confidence"], u16(r["at"]["path"]), r["at"]["line"], u16(r["text"])))

    def _collect(
        self, workflow: str, targets: Sequence[Mapping[str, Any]], rows: Sequence[Row], gaps: Iterable[str], *, answers: bool = True, reason: str | None = None,
        **more: Any,
    ) -> dict[str, Any]:
        found, items, facts, seen = set(gaps), {}, [], set()
        order = []
        for r in self._ordered(rows):
            at = r["at"]
            if held_out_path(at["path"]) or self._protected(at["path"], self._blob_of(at), at.get("commit", self.commit)):
                found.add("evaluation_material_left_out")
            else:
                order.append(r)
        self._load(self._blob_of(r["at"]) for r in order[: self._limit])
        for r in order:
            if r["text"] in seen:
                continue
            seen.add(r["text"])
            if len(facts) == self._limit:
                continue
            item = self._item(r)
            e = item["evidence"]
            c = e["citations"][0]
            if any(excluded(self._exclusion, {"citation": c, "digest": value}) for value in (e["content_digest"], sha256(self._blobs[c["blob"]]))):
                found.add("evaluation_material_left_out")
                continue
            items[e["id"]] = item
            fact = {"text": r["text"], "basis": r["basis"], "confidence": r["confidence"], "evidence": e["id"]}
            facts.append({**fact, "note": r["note"]} if r.get("note") else fact)
        if len(seen) > self._limit:
            found.add("list_truncated")
        if not facts:
            answers, reason = False, reason or "index_found_nothing"
        return {
            "workflow": workflow, "targets": [{"kind": t["kind"], "name": t["name"]} for t in targets], "items": list(items.values()), "facts": facts,
            "found": len(seen), "gaps": sorted(found, key=u16), "answers": answers, "reason": None if answers else reason, **more,
        }

    def _mainly(self, matches: list[Any]) -> list[Any]:
        """Test and fixture definitions only count when nothing else has the name."""
        return [m for m in matches if self._role(m["path"]) not in _LOW] or matches

    # --- one function for each kind of question ---

    def _rows(self, workflow: str, targets: Sequence[Mapping[str, Any]], nodes: _Nodes, question: str) -> list[Row]:
        match workflow:
            case "definition":
                return [r for t in targets if t["kind"] == "symbol" for r in _definitions(t)]
            case "callers":
                return self._links(nodes, "to", ("calls", "imports", "runs", "cites"))
            case "dependencies":
                return [*self._links(nodes, "from", ("calls", "imports", "runs")), *self._storage(nodes)]
            case "tests":
                return [
                    _row(e, f"{_name_of(e['to'])} {_sure(e, 'exercises', 'appears to exercise')} {_name_of(e['from'])}.")
                    for e in self._index["edges"] if e["type"] == "tested-by" and nodes.hit(e["from"])
                ]
            case "impact":
                return self._impact(nodes)
            case "route":
                return self._route({t["name"] for t in targets if t["kind"] == "route"})
        return self._table({t["name"] for t in targets if t["kind"] == "table"}, question)

    def _links(self, nodes: _Nodes, side: str, types: Sequence[str]) -> list[Row]:
        return [
            _row(e, f"{_name_of(e['from'])} {_sure(e, *_LINKED[e['type']])} {_name_of(e['to'])}.")
            for e in self._index["edges"] if e["type"] in types and nodes.hit(e[side]) and not (nodes.hit(e["from"]) and nodes.hit(e["to"]))
        ]

    def _storage(self, nodes: _Nodes) -> list[Row]:
        verbs = {"reads-table": "reads", "writes-table": "writes", "references-route": "requests"}
        return [
            _row(e, f"{_name_of(e['from'])} {verbs[e['type']]} {_name_of(e['to'])}.")
            for e in self._index["edges"] if e["type"] in verbs and nodes.hit(e["from"])
        ]

    def _impact(self, nodes: _Nodes) -> list[Row]:
        reached = impact(self._index, [key_of(n) if n["symbol"] else n["path"] for n in nodes.list])

        def pair(kind: str, a: str, b: str) -> tuple[str, str, str]:
            return (kind, *sorted((a, b), key=u16))  # type: ignore[return-value]

        between = {pair(e["type"], _id_of(e["from"]), _id_of(e["to"])): e for e in self._index["edges"]}
        rows = []
        for b in reached:
            via, depth = b["via"], b["depth"]
            before = digest(json.loads(via["from"])) if via["from"].startswith("{") else via["from"]
            if e := between.get(pair(via["type"], _id_of(b["node"]), before)):
                steps = f"{depth} {'step' if depth == 1 else 'steps'}"
                text = f'A change can reach {_name_of(b["node"])} in {steps}, the last one by "{via["type"]}".'
                rows.append({"text": text, "basis": via["basis"], "confidence": b["confidence"], "at": _at(e)})
        return rows

    def _route(self, paths: set[str]) -> list[Row]:
        rows = []
        for e in self._index["edges"]:
            route = e["to"].get("route")
            if e["type"] not in ("implements-route", "references-route") or (route or {}).get("path") not in paths:
                continue
            what = f"{_or(route.get('method'), 'Any method')} {route['path']}" + ("" if route.get("match") == "exact" else f" ({route.get('match')} match)")
            verb = _sure(e, "handled", "apparently handled") if e["type"] == "implements-route" else "requested"
            rows.append(_row(e, f"{what} is {verb} by {_name_of(e['from'])}."))
        return rows

    def _table(self, names: set[str], question: str) -> list[Row]:
        verbs, q = {"migrates": "creates or changes", "reads-table": "reads", "writes-table": "writes"}, units(question)
        reads, writes = _READS.search(q) is not None, _WRITES.search(q) is not None
        if reads != writes:
            verbs = {"reads-table": "reads"} if reads else {"writes-table": "writes"}
        return [
            _row(e, f"{_name_of(e['from'])} {_sure(e, '', 'appears to use a query that ')}{verbs[e['type']]} table `{e['to']['table']}`.")
            for e in self._index["edges"] if e["type"] in verbs and e["to"].get("table") in names
        ]

    # --- history ---

    def _history(self, nodes: _Nodes, as_of: str | None) -> tuple[list[Row], list[str]]:
        """Every version of a definition, or of a whole file, up to the indexed commit and the question time.

        The commit subject is a note by its author, not a fact.
        """
        gaps: dict[str, None] = {}
        if git_read(self._clone, ["rev-parse", "--is-shallow-repository"])[1].strip() == b"true":
            gaps["history_is_shallow"] = None
        rows: list[Row] = []
        histories: dict[str, list[Row]] = {}
        for n in nodes.list:
            path = n["path"]
            if path not in histories:
                log = self._log(path, as_of, gaps)
                self._load(c["blob"] for c in log if c["blob"])
                histories[path] = [c for c in log if c["blob"] is None or not excluded(
                    self._exclusion, {"citation": {"path": path}, "digest": sha256(self._blobs[c["blob"]])},
                )]
                if len(histories[path]) != len(log):
                    gaps["evaluation_material_left_out"] = None
            log = histories[path]
            if n["symbol"] and self._extract is None:
                rows += self._indexed_text(n, log, gaps)
            else:
                rows += self._versions(n, log, gaps)
        # The latest versions matter most, and the list still reads from old to new.
        rows.sort(key=lambda r: r["order"])
        if len(rows) > self._limit:
            gaps["list_truncated"] = None
        return rows[-self._limit :], list(gaps)

    def _log(self, path: str, as_of: str | None, gaps: dict[str, None]) -> list[Row]:
        """Commits that touched the path, newest first, each with the blob that it had there."""
        if held_out_path(path):
            gaps["evaluation_material_left_out"] = None
            return []
        until = [f"--until={as_of}"] if as_of else []
        args = ["--literal-pathspecs", "log", "-z", f"--max-count={self._max_history + 1}", "--no-merges", "--format=%H%x09%cI%x09%s",
                *until, self.commit, "--", path]
        log = []
        for line in filter(None, git_read(self._clone, args)[1].decode("utf-8", "replace").split("\0")):
            sha, date, *subject = line.split("\t")
            day = datetime.fromisoformat(date)
            log.append({"sha": sha, "ms": int(day.timestamp()) * 1000, "subject": shown_text(" ".join(subject), 160)})
        if len(log) > self._max_history:
            del log[self._max_history :]
            gaps["history_truncated"] = None
        visible = []
        for c in log:
            tree = list_tree(self._clone, c["sha"])
            entry = next((f for f in tree if f.valid_path and f.path == path and f.mode in ("100644", "100755")), None)
            if entry is not None and self._protected(path, entry.oid, c["sha"]):
                gaps["evaluation_material_left_out"] = None
                continue
            visible.append({**c, "blob": entry.oid if entry is not None else None})
        return visible

    def _version_row(self, n: Mapping[str, Any], log: Sequence[Row], i: int, says: str, span: Mapping[str, int]) -> Row:
        c = log[i]
        return {
            "text": f"Commit {c['sha'][:12]} of {iso(c['ms'])[:10]} {says}.", "basis": "git_history", "confidence": 1, "order": c["ms"] * 1000 + (len(log) - i),
            "historical": True, "note": f"commit subject: {c['subject']}",
            "at": {"commit": c["sha"], "path": n["path"], "blob": c["blob"], "line": span["line"], "end_line": span["end_line"]},
        }

    def _versions(self, n: Mapping[str, Any], log: Sequence[Row], gaps: dict[str, None]) -> list[Row]:
        rows, before = [], None
        for i in reversed(range(len(log))):
            blob = log[i]["blob"]
            data = self._blobs[blob] if blob else b""
            span = self._span(n, data) if blob else None
            now = sha256(data[span["start"] : span["end"]]) if span and span["end"] > span["start"] else None
            if now == before:
                continue
            if now is None or span is None:
                # A removal has no lines to cite, so it is a gap in the list and not a sentence.
                gaps["a_removal_has_no_lines_to_cite"] = None
            else:
                says = "is the oldest one read here that has" if before is None else "changed"
                rows.append(self._version_row(n, log, i, f"{says} {_name_of(n)}", span))
            before = now
        return rows

    def _span(self, n: Mapping[str, Any], data: bytes) -> Mapping[str, int] | None:
        if not n["symbol"]:
            return {"start": 0, "end": len(data), "line": 1, "end_line": data.removesuffix(b"\n").count(b"\n") + 1}
        assert self._extract is not None
        facts = self._extract(n["path"], self._index["files"][n["path"]].get("language"), data)
        return next((s["span"] for s in facts.get("symbols") or () if s["name"] == n["symbol"]), None)

    def _indexed_text(self, n: Mapping[str, Any], log: Sequence[Row], gaps: dict[str, None]) -> list[Row]:
        """Without the extractor nobody can say where an older version of a definition stood.

        What can be shown is which commits have exactly the text that the index points at. Other versions are a gap.
        """
        gaps["other_versions_of_a_definition_not_read"] = None
        found = next((s for s in self._index["symbols"] if s["path"] == n["path"] and s["name"] == n["symbol"]), None)
        now = self._index["files"][n["path"]]["blob"]
        self._load([now])
        text = self._blobs[now][found["span"]["start"] : found["span"]["end"]] if found else b""
        rows, had = [], False
        for i in reversed(range(len(log))):
            data = self._blobs[log[i]["blob"]] if log[i]["blob"] else b""
            at = data.find(text) if text else -1
            if at >= 0 and not had:
                line = data.count(b"\n", 0, at) + 1
                says = "brought back" if rows else "is the oldest one read here that has"
                span = {"line": line, "end_line": line + text.removesuffix(b"\n").count(b"\n")}
                rows.append(self._version_row(n, log, i, f"{says} the indexed text of {_name_of(n)}", span))
            had = at >= 0
        return rows

    # --- values ---

    def _values_answer(self, targets: Sequence[Mapping[str, Any]], unknown: Sequence[str], gaps: Sequence[str]) -> dict[str, Any]:
        names = list(dict.fromkeys([*(t["name"] for t in targets if t["kind"] == "symbol"), *(u for u in unknown if _VALUE_NAME.search(units(u)))]))
        files = self._index["files"]
        paths = sorted((p for p in files if self._role(p) not in _LOW and files[p]["bytes"] <= 400_000 and _VALUE_FILE.search(p)), key=u16)
        self._load(files[p]["blob"] for p in paths)
        rows, distinct = [], {n: set() for n in names}
        for name in names:
            for path in paths:
                for v in stated_values(self._blobs[files[path]["blob"]], name):
                    distinct[name].add(v["value"])
                    rows.append({
                        "text": f"{path}, line {v['line']}, gives `{name}` the value {v['value']}.", "basis": "stated_value", "confidence": 1,
                        "at": {"path": path, "line": v["line"], "end_line": v["line"]},
                    })
        if not rows:
            return self._collect("values", targets, [], gaps, reason="no_stated_value")
        differs = [n for n in names if len(distinct[n]) > 1]
        conflict = {"differs": differs, "values": {n: sorted(values, key=u16) for n, values in distinct.items()}}
        return self._collect("values", targets, rows, ["whether_the_values_must_agree_needs_a_reader"] if differs else [], conflict=conflict)


def _id_of(n: Mapping[str, Any]) -> str:
    return key_of(n) if n.get("path") else digest(n)


def create_repository_facts(
    *, index: Index, clone: str | Path, exclusion: Any, now: str, limit: int = 24, max_history: int = 400, extract_facts: ExtractFacts | None = None,
) -> RepositoryFacts:
    """index: a dsi.code-index.v1 document of load_index(). clone: a repository that holds its commit.

    extract_facts: the extractor of the index, which tells where a definition stood in an older version. This package has
    none. Without it a question about the history of a definition gets the commits that have its indexed text, and a gap.
    """
    if not isinstance(index, Mapping) or index.get("schema") != "dsi.code-index.v1":
        fail("usage", "code_index_malformed")
    return RepositoryFacts(index=index, clone=clone, exclusion=exclusion, now=now, limit=limit, max_history=max_history, extract_facts=extract_facts)
