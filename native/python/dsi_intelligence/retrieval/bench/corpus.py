"""Builds both pools from the synthetic development set, without a release or a signature."""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from ...core.canonical import digest, loads, sha256, u16len, utf8
from ...core.errors import fail
from ...knowledge.release.exclusion import exclusion_list

#: Test data is no part of an installed package. The cases are only in a checkout, next to the tests that use them.
_FIXTURES = Path("tests", "retrieval", "fixtures")
CASES = Path(__file__).resolve().parents[3] / _FIXTURES
REVISION = "a" * 40


def _case_dir() -> Path:
    """The cases beside this code, else those of the checkout around the working directory. `dsi` finds its checkout in the same way."""
    if CASES.is_dir():
        return CASES
    here = Path.cwd()
    root = next((p for p in (here, *here.parents) if (p / "contracts" / "ownership.v1.json").is_file()), None)
    return CASES if root is None else root / "native" / "python" / _FIXTURES


def load_cases(name: str) -> Any:
    try:
        return loads((_case_dir() / name).read_bytes())
    except (OSError, json.JSONDecodeError):
        return fail("unavailable", "bench_cases_missing", "the synthetic cases are only in a checkout")


DEV = load_cases("dev.v1.json")


def document_of(d: Mapping[str, Any]) -> dict[str, Any]:
    """A released passage as the release store returns it."""

    def given(name: str, default: Any) -> Any:
        return default if d.get(name) is None else d[name]

    text = d["text"]
    h = sha256(text)
    out = {
        "id": d["id"], "kind": "doc", "topic": d.get("topic"), "title": d.get("title"), "text": text, "digest": h, "source_state": given("state", "verified"),
        "confidence": given("confidence", "medium"), "original_ids": given("original_ids", []), "supersedes": given("supersedes", []),
        "citation": {
            "schema": "dsi.citation.v1", "kind": "document", "source_id": given("source_id", f"src_{sha256(d['id'])[:32]}"), "revision": "rev_1",
            "object_digest": h, "text_digest": h, "locator": {"start_char": 0, "end_char": u16len(text)},
        },
        "valid_from": given("valid_from", "2026-01-01T00:00:00Z"), "review_expires_at": given("review_expires_at", "2027-01-01T00:00:00Z"),
        "injection_suspect": d.get("injection_suspect") is True, "depends_on": [],
    }
    return {**out, "claim": d["claim"], "stance": d.get("stance")} if d.get("claim") else out


def chunk_of(c: Mapping[str, Any], revision: str = REVISION) -> dict[str, Any]:
    text, h = c["text"], sha256(c["text"])
    return {
        "id": c["id"], "title": c.get("title"), "text": text, "digest": h,
        "citation": {
            "schema": "dsi.citation.v1", "kind": "git", "repo": "example/synthetic", "commit": revision, "path": c["path"], "blob": h[:40],
            "start_line": c["start_line"], "end_line": c["start_line"] + text.count("\n"), "start_byte": 0, "end_byte": len(utf8(text)), "span_sha256": h,
        },
    }


class MemoryStore:
    """Stand-in for a release store. withdraw() acts like a revocation notice."""

    def __init__(self, passages: Sequence[Mapping[str, Any]], no_embedding: Collection[str], other_audience: Collection[str]) -> None:
        self._passages, self._no_embedding, self._other_audience = passages, no_embedding, other_audience
        self._gone: set[str] = set()
        self._release = {"generation": 1, "manifest_sha256": digest([p["digest"] for p in passages])}

    def withdraw(self, *ids: str) -> None:
        self._gone.update(ids)

    def _reason(self, p: Mapping[str, Any], use: str) -> str | None:
        if p["id"] in self._gone:
            return "revoked"
        if use == "embedding" and p["id"] in self._no_embedding:
            return "right_not_granted"
        return "audience_not_granted" if p["id"] in self._other_audience else None

    def view(self, *, use: str = "rag", purpose: str | None = None, audience: str | None = None) -> dict[str, Any]:
        left_out = [(p, reason) for p in self._passages if (reason := self._reason(p, use))]
        shown = ("valid_from", "supersedes", "claim", "stance")
        return {
            "use": use, "release": self._release, "notice": {"sequence": len(self._gone) + 1, "sha256": digest(sorted(self._gone))},
            "passages": [p for p in self._passages if not self._reason(p, use)],
            "excluded": [{"id": p["id"], "reason": reason} for p, reason in left_out],
            "hidden": [{"id": p["id"], "reason": reason, **{k: p[k] for k in shown if k in p}} for p, reason in left_out],
        }

    def recheck(self, _view: Any, ids: Iterable[str]) -> dict[str, Any]:
        return {"live": [i for i in ids if i not in self._gone]}


def memory_store(passages: Sequence[Mapping[str, Any]], *, no_embedding: Collection[str] = (), other_audience: Collection[str] = ()) -> MemoryStore:
    return MemoryStore(passages, no_embedding, other_audience)


def pools_of(cases: Mapping[str, Any], exclusion: Any) -> dict[str, Any]:
    """The arguments of create_retriever() for one set of cases."""
    documents = [{**document_of(d), "family": d.get("family")} if "family" in d else document_of(d) for d in cases["documents"]]
    code = [{**chunk_of(c), **({"symbols": c["symbols"]} if "symbols" in c else {})} for c in cases["code"]]
    return {
        "documents": {"store": memory_store(documents), "purpose": "engineering", "audience": "programme"},
        "code": SimpleNamespace(revision=REVISION, chunks=lambda: code), "exclusion": exclusion,
    }


def dev_pools() -> dict[str, Any]:
    return pools_of(DEV, exclusion_list(version="dev"))
