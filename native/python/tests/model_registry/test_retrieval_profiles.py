"""Profiles of models for retrieval. Every file and figure is made up. No such model has run."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from model_registry.registry_support import AT, Shelf, model_authority
from retrieval.retrieval_support import ConceptEmbedder

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.inference.trials.trial import Settings, refusals
from dsi_intelligence.model_registry.documents import Catalogue, check
from dsi_intelligence.model_registry.retrieval import index_digest, pin, settings
from dsi_intelligence.model_registry.view import routing_entries
from dsi_intelligence.retrieval.vectors import VECTOR_TEXT, pin_of

Q = "9" * 64
KINDS: dict[str, dict[str, Any]] = {
    "embed": {
        "kind": "embed", "dimension": 5, "text_form": "dsi-vector-text/1", "query_prefix": "query: ", "pooling": "mean",
        "threshold": {"min_similarity": 0.42, "questions": Q},
    },
    "rerank": {"kind": "rerank", "threshold": {"min_rerank": -1.5, "questions": Q}},
    "entail": {
        "kind": "entail", "labels": ["contradicted", "neutral", "entailed"], "input_order": "passage_first",
        "threshold": {"min_support": 0.8, "max_contradiction": 0.1, "questions": Q},
    },
}


def shelf(base: Path, kind: str, **o: Any) -> Shelf:
    s = Shelf(base, **o)
    serving = {k: s.profile["serving"][k] for k in ("context_tokens", "parallel", "batch_tokens", "memory_bytes", "memory_basis")}
    s.profile |= {
        "schema": "dsi.retrieval-model-profile.v1", "prompt": None, "specialist": None, "tasks": [f"retrieval_{kind}"], "serving": {**serving, "over_limit": "refuse"}, "retrieval": copy.deepcopy(KINDS[kind]),
    }
    return s


@pytest.mark.parametrize("kind", KINDS)
def test_a_retrieval_model_has_an_identity_and_waits_for_a_person_like_every_model(tmp_path: Path, kind: str) -> None:
    world, s = model_authority(tmp_path / "people"), shelf(tmp_path / "shelf", kind)
    s.weights["template_sha256"] = None  # it has no chat, so nothing is missing
    s.profile["weights"] = digest(s.weights)
    r = s.open(world)
    m = r.find("triage-tiny")
    assert (m.kind, m.digest, r.run_refusals(m, AT)) == (kind, s.id, ["not_admitted"])
    s.sign(world, "admission", s.admission())
    r = s.open(world)
    m = r.find("triage-tiny")
    assert r.run_refusals(m, AT) == [] and r.qualification(m, "triage", AT) == (None, ["not_qualified_for_task"])
    assert r.status(AT)["models"][0]["kind"] == kind


def test_the_pin_has_the_form_that_an_index_compares(tmp_path: Path) -> None:
    m = shelf(tmp_path / "a", "embed").open().find("triage-tiny")
    assert pin(m) == {"name": "triage-tiny", "version": "1", "model_digest": m.digest, "dim": 5}
    assert {k: type(v) for k, v in pin(m).items()} == {k: type(v) for k, v in pin_of(ConceptEmbedder()).items()}
    assert settings(m) == {**KINDS["embed"], "max_input_tokens": 2048, "over_limit": "refuse"} and settings(m)["text_form"] == VECTOR_TEXT
    assert set(pin(shelf(tmp_path / "b", "rerank").open().find("triage-tiny"))) == {"name", "version", "model_digest"}
    chat = Shelf(tmp_path / "c").open().find("triage-tiny")
    for f in (pin, settings):
        with pytest.raises(DsiError) as e:
            f(chat)
        assert (chat.kind, e.value.code) == ("chat", "not_a_retrieval_model")


@pytest.mark.parametrize("change", [
    {"query_prefix": ""}, {"pooling": "cls"}, {"dimension": 6}, {"threshold": None}, {"threshold": {"min_similarity": 0.43, "questions": Q}},
    {"threshold": {"min_similarity": 0.42, "questions": "8" * 64}},
])
def test_every_setting_is_part_of_the_identity(tmp_path: Path, change: dict[str, Any]) -> None:
    s = shelf(tmp_path, "embed")
    old = s.id
    s.profile["retrieval"] |= change
    check("profile", s.profile)
    assert s.id != old


def test_an_index_outlives_only_changes_that_cannot_touch_a_vector(tmp_path: Path) -> None:
    def digest_after(where: str = "", weights: bool = False, runtime: bool = False, **change: Any) -> tuple[str, str]:
        s = shelf(tmp_path / f"s{len(list(tmp_path.iterdir()))}", "embed")
        (s.profile[where] if where else s.profile).update(change)
        s.weights["family"] = "other" if weights else s.weights["family"]
        s.runtime["version"] = "b2" if runtime else s.runtime["version"]
        s.profile |= {"weights": digest(s.weights), "runtime": digest(s.runtime)}
        m = s.open().find("triage-tiny")
        return index_digest(m), pin(m)["model_digest"]

    index, model = digest_after()
    for same in (digest_after("retrieval", threshold=None), digest_after("retrieval", query_prefix="q: "), digest_after("serving", memory_bytes=5)):
        assert same[0] == index and same[1] != model
    others = [
        digest_after("retrieval", dimension=6), digest_after("retrieval", pooling="cls"), digest_after("serving", context_tokens=1024), digest_after(weights=True),
        digest_after(runtime=True),
    ]
    assert len({index, *(o[0] for o in others)}) == 6
    with pytest.raises(DsiError) as e:
        index_digest(shelf(tmp_path / "rerank", "rerank").open().find("triage-tiny"))
    assert e.value.code == "not_an_embedder"


def test_what_nobody_knows_stops_the_model(tmp_path: Path) -> None:
    s = shelf(tmp_path, "embed")
    s.profile["retrieval"] |= {"pooling": None, "threshold": None}
    r = s.open()
    m = r.find("triage-tiny")
    assert r.run_refusals(m, AT) == ["pooling_unknown", "not_admitted"]
    assert r.qualification(m, "triage", AT) == (None, ["pooling_unknown", "threshold_unknown", "not_qualified_for_task"])


@pytest.mark.parametrize(("kind", "path", "value"), [
    ("embed", ("retrieval", "dimension"), 0), ("embed", ("retrieval", "dimension"), 1.5), ("embed", ("retrieval", "text_form"), "other/1"),
    ("embed", ("retrieval", "pooling"), "max"), ("embed", ("retrieval", "threshold"), {"min_similarity": 0.4}),
    ("embed", ("retrieval", "threshold"), {"min_similarity": 1.01, "questions": Q}), ("embed", ("retrieval", "threshold"), {"min_similarity": True, "questions": Q}),
    ("embed", ("retrieval", "labels"), ["entailed"]), ("rerank", ("retrieval", "dimension"), 5), ("rerank", ("retrieval", "kind"), "chat"),
    ("entail", ("retrieval", "labels"), ["entailed", "neutral"]), ("entail", ("retrieval", "labels"), ["entailed", "neutral", "neutral"]),
    ("entail", ("retrieval", "labels"), ["entailed", "neutral", "yes"]), ("entail", ("retrieval", "input_order"), "any"),
    ("entail", ("retrieval", "threshold"), {"min_support": 1.2, "max_contradiction": 0, "questions": Q}),
    ("embed", ("serving", "over_limit"), "cut"), ("embed", ("serving", "max_output_tokens"), 5), ("embed", ("prompt",), "0" * 64),
    ("embed", ("schema",), "dsi.model-profile.v1"), ("embed", ("schema",), "dsi.retrieval-model-profile.v2"), ("embed", ("schema",), None),
])
def test_another_form_is_refused(tmp_path: Path, kind: str, path: tuple[str, ...], value: Any) -> None:
    p = shelf(tmp_path, kind).profile
    check("profile", p)
    for last in path[:-1]:
        p = p[last]
    p[path[-1]] = value
    s = shelf(tmp_path / "again", kind)
    if len(path) == 1:
        s.profile = p
    else:
        s.profile[path[0]] = p
    with pytest.raises(DsiError) as e:
        check("profile", s.profile)
    assert e.value.code == "invalid_model_profile"
    with pytest.raises(DsiError):
        Catalogue(s.catalogue())
    chat = Shelf(tmp_path / "chat").profile
    with pytest.raises(DsiError):
        check("profile", {**chat, "retrieval": KINDS["embed"]})


def test_neither_the_router_nor_a_trial_takes_a_model_that_cannot_write(tmp_path: Path) -> None:
    r = shelf(tmp_path, "entail").open()
    task = {"kind": "retrieval_entail", "classification": "public", "risk": "low"}
    assert routing_entries(r, task, AT) == ([], {"triage-tiny": ["not_a_chat_model"]})
    assert refusals(r, r.find("triage-tiny"), Settings(budget_bytes=10**10), None, AT) == ["not_admitted", "not_a_chat_model"]
    json.dumps(r.status(AT))
