"""Values that the legacy implementation wrote. They stay after it is gone."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

from intake.intake_support import parse

from dsi_intelligence.intake.importer import import_export, list_candidates, resolve_citation
from dsi_intelligence.intake.store import open_store

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "import.v1.json").read_text("utf-8"))


def test_an_import_writes_the_files_and_citations_that_the_legacy_intake_wrote(tmp_path: Path) -> None:
    store = open_store(tmp_path / "store")
    un = base64.b64decode
    for x, report in zip(FIXTURE["exports"], FIXTURE["reports"], strict=True):
        assert import_export(store=store, parse=parse, manifest_bytes=un(x["manifest"]), files={p: un(b) for p, b in x["files"]}, imported_at=x["imported_at"]) == report
    assert [[c["citation"], c["text"]] for c in list_candidates(store)] == FIXTURE["citations"]
    assert all(resolve_citation(store, c) == text for c, text in FIXTURE["citations"])
    files = {f.relative_to(store.root).as_posix(): f for f in store.root.rglob("*") if f.is_file() and f.name != "writer.lockdb"}
    assert {p: hashlib.sha256(f.read_bytes()).hexdigest() for p, f in files.items()} == FIXTURE["files"]
