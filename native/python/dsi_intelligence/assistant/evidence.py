"""Evidence for `dsi-intelligence ask`: exact spans of pinned Git objects, and their verification.

The assistant takes evidence through a port, so the repository index and research retrieval can replace the simple word
search below:

    search(question=, revision=, release=, as_of=) -> {items, gaps}
    item: {evidence: Evidence v1, text, proposal: None | {ref}, conflicts_with: [evidence id]}
    verify(citation, text, as_of=) -> None when it holds, or a reason
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any

from ..core.canonical import digest, sha256, u16
from ..core.contracts import assert_contract, in_scope
from ..core.errors import DsiError, fail
from ..core.git import TreeEntry, git_read, list_tree, read_blobs, resolve_commit
from ..core.kit import evaluation_path, trim
from ..knowledge.release.exclusion import excluded
from ..retrieval.numbers import log
from .patterns import rx

_TOOL = MappingProxyType({"id": "tool.git-evidence", "role": "repository-analyst", "kind": "tool"})
_TEXT_FILE = rx(r"\.(?:m?js|cjs|ts|json|md|sql|toml|ya?ml|txt|sh|css|html|py|rs|go)$")
_STOP = frozenset(
    "a an and are as at be by can do does for from has how in is it its of on or that the this to was what when where which who why will with".split())
_JOINT, _WORD = rx(r"([a-z])([A-Z])"), rx(r"[a-z]{2,}|\d+")
#: Paths that may hold evaluation cases or answers. This is wider than evaluation_path(), because the assistant shows text to
#: a reader and a model. Leaving out one harmless file costs less than showing one answer.
_HELD_OUT = (
    rx(r"(?:^|[/._-])(?:held[-_]?outs?|hold[-_]?outs?|goldens?)(?=$|[/._-])", "i"),
    rx(r"(?:^|\/)(?:[^/]*[-_.])?eval(?:uation)?s?[-_]?(?:sets?|data(?:sets?)?|cases?|answers?|tasks?)(?=$|[/._-])", "i"),
    rx(r"(?:^|\/)[^/]*[-_]eval(?:uation)?s?\/", "i"),
    rx(r"(?:^|\/)(?:[^/]*[-_.])?answers?(?:[-_.][^/]*)?\.(?:jsonl?|csv|tsv|ya?ml|md|txt)$", "i"),
    rx(r"(?:^|\/)fixtures\/(?:.*\/)?tasks\.jsonl?$", "i"),
)


def held_out_path(p: str) -> bool:
    return evaluation_path(p) or any(pattern.search(p) for pattern in _HELD_OUT)


def evaluation_blobs(entries: Iterable[TreeEntry]) -> set[str]:
    """Detect exact copies of restricted evaluation content anywhere in the pinned tree."""
    return {f.oid for f in entries if f.type == "blob" and f.bytes and f.valid_path and held_out_path(f.path)}


def _words(s: str) -> list[str]:
    return [m[0] for m in _WORD.finditer(_JOINT.sub(r"\1 \2", s).lower()) if m[0] not in _STOP]


def _line_starts(data: bytes) -> list[int]:
    """Byte offset at which each line starts."""
    at, i = [0], data.find(b"\n")
    while 0 <= i < len(data) - 1:
        at.append(i + 1)
        i = data.find(b"\n", i + 1)
    return at


def git_citation(*, repo: str, commit: str, path: str, blob: str, data: bytes, start_line: int, end_line: int) -> dict[str, Any]:
    """A contract citation for whole lines of a file."""
    at = _line_starts(data)
    if not 1 <= start_line <= len(at) or not 0 <= end_line <= len(at):
        fail("usage", "bad_line_range")
    start, end = at[start_line - 1], at[end_line] if end_line < len(at) else len(data)
    return assert_contract("citation", {
        "schema": "dsi.citation.v1", "kind": "git", "repo": repo, "commit": commit, "path": path, "blob": blob, "start_line": start_line, "end_line": end_line,
        "start_byte": start, "end_byte": end, "span_sha256": sha256(data[start:end]),
    })


def source_evidence(*, citation: Mapping[str, Any], text: str, summary: str, tool: Mapping[str, Any], now: str, **changes: Any) -> dict[str, Any]:
    """The evidence record of one cited text."""
    return assert_contract("evidence", {
        "schema": "dsi.evidence.v1", "id": f"evidence.{digest(citation)[:16]}", "kind": "source-code", "trust": "deterministic", "admission": "admitted",
        "classification": "public", "summary": summary, "content_digest": sha256(text), "citations": [citation], "produced_by": dict(tool), "produced_at": now,
        "parents": [], **changes,
    })


def citation_problem(clone: str | Path, c: Mapping[str, Any], text: str) -> str | None:
    """Reads the cited span again from Git. None when it holds, or the reason when it does not."""
    try:
        args = ["--literal-pathspecs", "ls-tree", "-z", "--full-tree", c["commit"], "--", c["path"]]
        row = git_read(clone, args)[1].partition(b"\0")[0]
        fields, _, path = row.partition(b"\t")
        mode, _, object_id = fields.partition(b" blob ")
        if path != c["path"].encode() or mode not in (b"100644", b"100755") or object_id != c["blob"].encode():
            return "blob_not_at_path"
        data = read_blobs(clone, [c["blob"]])[c["blob"]]
        again = git_citation(data=data, **{k: c[k] for k in ("repo", "commit", "path", "blob", "start_line", "end_line")})
        if again["start_byte"] != c["start_byte"] or again["end_byte"] != c["end_byte"]:
            return "span_mismatch"
        if again["span_sha256"] != c["span_sha256"]:
            return "span_digest_mismatch"
        return None if data[c["start_byte"] : c["end_byte"]].decode("utf-8", "replace") == text else "text_differs_from_source"
    except DsiError:
        return "citation_unreadable"


class GitEvidence:
    """See create_git_evidence()."""

    def __init__(
        self, *, clone: str | Path, repo: str, scope: Sequence[str], proposals: Sequence[Mapping[str, str]], now: str, exclusion: Any, limit: int,
        window: int, max_file_bytes: int,
    ) -> None:
        self._clone, self._repo, self._scope, self._proposals, self._now = clone, repo, scope, proposals, now
        self._exclusion, self._limit, self._window, self._max = exclusion, limit, window, max_file_bytes

    def verify(self, citation: Mapping[str, Any], text: str, *, as_of: str | None = None) -> str | None:
        return citation_problem(self._clone, citation, text) if citation["kind"] == "git" else "document_not_verifiable"

    def search(self, *, question: str, revision: str, release: str | None = None, as_of: str | None = None) -> dict[str, Any]:
        terms, gaps, spans = list(dict.fromkeys(_words(question))), set(), []
        for ref, commit in [(None, revision), *((p["ref"], resolve_commit(self._clone, p["commit"])) for p in self._proposals)]:
            for f, data in self._files(commit, gaps):
                spans += self._spans(terms, {"ref": ref, "commit": commit, "f": f, "data": data}, gaps)
        # A word that occurs in few spans says more than a common one.
        seen: dict[str, int] = {}
        for x in spans:
            for t in x["hits"]:
                seen[t] = seen.get(t, 0) + 1
        for x in spans:
            score = 0.0
            for t in x["hits"]:
                score += log(1 + len(spans) / seen[t])
            x["score"] = score
        spans.sort(key=lambda x: (-x["score"], u16(x["f"].path), x["first"], x["commit"]))
        return {"items": [self._item(x) for x in spans[: self._limit]], "gaps": sorted(gaps)}

    def _files(self, commit: str, gaps: set[str]) -> list[tuple[TreeEntry, bytes]]:
        everything = list_tree(self._clone, commit)
        # A copy of evaluation material under another name is found by its blob, also when the original lies outside of the scope.
        held = evaluation_blobs(everything)
        tree = [f for f in everything if f.type == "blob" and f.valid_path and f.mode != "120000" and in_scope(f.path, self._scope)]
        if not tree:
            gaps.add("scope_has_no_files")
        files = [f for f in tree if _TEXT_FILE.search(f.path) and not held_out_path(f.path) and f.oid not in held and 0 < (f.bytes or 0) <= self._max]
        if len(files) < len(tree):
            gaps.add("files_skipped")
        blobs, kept = read_blobs(self._clone, [f.oid for f in files]), []
        for f in files:
            if self._left_out({"digest": sha256(blobs[f.oid]), "citation": {"path": f.path}}):
                gaps.add("evaluation_material_left_out")
            else:
                kept.append((f, blobs[f.oid]))
        return kept

    def _left_out(self, record: dict[str, Any]) -> bool:
        return self._exclusion is not None and excluded(self._exclusion, record)

    def _spans(self, terms: Sequence[str], base: dict[str, Any], gaps: set[str]) -> list[dict[str, Any]]:
        data, out = base["data"], []
        at, in_path = _line_starts(data), set(_words(base["f"].path))
        for first in range(1, len(at) + 1, self._window):
            last = min(len(at), first + self._window - 1)
            text = data[at[first - 1] : at[last] if last < len(at) else len(data)].decode("utf-8", "replace")
            have = set(_words(text)) | in_path
            hits = [t for t in terms if t in have]
            if not hits:
                continue
            if self._left_out({"digest": sha256(text)}):
                gaps.add("evaluation_material_left_out")
            elif trim(text):
                out.append({**base, "first": first, "last": last, "text": text, "hits": hits})
        return out

    def _item(self, x: Mapping[str, Any]) -> dict[str, Any]:
        f = x["f"]
        citation = git_citation(
            repo=self._repo, commit=x["commit"], path=f.path, blob=f.oid, data=x["data"], start_line=x["first"], end_line=x["last"])
        summary = f"Lines {x['first']} to {x['last']} of a file at a pinned commit."
        return {
            "evidence": source_evidence(citation=citation, text=x["text"], summary=summary, tool=_TOOL, now=self._now),
            "text": x["text"], "proposal": {"ref": x["ref"]} if x["ref"] else None, "conflicts_with": [],
        }


def create_git_evidence(
    *, clone: str | Path, repo: str, scope: Sequence[str], proposals: Sequence[Mapping[str, str]] = (), now: str, exclusion: Any = None, limit: int = 6,
    window: int = 24, max_file_bytes: int = 400_000,
) -> GitEvidence:
    """Word search over named paths of one pinned commit.

    exclusion: the list of the evaluation owner, which the command always passes. proposals: [{ref, commit}] are searched too
    and stay labelled.
    """
    if not scope:
        fail("usage", "path_scope_required")
    return GitEvidence(
        clone=clone, repo=repo, scope=scope, proposals=proposals, now=now, exclusion=exclusion, limit=limit, window=window, max_file_bytes=max_file_bytes)
