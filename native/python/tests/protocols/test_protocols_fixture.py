"""Known answers of the legacy reference, committed so that every run checks them, also without the reference."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from knowledge.knowledge_support import node
from legacy import needs_legacy
from protocols.protocols_support import KEY, day
from protocols.test_protocols_parity import (
    _BUILD_JS,
    _DOSSIER_JS,
    _GRAPH_JS,
    QUERIES,
    _build_input,
    _dossier_answers,
    _graph_answers,
)

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.protocols.graph_build import build_graph
from dsi_intelligence.protocols.graph_synthetic import scaled_graph, synthetic_graph
from dsi_intelligence.protocols.synthetic import synthetic_aave_v3_core

FILE = Path(__file__).parent / "fixtures" / "answers.v1.json"
CLAIM = {"subject": "pool-one", "predicate": "implemented_by", "object": "impl-one-2"}
GRAPH_QUESTIONS: list[dict[str, Any]] = [
    {"at": day(n), "known": day(n), "withdrawn": w, "hidden": h, "available": a, "claims": [CLAIM], "wanted": [["market-one", "market-l2"]]}
    for n in (4, 11, 13, 15, 17, 25) for w, h, a in (([], [], None), (["doc.s-docs"], [], None), (["s-swap"], ["doc.s-chain"], ["doc.s-docs", "doc.s-gov"]))
]
DOSSIER_QUESTIONS: list[dict[str, Any]] = [
    {"block": b, "known": day(n), "withdrawn": w, "claims": ["claim.impl-2"]}
    for b, n in ((50, 20), (150, 8), (150, 13), (199, 20), (200, 20), (300, 28)) for w in ([], ["doc.src-feed"], ["src-chain-b", "src-docs"])
]


def _inputs() -> list[dict[str, Any]]:
    r = random.Random(21)
    return [_build_input(r) for _ in range(20)]


def made_by_legacy() -> dict[str, Any]:
    graph, dossier = synthetic_graph(), synthetic_aave_v3_core()
    graphs = node(_GRAPH_JS, {"jobs": [[graph, q] for q in GRAPH_QUESTIONS], "queries": QUERIES})
    dossiers = node(_DOSSIER_JS, {"jobs": [[dossier, q] for q in DOSSIER_QUESTIONS], "key": KEY})
    script = """
        const g = await load("src/domain/protocols/graph-synthetic"), d = await load("src/domain/protocols/synthetic");
        const { graphDigest } = await load("src/domain/protocols/graph"), { dossierDigest } = await load("src/domain/protocols/dossier");
        out({ graph: graphDigest(g.syntheticGraph()), copy: graphDigest(g.syntheticGraph("-x")), scaled: graphDigest(g.scaledGraph(4)), dossier: dossierDigest(d.syntheticAaveV3Core()) });
    """
    return {
        "note": "Digests of the answers of the JavaScript reference to the questions in test_protocols_fixture.py. Synthetic data.", "data": node(script, None),
        "graph": [[digest(part) for part in x] for x in graphs], "dossier": [[digest(part) for part in x] for x in dossiers],
        "built": [digest(x) for x in node(_BUILD_JS, _inputs())],
    }


def test_the_answers_are_the_committed_ones() -> None:
    want = json.loads(FILE.read_text("utf-8"))
    graph, dossier = synthetic_graph(), synthetic_aave_v3_core()
    assert want["data"] == {
        "graph": digest(graph), "copy": digest(synthetic_graph("-x")), "scaled": digest(scaled_graph(4)), "dossier": digest(dossier),
    }
    assert [[digest(part) for part in _graph_answers(graph, q)] for q in GRAPH_QUESTIONS] == want["graph"]
    assert [[digest(part) for part in _dossier_answers(dossier, q)] for q in DOSSIER_QUESTIONS] == want["dossier"]
    assert [digest(build_graph(**x)) for x in _inputs()] == want["built"]


@needs_legacy
def test_the_committed_answers_are_those_of_the_legacy() -> None:
    assert made_by_legacy() == json.loads(FILE.read_text("utf-8"))
