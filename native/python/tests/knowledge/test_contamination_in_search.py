"""A leaked evaluation answer must not be found by a search either."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from knowledge.knowledge_support import NONE, USE, iso
from knowledge.test_corpus import CODE, report_of, scan, view_of

from dsi_intelligence.knowledge.release.corpus import corpus_manifest, exclusion_from, scan_input
from dsi_intelligence.retrieval.retriever import create_retriever


def test_a_search_refuses_when_only_a_leaked_answer_would_match(tmp_path: Path) -> None:
    ch, store, view = view_of(tmp_path)
    m = corpus_manifest(view=view, chunks=CODE)
    report = report_of(scan(scan_input(view=view, chunks=CODE)), m)
    out = exclusion_from(report, m, version="after-scan", previous={"version": "before", "ids": ["old"], "digests": [], "families": []})

    def ask(exclusion: Any) -> dict[str, Any]:
        r = create_retriever(documents={"store": store, **USE}, exclusion=exclusion)
        return asyncio.run(r.search(query="leaked task family passage", as_of=iso(ch.time)))

    assert ask(NONE)["status"] == "ok"
    r = ask(out["port"])
    assert r["status"] == "refused" and "CANARY-1234" not in json.dumps(r)
