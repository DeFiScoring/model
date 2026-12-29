from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from model_registry.registry_support import Shelf

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.model_registry.documents import Catalogue, check, load_catalogue, load_places


def refusal(f: Callable[[], Any]) -> DsiError:
    with pytest.raises(DsiError) as e:
        f()
    return e.value


def test_a_catalogue_has_one_digest_in_every_process_and_in_every_order(tmp_path: Path) -> None:
    s = Shelf(tmp_path)
    other = {**s.prompt, "id": "review"}
    a = load_catalogue(json.dumps(s.catalogue(prompts=[s.prompt, other])).encode())
    b = load_catalogue(json.dumps(s.catalogue(prompts=[other, s.prompt]), indent=3).encode())
    assert a.digest == b.digest != Catalogue(s.catalogue()).digest


#: Known answers. A change here gives every signed statement another subject, so it needs a new schema version.
def test_the_identity_of_a_document_does_not_drift(tmp_path: Path) -> None:
    s = Shelf(tmp_path)
    assert [digest(d)[:16] for d in (s.weights, s.runtime, s.prompt, s.profile)] == KNOWN
    assert Catalogue(s.catalogue()).digest[:16] == KNOWN_CATALOGUE


KNOWN = ["73c610f1f58d2531", "bce87621cfa4f76e", "388ed147869a47ee", "4a619382caeb3c02"]
KNOWN_CATALOGUE = "4d496c7be01c458a"


@pytest.mark.parametrize("id", ["latest", "tiny-latest", "tiny.latest-q4", "default", "Tiny", "tiny ", "tiny\n", "tiny_4b", "", "../tiny", "ti\u0131ny", "a" * 81])
def test_an_alias_or_an_unclear_name_is_no_name(tmp_path: Path, id: str) -> None:
    s = Shelf(tmp_path)
    assert refusal(lambda: check("weights", {**s.weights, "id": id})).code == "invalid_model_weights"


def test_a_name_that_only_contains_such_a_word_is_fine(tmp_path: Path) -> None:
    assert check("weights", {**Shelf(tmp_path).weights, "id": "latestone-4b"})


@pytest.mark.parametrize(("kind", "change", "why"), [
    ("weights", {"files": []}, "schema:files:minItems"),
    ("weights", {"extra": 1}, "schema:/:additionalProperties"),
    ("weights", {"files": [{"path": "../x.gguf", "size_bytes": 1, "sha256": "a" * 64}]}, "schema:files/0/path:pattern"),
    ("weights", {"files": [{"path": "x.gguf", "size_bytes": 1, "sha256": "a" * 64 + "\n"}]}, "schema:files/0/sha256:pattern"),
    ("weights", {"files": [{"path": p, "size_bytes": 1, "sha256": "a" * 64} for p in ("x.gguf", "X.gguf")]}, "duplicate_file"),
    ("weights", {"files": [{"path": "x.bin", "size_bytes": 1, "sha256": "a" * 64}]}, "format_mismatch"),
    ("weights", {"synthetic": 0}, "schema:synthetic:type"),
    ("runtime", {"program": "other"}, "program_not_listed"),
    ("runtime", {"dialect": "hosted"}, "schema:dialect:enum"),
    ("profile", {"tasks": []}, "schema:tasks:minItems"),
])
def test_a_malformed_document_is_refused_with_its_place(tmp_path: Path, kind: str, change: dict[str, Any], why: str) -> None:
    s = Shelf(tmp_path)
    e = refusal(lambda: check(kind, {**getattr(s, kind), **change}))
    assert (e.kind, why in e.detail) == ("usage", True), e.detail


def test_an_output_cap_that_fills_the_context_is_refused(tmp_path: Path) -> None:
    s = Shelf(tmp_path)
    s.profile["serving"]["max_output_tokens"] = 2048
    assert "output_fills_context" in refusal(lambda: check("profile", s.profile)).detail


def test_the_lists_of_a_catalogue_have_to_fit_together(tmp_path: Path) -> None:
    s = Shelf(tmp_path)

    def why(**o: Any) -> str:
        return refusal(lambda: Catalogue(s.catalogue(**o))).detail

    assert "duplicate_id:weights" in why(weights=[s.weights, {**s.weights, "family": "other"}])
    assert "duplicate_id:profiles" in why(profiles=[s.profile, {**s.profile, "revision": 2}]), "a new revision needs a name of its own"
    assert "profile_without_weights" in why(weights=[])
    assert "profile_without_runtime" in why(runtimes=[])
    assert "profile_without_prompt" in why(prompts=[])
    assert "context_over_model" in why(profiles=[{**s.profile, "serving": {**s.profile["serving"], "context_tokens": 4097}}])
    adapter = {"schema": "dsi.model-adapter.v1", "id": "lora", "synthetic": True, "weights": "d" * 64, "files": s.weights["files"], "licence": s.weights["licence"]}
    assert "adapter_without_weights" in why(adapters=[adapter])
    assert "profile_without_adapter" in why(profiles=[{**s.profile, "adapter": "e" * 64}])


def test_a_qualification_cannot_say_more_than_its_profile(tmp_path: Path) -> None:
    s = Shelf(tmp_path)
    request = {
        "operation": "model_qualify", "audience": "models", "purpose": "p", "actor": "a", "task_id": "t", "issue": 1, "repo": "o/r", "revision": "a" * 40,
        "input_digest": "0" * 64, "patch_digest": None, "subject": {"kind": "evidence", "digest": "0" * 64}, "authors": ["x"],
    }

    def why(**o: Any) -> str:
        return refusal(lambda: Catalogue(s.catalogue(qualifications=[{"statement": s.qualification(**o), "request": request}]))).detail

    assert "qualification_over_profile" in why(task_kind="code")
    assert "qualification_over_profile" in why(scope={"max_classification": "restricted", "risk_ceiling": "low"})
    assert "qualification_over_profile" in why(scope={"max_classification": "public", "risk_ceiling": "high"})
    assert "qualification_over_profile" in why(max_context_tokens=2049)
    assert "qualification_without_profile" in why(profile="f" * 64)
    assert "time_range_reversed" in why(expires_at="2026-12-01T00:00:00Z")
    assert "impossible_date" in why(expires_at="2026-02-30T00:00:00Z")
    twice = [{"statement": s.qualification(max_context_tokens=n), "request": request} for n in (1024, 2048)]
    assert "duplicate_qualification" in refusal(lambda: Catalogue(s.catalogue(qualifications=twice))).detail


def test_an_older_copy_and_an_unclear_file_are_refused(tmp_path: Path) -> None:
    s = Shelf(tmp_path)
    raw = json.dumps(s.catalogue()).encode()
    assert (refusal(lambda: load_catalogue(raw, min_version=2)).code, load_catalogue(raw, min_version=1).version) == ("catalogue_downgrade", 1)
    assert refusal(lambda: load_catalogue(raw.replace(b'"version": 1', b'"version": 1, "version": 1', 1))).code == "duplicate_name"
    assert refusal(lambda: load_places(b'{"schema": "dsi.model-places.v1", "roots": {"x": "relative"}}')).code == "invalid_model_places"
