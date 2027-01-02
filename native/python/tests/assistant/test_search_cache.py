"""The stored word index gives the result of the whole pool, holds no text, and cannot change an answer when it is damaged."""

from __future__ import annotations

from hashlib import sha256 as raw_sha
from pathlib import Path
from typing import Any

import pytest
from assistant.assistant_support import ENGINEERING, NOW, NOW_MS, PRODUCT, Json, code_of, home_of, install_index, many_repo, many_repo_next, run, write_list
from assistant.test_code_index import GO, REPO, built, write
from conftest import Repo

from dsi_intelligence.assistant import search_cache
from dsi_intelligence.assistant.sources import Sources, open_sources
from dsi_intelligence.core import kit
from dsi_intelligence.core.canonical import sha256

QUESTIONS = [
    "How does the cache treat a read error?", "Where is reserveIndex1 used?", "stale oracle price limit", "`cache_id`", '"read error" cache',
    "borrow_LIMIT_2 health factor", "is_a a_x $b", "`the`", "ﬁle ligature", "nothing about bread here", "market", "supplySupply3 window", "𝒜 😀 cache",
]


class Fixture:
    def __init__(self, repo: Repo) -> None:
        self.repo, self.commit = repo, many_repo(repo)
        self.home = home_of(repo, self.commit)
        self.dir = self.home / "code-index" / "example__product.search"

    def open(self, **over: Any) -> Sources:
        given = {
            "clone": self.repo.dir, "repo": PRODUCT, "revision": self.commit, "release": "none", "env": {"DSI_HOME": str(self.home)}, "clock": lambda: NOW_MS,
            "now": NOW, "limit": 8, **over,
        }
        return open_sources(**given)

    def find(self, s: Sources, question: str, revision: str | None = None) -> Json:
        return run(s.source.search(question=question, revision=revision or self.commit, release="none", as_of=None))

    def stored(self) -> list[Path]:
        return sorted(self.dir.iterdir())


@pytest.fixture
def f(repo: Repo) -> Fixture:
    return Fixture(repo)


def test_the_word_index_gives_the_same_passages_scores_and_gaps_as_the_whole_pool(f: Fixture) -> None:
    whole, first, later, found = f.open(use_cache=False), f.open(), f.open(), 0
    for q in QUESTIONS:
        want = f.find(whole, q)
        assert f.find(first, q) == want, q
        assert f.find(later, q) == want, q
        found += len(want["items"])
    assert found > 20
    # The second one read the file and did not split the repository.
    assert first.timing["build_word_index"] > 0
    assert "build_word_index" not in later.timing and "cut_all_passages" not in later.timing


def test_evaluation_material_is_neither_found_nor_stored_and_a_new_exclusion_list_replaces_the_index(f: Fixture) -> None:
    q = QUESTIONS[0]
    before = f.find(f.open(), q)["items"]
    assert before and all("heldout" not in x["evidence"]["citations"][0]["path"] for x in before)
    [old] = f.stored()
    assert b"heldout" not in old.read_bytes()
    top = before[0]["evidence"]["citations"][0]["span_sha256"]
    write_list(f.home, digests=[top])
    s = f.open()
    after = f.find(s, q)
    assert all(x["evidence"]["citations"][0]["span_sha256"] != top for x in after["items"])
    assert s.timing["build_word_index"] > 0
    assert len(f.stored()) == 1 and f.stored() != [old], "words of excluded material do not stay on disk"
    # The counts change too, exactly as if the passage had never been there.
    assert after == f.find(f.open(use_cache=False), q)


def test_a_damaged_shortened_or_foreign_file_is_built_again_and_never_changes_an_answer(f: Fixture) -> None:
    q = QUESTIONS[0]
    want = f.find(f.open(), q)
    [file] = f.stored()
    good = file.read_bytes()
    flipped = bytearray(good)
    flipped[-9] ^= 1
    # The last ones carry a right digest over a body that is no index.
    foreign = [raw_sha(b).digest() + b for b in (b"", b"\xff\xff\xff\xff", b"\2\0\0\0{}", b"\4\0\0\0null", b"\2\0\0\0[]")]
    for data in (bytes(flipped), good[:-4], b"", b"x", *foreign):
        file.write_bytes(data)
        s = f.open()
        assert f.find(s, q) == want
        assert s.timing["build_word_index"] > 0
        assert file.read_bytes() == good, "the new file is the same as the first one"


def test_another_revision_has_its_own_index(f: Fixture) -> None:
    f.find(f.open(), QUESTIONS[0])
    following = many_repo_next(f.repo)
    assert code_of(lambda: f.open(revision=following)) == "index_missing"
    install_index(f.repo, following, f.home / "code-index")
    items = f.find(f.open(revision=following), QUESTIONS[0], following)["items"]
    assert any("like a miss now" in x["text"] for x in items)
    assert all(x["evidence"]["citations"][0]["commit"] == following for x in items)
    assert len(f.stored()) == 2


def test_each_passage_is_read_from_git_again_so_the_stored_index_cannot_supply_text(f: Fixture) -> None:
    s = f.open()
    items = f.find(s, QUESTIONS[0])["items"]
    assert items
    for x in items:
        c = x["evidence"]["citations"][0]
        assert s.source.verify(c, x["text"]) is None
        assert isinstance(s.source.verify(c, f"{x['text']} "), str)
    assert b"holds a read error apart" not in f.stored()[0].read_bytes()


def test_a_store_that_cannot_be_written_costs_time_and_not_the_answer(f: Fixture) -> None:
    want = f.find(f.open(use_cache=False), QUESTIONS[0])
    f.dir.write_text("a file stands where the folder should be")
    s = f.open()
    assert f.find(s, QUESTIONS[0]) == want and s.timing["word_index_not_saved"] == 1


def test_other_rules_for_evaluation_material_make_another_word_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    search_cache._rules_digest.cache_clear()
    before = search_cache._rules_digest()
    changed = tmp_path / "rules.json"
    changed.write_bytes(kit.EVALUATION_RULES.read_bytes() + b"\n")
    monkeypatch.setattr(kit, "EVALUATION_RULES", changed)
    search_cache._rules_digest.cache_clear()
    assert search_cache._rules_digest() != before
    monkeypatch.undo()
    search_cache._rules_digest.cache_clear()
    assert search_cache._rules_digest() == before


def test_markdown_sections_are_exact_git_citations_in_cached_search_and_replay(repo: Repo) -> None:
    note = "docs/reserve.md"
    summary = "# Network\r\nThe Base pool keeps a dated index.\r\n"
    section = "## Borrow limit\r\nMarlow V3 limits borrowing to 75 percent.\r\n```text\r\n# example\r\n```\r\n"
    revision = repo.commit({note: summary + section})
    home = home_of(repo, revision if ENGINEERING else None)
    if not ENGINEERING:
        heading = b"## Borrow limit"
        symbols = [
            {"name": "Network", "kind": "heading", "path": note, "span": {"start": 0, "end": len("# Network")}},
            {"name": "Borrow limit", "kind": "heading", "path": note, "span": {"start": len(summary), "end": len(summary) + len(heading)}},
        ]
        files = {note: {"blob": repo.git("rev-parse", f"{revision}:{note}"), "bytes": len(summary + section)}}
        document = built(GO, commit=revision, schema="dsi.code-index.v1", files=files, symbols=symbols)
        write(home / "code-index", document, commit=revision)
    settings = {
        "clone": repo.dir, "repo": PRODUCT if ENGINEERING else REPO, "revision": revision, "release": "none",
        "env": {"DSI_HOME": str(home)}, "now": NOW, "limit": 4,
        "clock": lambda: NOW_MS,
    }
    query = "What is the Marlow V3 borrow limit?"
    cached = open_sources(**settings)
    result = run(cached.passages(query=query, as_of=NOW, release=None, k=4))
    whole = open_sources(**settings, use_cache=False)
    assert result == run(whole.passages(query=query, as_of=NOW, release=None, k=4))
    passage = result["passages"][0]
    citation = passage["source"]
    assert passage["text"] == section
    assert (citation["start_line"], citation["end_line"]) == (3, 7)
    assert citation["start_byte"] == len(summary.encode())
    assert citation["span_sha256"] == sha256(section)
    assert cached.verify(citation, section, as_of=NOW) is None
    assert cached.current([citation], as_of=NOW)["passages"][0]["text"] == section

    write_list(home, digests=[sha256(section.split("\r\n", 1)[1])])
    blocked = open_sources(**settings)
    assert run(blocked.passages(query=query, as_of=NOW, release=None, k=4))["status"] == "refused"
    assert blocked.current([citation], as_of=NOW)["passages"] == [None]
