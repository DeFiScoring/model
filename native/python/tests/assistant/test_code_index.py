"""Which index files the assistant reads. The bodies are small on purpose: only the frame is checked here."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from conftest import Repo

from dsi_intelligence.assistant.code_index import EXTRACTOR, load_index
from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.git import list_tree
from dsi_intelligence.core.kit import EVALUATION_DIGEST

REPO, COMMIT = "synthetic-owner/synthetic-repo", "a" * 40
GO = {"name": "dsi-index", "version": "5", "evaluation": EVALUATION_DIGEST, "js": {"name": "dsi-tree-sitter", "version": "2+x"}, "digest": "b" * 64}


def write(dir: Path, body: Any, *, commit: str = COMMIT) -> None:
    text = json.dumps(body).encode()
    file = dir / REPO.replace("/", "__") / f"{commit}.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(sha256(text).encode() + b"\n" + text)


def built(extractor: Any, **o: Any) -> dict[str, Any]:
    return {"index": {"repo": REPO, "commit": COMMIT, "extractor": extractor, **o}, "digest": "", "facts": {}, "facts_digest": ""}


def refused(dir: Path, code: str, *, commit: str = COMMIT) -> None:
    with pytest.raises(DsiError) as e:
        load_index(dir, REPO, commit)
    assert e.value.code == code


def test_the_index_of_the_go_program_is_read_whatever_its_digest_is(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "repo")
    rev = repo.commit({"notes/method.md": "public method"})
    for extractor in (GO, {**GO, "digest": "c" * 64}):
        write(tmp_path, built(extractor, commit=rev, files={}), commit=rev)
        assert load_index(tmp_path, REPO, rev, clone=repo.dir)["index"]["extractor"] == extractor
        refused(tmp_path, "index_not_reusable", commit=rev)


def test_an_index_of_other_rules_is_refused(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "repo")
    rev = repo.commit({"notes/method.md": "public method"})
    old = {k: v for k, v in GO.items() if k != "evaluation"}
    others = [{**GO, "version": v} for v in ("6", 5, "4", "3", "2", "1")] + [{**GO, "evaluation": v} for v in ("0" * 64, None)]
    for extractor in (*others, old, {**GO, "name": "other"}, {}, None, "dsi-index"):
        write(tmp_path, built(extractor, commit=rev, files={}), commit=rev)
        with pytest.raises(DsiError, match="index_not_reusable"):
            load_index(tmp_path, REPO, rev, clone=repo.dir)


def test_an_index_of_another_commit_or_repository_and_a_changed_byte_are_refused(tmp_path: Path) -> None:
    refused(tmp_path, "index_missing")
    write(tmp_path, built(GO), commit="d" * 40)
    refused(tmp_path, "index_corrupt", commit="d" * 40)
    write(tmp_path, built(GO, repo="synthetic-owner/other"))
    refused(tmp_path, "index_corrupt")
    for body in ([], {}, {"index": None}):
        write(tmp_path, body)
        refused(tmp_path, "index_corrupt")
    write(tmp_path, built(GO))
    [file] = tmp_path.rglob(f"{COMMIT}.json")
    file.write_bytes(file.read_bytes().replace(b"synthetic-repo", b"synthetic-rep0"))
    refused(tmp_path, "index_corrupt")


@pytest.mark.parametrize("legacy_format", [True, False])
def test_an_index_is_revalidated_by_blob_against_the_current_policy(tmp_path: Path, legacy_format: bool) -> None:
    repo = Repo(tmp_path / "repo")
    copy, safe = "notes/copy.md", "notes/method.md"
    tree = {"Test/Evaluation/Tasks.json": "invented fixture", copy: "invented fixture", safe: "public method"}
    rev = repo.commit(tree)
    blobs = {e.path: {"blob": e.oid} for e in list_tree(repo.dir, rev)}
    extractor = {**EXTRACTOR, "js": dict(EXTRACTOR["js"])} if legacy_format else GO
    cached = tmp_path / "indices"
    document = built(extractor, commit=rev, files={safe: blobs[safe]})
    write(cached, document, commit=rev)
    assert load_index(cached, REPO, rev, clone=repo.dir) == document
    document["index"]["files"][copy] = blobs[copy]
    write(cached, document, commit=rev)
    with pytest.raises(DsiError, match="index_not_reusable"):
        load_index(cached, REPO, rev, clone=repo.dir)
