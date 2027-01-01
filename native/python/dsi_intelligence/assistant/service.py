"""What `dsi-intelligence serve` answers to the engineering program in Go: passages, the text behind citations, and reviewed experience.

These read only, apart from the stored word index. The fourth command asks a model: see proposals.py. Each answer has
exactly the listed members, and an error says that a store could not be used, so nobody takes a refusal for "nothing found".

An answer has no member for the access class of a passage, and the caller hands the text to a model as public. So only a passage
that a reviewer called public leaves here. The others are counted under `not_public`.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from ..approvals.service import open_host_for_standing
from ..core.canonical import u16len
from ..core.contracts import problems
from ..core.errors import fail
from ..core.git import commit_time
from ..core.jsre import js
from ..core.kit import has_exactly, is_digest, is_int
from ..core.times import iso, utc_ms
from ..knowledge.release.impact import create_impact_map
from ..memory.access import open_access
from ..memory.store import open_memory, revocations_of
from .evidence import held_out_path
from .proposals import propose
from .sources import Sources, exclusion_for, open_knowledge, open_sources, read_json

Json = dict[str, Any]
Clock = Callable[[], float]
_RELEASE = ("dir", "watermark", "keyring", "channel", "purpose", "audience")
_MEMORY = ("attempts", "verified", "watermarks")
_PASSAGE = ("id", "kind", "source", "digest", "text", "state", "trust", "supported")
_NOTHING_FOUND = ("insufficient_evidence", "no_eligible_evidence")
#: Which kind of error a refusal of the retriever is. Every other one means that a release does not hold.
_KINDS = MappingProxyType({"invalid_query": "usage", "as_of_required": "usage", "revision_mismatch": "drift", "knowledge_unavailable": "unavailable"})
_CODE, _COMMIT = js(r"^[a-z][a-z0-9_]{0,79}$"), js(r"^[0-9a-f]{40}$")
_MOST = 50


def _place(p: Any) -> bool:
    return isinstance(p, str) and os.path.isabs(p) and "\0" not in p


def _checked_sources(s: Any) -> Json:
    """The private stores that the operator named. Opening a store creates its folder, so one that is missing is found first."""
    ok = (
        isinstance(s, dict) and has_exactly({k: v for k, v in s.items() if k != "pin"}, ["schema", "release", "exclusions", "memory"])
        and s["schema"] == "dsi.engineering-sources.v1" and has_exactly(s["release"], _RELEASE) and all(isinstance(x, str) and x for x in s["release"].values())
        and all(_place(s["release"][k]) for k in ("dir", "watermark", "keyring")) and _place(s["exclusions"])
        and (s["memory"] is None or (has_exactly(s["memory"], _MEMORY) and all(map(_place, s["memory"].values()))))
    )
    pin = s.get("pin") if isinstance(s, dict) else None
    pin_ok = pin is None or (has_exactly(pin, ["generation", "manifest_sha256"]) and is_int(pin["generation"], 1) and is_digest(pin["manifest_sha256"]))
    if not ok or not pin_ok:
        fail("usage", "sources_not_valid")
    for folder in (s["release"]["dir"], *(s["memory"] or {}).values()):
        if not os.path.isdir(folder):
            fail("unavailable", "source_not_found")
    return s


def _question(value: Any, *fields: str) -> Json:
    if not has_exactly(value, ["repo", "as_of", "sources", *fields]) or not isinstance(value["repo"], str) or not value["repo"]:
        fail("usage", "invalid_question")
    if utc_ms(value["as_of"]) is None:
        fail("usage", "as_of_required")
    return value


class _Stores:
    """The stores of one question."""

    def __init__(self, given: Any, env: Mapping[str, str], clock: Clock) -> None:
        s = None if given is None else _checked_sources(given)
        self.exclusion_file = None if s is None else s["exclusions"]
        self.exclusion = exclusion_for(self.exclusion_file, env)
        self.pin, self.memory = (None, None) if s is None else (s.get("pin"), s["memory"])
        self.documents: Json | None = None
        #: Read before anything else, so the answer was checked against this notice or a newer one.
        self.notice: Json | None = None
        if s is not None:
            keyring = read_json(s["release"]["keyring"], "bad_keyring_file")
            if not isinstance(keyring, dict):
                fail("usage", "bad_keyring_file")
            self.documents = open_knowledge({**s["release"], "keyring": keyring}, self.exclusion, clock)
            self.notice = self.documents["store"].notice_state()


def _opened(q: Json, env: Mapping[str, str], clock: Clock) -> tuple[_Stores, Sources]:
    if not _place(q["clone"]) or not isinstance(q["revision"], str) or not _COMMIT.search(q["revision"]):
        fail("usage", "invalid_question")
    # Whoever asks as of the past must not see code from later. It also shows that the commit is there.
    if commit_time(q["clone"], q["revision"]) > (utc_ms(q["as_of"]) or 0):
        fail("refused", "revision_after_as_of")
    stores = _Stores(q["sources"], env, clock)
    return stores, open_sources(
        clone=q["clone"], repo=q["repo"], revision=q["revision"], release="none", exclusion_file=stores.exclusion_file, documents=stores.documents, env=env,
        clock=clock, now=iso(clock()))


def _withheld(p: Mapping[str, Any], citation: Mapping[str, Any]) -> str | None:
    """Why the text of a passage stays here, or None."""
    if citation["kind"] == "git":
        return "evaluation_material" if held_out_path(citation["path"]) else None
    return None if p.get("access_class") == "public" else "not_public"


def search(value: Any, *, env: Mapping[str, str], clock: Clock) -> Json:
    q = _question(value, "clone", "revision", "query", "k")
    if not isinstance(q["query"], str) or not q["query"].strip() or u16len(q["query"]) > 4000 or not is_int(q["k"], 1) or q["k"] > _MOST:
        fail("usage", "invalid_query")
    stores, sources = _opened(q, env, clock)
    r = asyncio.run(sources.passages(query=q["query"], as_of=q["as_of"], release=stores.pin, k=q["k"]))
    code = r.get("code")
    if r["status"] != "ok" and code not in _NOTHING_FOUND:
        code = code if isinstance(code, str) and _CODE.search(code) else "knowledge_unavailable"
        fail(_KINDS.get(code, "refused"), code)
    kept, out = [], [{"id": x["id"], "reason": x["reason"]} for x in r["excluded"]]
    for p in r["passages"]:
        why = _withheld(p, p["source"])
        if why:
            out.append({"id": p["id"], "reason": why})
        else:
            kept.append(p)
    ids, shown = {p["id"] for p in kept}, []
    for p in kept:
        # Some passages support an answer only together with another one, which may be gone. One side of a dispute stays marked.
        supported = p["supported"] and (p.get("support_needs") is None or bool(ids & set(p["support_needs"])))
        shown.append({
            **{k: p[k] for k in _PASSAGE}, "supported": supported, "disputed": p.get("disputed") is True, "injection_suspect": p["injection_suspect"]})
    if not any(p["supported"] and p["state"] not in ("rejected", "superseded") for p in shown):
        shown, code = [], code or "insufficient_evidence"
    return {
        "status": "ok" if shown else "refused", "code": None if shown else code, "revision": q["revision"], "release": r["release"], "notice": stores.notice,
        "passages": shown, "excluded": out,
    }


def resolve(value: Any, *, env: Mapping[str, str], clock: Clock) -> Json:
    q = _question(value, "clone", "revision", "citations")
    cited = q["citations"]
    if not isinstance(cited, list) or not 1 <= len(cited) <= _MOST or any(problems("citation", c) for c in cited):
        fail("usage", "invalid_citations")
    stores, sources = _opened(q, env, clock)
    now = sources.current(cited, as_of=q["as_of"])
    if stores.pin is not None and now["release"] != stores.pin:
        fail("refused", "release_mismatch")
    items = []
    for c, p in zip(cited, now["passages"], strict=True):
        if p is None or _withheld(p, c):
            items.append({"ok": False, "code": "citation_not_available", "id": None, "digest": None, "text": None, "state": None})
        else:
            items.append({"ok": True, "code": None, **{k: p[k] for k in ("id", "digest", "text", "state")}})
    return {"release": now["release"], "notice": stores.notice, "items": items}


def lookup(value: Any, *, env: Mapping[str, str], clock: Clock) -> Json:
    q = _question(value)
    stores = _Stores(q["sources"], env, clock)
    if stores.documents is None or stores.memory is None:
        fail("usage", "memory_not_named")
    profile = env.get("DSI_AUTHORITY_HOST")
    if profile and not _place(profile):
        fail("usage", "bad_authority_file")
    standing = open_host_for_standing(profile).reference_standing if profile else None
    memory = open_memory(
        **stores.memory, impact=create_impact_map(), revocations=revocations_of(stores.documents["store"]), exclusion=stores.exclusion, now=clock,
        standing=standing,
    )
    found = open_access(memory).lookup(repo=q["repo"], as_of=q["as_of"])
    hits = [{
        **{k: h[k] for k in (
            "id", "kind", "scope", "counterevidence", "environment_matches", "receipt_digests", "decision_digest", "authenticated", "trust", "status")},
        "cause": h["body"]["cause"]["id"] if h["kind"] == "repair" else None,
    } for h in found["hits"]]
    return {"repo": q["repo"], "as_of": q["as_of"], "notice": stores.notice, "hits": hits, "history": len(found["history"]), "withheld": found["withheld"]}


METHODS: Mapping[str, Callable[..., Json]] = MappingProxyType({
    "retrieval.search": search, "retrieval.resolve": resolve, "memory.lookup": lookup, "inference.propose_patch": lambda v, *, env, clock: propose(v, env=env),
})


def answer(command: str, value: Any, *, env: Mapping[str, str], clock: Clock = lambda: time.time() * 1000) -> Json:
    try:
        return METHODS[command](value, env=env, clock=clock)
    except OSError:
        # The message of the system names a private path.
        fail("unavailable", "store_unreadable")
