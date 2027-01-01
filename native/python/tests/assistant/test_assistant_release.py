"""`dsi-intelligence ask` over the real parts: a stored index, a signed synthetic release, its revocations and the evaluation exclusions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from assistant.assistant_support import PRODUCT, Json, ctx, heron_repo, home_of, replies, run, write_list
from conftest import Repo
from knowledge.knowledge_support import HOUR, T0, USE, Channel, iso

from dsi_intelligence.assistant.ask import ask
from dsi_intelligence.assistant.retrieval import release_id
from dsi_intelligence.assistant.sources import Sources, open_sources
from dsi_intelligence.core.canonical import digest, sha256
from dsi_intelligence.core.contracts import problems

NOTE, OTHER = "Reserve factors of the Heron market are reviewed every quarter.", "Heron liquidations are capped at one half of the debt."
QUESTION = "How often are the reserve factors of the Heron market reviewed?"


def knowledge_file(ch: Channel, home: Path) -> Path:
    file = home / "knowledge.json"
    file.write_text(json.dumps({
        "dir": str(ch.base / "release"), "watermark": str(ch.base / "mark" / "release.json"), "keyring": ch.keyring, "channel": "synthetic", **USE}))
    return file


class Released:
    def __init__(self, repo: Repo, base: Path, *, access_class: str = "programme-internal") -> None:
        self.ch, self.repo = Channel(base / "channel"), repo
        self.store, self.records = self.ch.ready([
            {"path": "a.md", "data": NOTE, "access_class": access_class}, {"path": "b.md", "data": OTHER, "access_class": access_class},
        ])
        self.revision = heron_repo(repo)
        self.home = home_of(repo, self.revision)
        self.file = knowledge_file(self.ch, self.home)
        self.id = release_id(self.store.view(**USE)["release"])

    def open(self, release: str | None = None) -> Sources:
        return open_sources(
            clone=self.repo.dir, repo=PRODUCT, revision=self.revision, release=release or self.id, knowledge_file=self.file, env={"DSI_HOME": str(self.home)},
            clock=lambda: self.ch.time, now=iso(self.ch.time))

    def go(self, s: Sources, claims: Any = (), release: str | None = None) -> Json:
        q = {"question": QUESTION, "repo": PRODUCT, "revision": self.revision, "release": release or self.id, "as_of": None}
        return run(ask(q, source=s.source, facts=s.facts, infer=replies(claims), ctx=ctx(iso(self.ch.time))))


@pytest.fixture
def f(repo: Repo, tmp_path: Path) -> Released:
    return Released(repo, tmp_path)


def research(a: Json) -> list[Json]:
    return [e for e in a["evidence"] if e["citations"][0]["kind"] == "document"]


def test_an_answer_cites_code_and_signed_research_together_and_its_receipt_is_a_valid_contract(f: Released) -> None:
    s = f.open()
    first = f.go(s)
    assert research(first), first["gaps"]
    claim = {
        "text": "The reserve factors of the Heron market are reviewed each quarter.", "quote": "are reviewed every quarter",
        "evidence": [research(first)[0]["label"]],
    }
    a = f.go(s, [claim])
    assert (a["schema"], a["status"], a["release"], a["claims"][0]["support"]) == ("dsi.answer.v2", "answered", f.id, "needs_review")
    assert problems("receipt", a["receipt"]) == []
    assert any(e["citations"][0]["kind"] == "git" for e in a["evidence"])
    # Research never enters the stored word index.
    stored = list((f.home / "code-index" / "example__product.search").iterdir())
    assert stored and all(b"quarter" not in x.read_bytes() for x in stored)


def test_a_revocation_takes_effect_on_the_next_question_of_an_open_session(f: Released) -> None:
    s = f.open()
    before = f.go(s)
    assert research(before)
    f.ch.time += 60_000
    f.store.apply_notice(f.ch.notice({"records": [{"record_id": r["record_id"], "reason_code": "incorrect"} for r in f.records]}))
    assert research(f.go(s)) == []
    # The citation that an earlier answer holds is refused as well.
    assert isinstance(s.source.verify(research(before)[0]["citations"][0], NOTE), str)


def test_an_in_flight_answer_cannot_reuse_a_passage_under_a_new_release(f: Released) -> None:
    assert research(f.go(f.open())), "the first release made the passage available"
    s = f.open()
    q = {"question": QUESTION, "repo": PRODUCT, "revision": f.revision, "release": f.id, "as_of": None}
    scripted = replies([])

    async def infer(**request):
        f.ch.time += 60_000
        f.store.activate(**f.ch.release(f.records))
        return await scripted(**request)

    a = run(ask(q, source=s.source, infer=infer, ctx=ctx(iso(f.ch.time)), claim_verification=True))
    assert not research(a)
    assert "release_not_pinned" in {e["reason"] for e in a["rejected_evidence"]}


def test_a_release_that_expired_another_release_and_excluded_research_give_no_research(f: Released) -> None:
    assert research(f.go(f.open(), release=release_id({"generation": 9, "manifest_sha256": digest("other")}))) == []
    write_list(f.home, digests=[sha256(NOTE)])
    assert all(e["citations"][0]["text_digest"] != sha256(NOTE) for e in research(f.go(f.open())))
    write_list(f.home)
    assert research(f.go(f.open())), "the list alone made the difference"
    f.ch.time = T0 + 400 * HOUR
    assert research(f.go(f.open())) == []
