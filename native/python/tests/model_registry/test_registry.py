from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from approvals.approval_support import BIN, World
from model_registry.registry_support import AT, AUTHORS, TASK_KIND, Shelf, context_for, file_of, gguf, model_authority

from dsi_intelligence.core.canonical import canonical, digest, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.model_registry.decisions import ModelDecisions, evidence_problem
from dsi_intelligence.model_registry.documents import Catalogue, load_catalogue
from dsi_intelligence.model_registry.registry import open_registry, prompt_matches
from dsi_intelligence.model_registry.view import choose
from dsi_intelligence.routing.router import load_policy

ID = "triage-tiny"


@pytest.fixture
def world(tmp_path: Path) -> World:
    return model_authority(tmp_path / "authority")


@pytest.fixture
def shelf(tmp_path: Path) -> Shelf:
    return Shelf(tmp_path / "shelf")


def run_refusals(s: Shelf, world: World | None = None, at: str = AT, **o: Any) -> list[str]:
    r = s.open(world, **o)
    return r.run_refusals(r.find(ID), at)


def test_registered_files_alone_let_nothing_run(shelf: Shelf, world: World) -> None:
    assert run_refusals(shelf, world) == ["not_admitted"]
    shelf.sign(world, "admission", shelf.admission())
    assert run_refusals(shelf, world) == []
    r = shelf.open(world)
    assert r.qualification(r.find(ID), TASK_KIND, AT) == (None, ["not_qualified_for_task"]), "an admission says nothing about quality"
    assert run_refusals(shelf) == ["authority_unavailable"], "without the authority the same catalogue proves nothing"


def test_nothing_counts_as_verified_before_somebody_has_looked(shelf: Shelf, world: World) -> None:
    shelf.sign(world, "admission", shelf.admission())
    assert run_refusals(shelf, world, verify=False) == ["weights:not_verified", "runtime:not_verified"]


def test_changed_files_and_a_place_that_nobody_named_stop_the_model(shelf: Shelf, world: World) -> None:
    shelf.sign(world, "admission", shelf.admission())
    r = shelf.open(world)
    m = r.find(ID)
    data = gguf(tail=b"Synthetic")
    (shelf.models / "tiny/tiny.gguf").write_bytes(data)
    assert r.run_refusals(m, AT) == ["weights:changed_since_verified"]
    assert r.verify(m) == ["weights:digest_differs"]
    (shelf.server / "llama-server").unlink()
    assert r.verify(m) == ["weights:digest_differs", "runtime:file_missing_or_link"]
    shelf.places = lambda: {}  # type: ignore[method-assign]
    assert run_refusals(shelf, world) == ["weights:place_unknown", "runtime:place_unknown"]


def test_an_admission_holds_for_one_exact_identity(shelf: Shelf, world: World) -> None:
    shelf.sign(world, "admission", shelf.admission())
    old = list(shelf.admissions)
    for change in (lambda: shelf.weights.update(family="other"), lambda: shelf.runtime.update(build="b2"), lambda: shelf.prompt.update(version=2),
                   lambda: shelf.profile["specialist"].update(version=2),
                   lambda: shelf.profile["serving"].update(context_tokens=1024)):
        change()
        shelf.sync()
        # Somebody moves the old signature to the new profile.
        moved = [{"statement": {**a["statement"], "profile": shelf.id}, "request": a["request"]} for a in old]
        assert run_refusals(shelf, world, admissions=moved) == ["not_signed_for_this_statement"]


@pytest.mark.parametrize(("change", "why"), [
    ({"licence": {"spdx": None, "text_sha256": "a" * 64, "obligations": "x", "uses": ["local_inference"]}}, "licence_unknown"),
    ({"licence": {"spdx": "MIT", "text_sha256": None, "obligations": "x", "uses": ["local_inference"]}}, "licence_unknown"),
    ({"licence": {"spdx": "MIT", "text_sha256": "a" * 64, "obligations": None, "uses": ["local_inference"]}}, "licence_unknown"),
    ({"licence": {"spdx": "MIT", "text_sha256": "a" * 64, "obligations": "x", "uses": ["evaluation"]}}, "licence_does_not_cover_use"),
    ({"tokenizer_sha256": None}, "tokenizer_unknown"),
    ({"template_sha256": None}, "template_unknown"),
    ({"max_context_tokens": None}, "context_unknown"),
    ({"quantization": {"label": None, "bits": None}}, "quantization_unknown"),
    ({"upstream": {"name": "x", "revision": None, "quantizer": None}}, "revision_unknown"),
])
def test_what_nobody_knows_stops_the_model_even_with_a_signature(shelf: Shelf, world: World, change: dict[str, Any], why: str) -> None:
    shelf.weights |= change
    shelf.sync()
    shelf.sign(world, "admission", shelf.admission())
    shelf.sign(world, "qualification", shelf.qualification())
    r = shelf.open(world)
    assert r.run_refusals(r.find(ID), AT) == [why]
    statement, reasons = r.qualification(r.find(ID), TASK_KIND, AT)
    assert statement is None and why in reasons


def test_time_withdrawal_and_a_stopped_authority_end_an_admission(shelf: Shelf, world: World) -> None:
    record = shelf.sign(world, "admission", shelf.admission())
    assert run_refusals(shelf, world, at="2026-11-30T23:59:59Z") == ["admission_not_yet_valid"]
    assert run_refusals(shelf, world, at="2027-03-01T00:00:00Z") == ["admission_expired"]
    for d in (digest(record["statement"]), shelf.id, digest(shelf.weights), digest(shelf.runtime), digest(shelf.prompt)):
        assert run_refusals(shelf, world, withdrawn=[d]) == ["withdrawn"]
    world.revoke("actor", "owner-1")
    assert run_refusals(shelf, world) == ["reviewer_withdrawn"]
    world.halt()
    assert run_refusals(shelf, world) == ["halted"]
    r = shelf.open()
    r._standing = lambda _: 1 / 0  # type: ignore[assignment]
    assert r.run_refusals(r.find(ID), AT) == ["authority_error"]


def test_only_a_registered_person_who_is_no_author_signs(shelf: Shelf, world: World) -> None:
    d = ModelDecisions(world.service)
    s = shelf.admission()
    own = d.request_for("admission", s, context_for("admission"), ["owner-1"])
    assert d.record("admission", s, world.approve(own), context_for("admission"), ["owner-1"])["code"] == "reviewer_is_author"
    assert d.record("admission", s, None, context_for("admission"), AUTHORS)["status"] == "refused"
    with pytest.raises(DsiError) as e:
        d.request_for("admission", s, context_for("admission"), [])
    assert e.value.code == "authors_missing"
    # A signature for an admission is none for a qualification.
    q = shelf.qualification()
    wrong = world.approve(d.request_for("admission", s, context_for("admission"), AUTHORS))
    assert d.record("qualification", q, wrong, context_for("qualification"), AUTHORS, receipts=[shelf.receipt()])["code"] == "wrong_operation"
    shelf.admissions.append({"statement": s, "request": d.request_for("admission", s, context_for("admission"), AUTHORS)})
    assert run_refusals(shelf, world) == ["not_recorded"], "a request that nobody signed"


def test_each_part_of_a_request_has_to_name_the_statement(shelf: Shelf, world: World) -> None:
    r = shelf.sign(world, "admission", shelf.admission())["request"]
    other = "0" * 64
    for change in ({"input_digest": other}, {"subject": {"kind": "evidence", "digest": other}}, {"operation": "model_qualify"}):
        moved = [{"statement": shelf.admission(), "request": {**r, **change}}]
        # The authority would answer for the request alone, so its yes must not be asked for here.
        reg = shelf.open(world, admissions=moved)
        reg._standing = lambda _: None  # type: ignore[assignment]
        assert reg.run_refusals(reg.find(ID), AT) == ["not_signed_for_this_statement"]


def test_an_alias_is_never_resolved(shelf: Shelf) -> None:
    r = shelf.open()
    assert r.find(ID).digest == r.find(shelf.id).digest == shelf.id
    for name in ("latest", "triage", "TRIAGE-TINY", "triage-tiny ", shelf.id[:12], "tiny-4b-q4km", None, 1):
        with pytest.raises(DsiError) as e:
            r.find(name)
        assert e.value.code == "model_not_registered"


def test_catalogue_and_model_handles_preserve_the_digested_identity(shelf: Shelf) -> None:
    raw = shelf.catalogue()
    r = open_registry(Catalogue(raw), places=shelf.places())
    raw["profiles"][0]["serving"]["parallel"] += 1
    raw["runtimes"][0]["build"] = "substitute"
    r0 = r.find(ID)
    assert (r0.profile["serving"]["parallel"], r0.runtime["build"]) == (2, "b1-synthetic")
    r0.profile["serving"]["parallel"] += 1
    assert r.verify(r0) == ["model_identity_changed"]
    assert r.find(ID).profile["serving"]["parallel"] == 2


def test_legacy_evidence_cannot_authorize_one_exact_specialist_task(shelf: Shelf) -> None:
    old = shelf.receipt(schema="dsi.portfolio-receipt/1")
    assert evidence_problem(shelf.qualification(evidence=[digest(old)]), [old]) == "evaluation_legacy_unresolved"


def test_status_uses_the_expiry_of_an_admission_that_actually_stands(shelf: Shelf, world: World) -> None:
    shelf.sign(world, "admission", shelf.admission(expires_at="2027-01-01T00:00:00Z"))
    revoked = shelf.sign(world, "admission", shelf.admission())
    r = shelf.open(world, withdrawn=[digest(revoked["statement"])])
    [m] = r.status(AT)["models"]
    assert m["may_run_in_trial"]
    assert m["admitted_until"] == "2027-01-01T00:00:00Z"


def test_a_qualification_rests_on_real_runs_of_the_same_profile(shelf: Shelf) -> None:
    def why(**o: Any) -> str | None:
        r = shelf.receipt(**o)
        return evidence_problem(shelf.qualification(evidence=[digest(r)]), [r])

    assert why() is None
    assert why(synthetic=True) == "evaluation_with_a_stand_in"
    assert why(synthetic=None) == "evidence_wrong_form"
    assert why(profile="0" * 64) == "evidence_of_other_profile"
    assert why(identity="unverified") == "evaluation_without_identity"
    assert why(result="failed") == "evaluation_not_completed"
    assert evidence_problem(shelf.qualification(), []) == "evidence_incomplete"
    assert evidence_problem(shelf.qualification(), [shelf.receipt(), shelf.receipt(note=1)]) == "evidence_incomplete"


def test_a_synthetic_model_never_qualifies(tmp_path: Path, world: World) -> None:
    s = Shelf(tmp_path / "s", synthetic=True)
    s.sign(world, "admission", s.admission())
    s.sign(world, "qualification", s.qualification())
    r = s.open(world)
    m = r.find(ID)
    assert (r.run_refusals(m, AT), r.qualification(m, TASK_KIND, AT)) == ([], (None, ["synthetic"]))
    assert r.status(AT)["models"][0]["qualified"] == {TASK_KIND: False}


def test_a_withdrawn_or_expired_newest_version_brings_no_older_one_back(shelf: Shelf, world: World) -> None:
    shelf.sign(world, "qualification", shelf.qualification())
    second = shelf.sign(world, "qualification", shelf.qualification(version=2, expires_at="2026-12-20T00:00:00Z"))
    r = shelf.open(world)
    assert r.qualification(r.find(ID), TASK_KIND, AT) == (None, ["qualification_expired"])
    r = shelf.open(world, withdrawn=[digest(second["statement"])])
    assert r.qualification(r.find(ID), TASK_KIND, AT) == (None, ["withdrawn"])


# -- routing ----------------------------------------------------------------------------------------------------------

POLICY = {
    "schema": "dsi.routing-policy.v1", "version": 1, "routes": [{
        "id": "local.triage", "kinds": [TASK_KIND], "executor": "model", "max_classification": "internal", "risk_ceiling": "low", "candidate": "tiny-4b-q4km",
        "family": "synth",
    }],
}
TASK = {"kind": TASK_KIND, "risk": "low", "classification": "public", "context_tokens": 1000}


def route(s: Shelf, world: World | None, at: str = AT, budget: int = 10**10, **o: Any) -> dict[str, Any]:
    return choose(s.open(world, verify=o.pop("verify", True), **o.pop("catalogue", {})), {**TASK, **o}, policy=POLICY, at=at, budget_bytes=budget)


def test_the_router_takes_only_a_signed_and_verified_model_and_names_the_registry(shelf: Shelf, world: World) -> None:
    shelf.sign(world, "admission", shelf.admission())
    assert route(shelf, world)["considered"][0]["gate"] == "not_qualified_for_task"
    shelf.sign(world, "qualification", shelf.qualification())
    d = route(shelf, world)
    assert (d["decision"], d["model_id"], d["model_digest"], d["registry_digest"]) == ("route", ID, shelf.id, shelf.open().digest)
    assert d["identity"]["weights"] == digest(shelf.weights) and d["registry_refusals"] == {}
    gates = {
        "digest_unknown": route(shelf, world, verify=False), "revoked": route(shelf, world, catalogue={"withdrawn": [shelf.id]}),
        "not_qualified_for_task": route(shelf, None), "context": route(shelf, world, context_tokens=2049), "memory": route(shelf, world, budget=10**9 - 1),
        "latency": route(shelf, world, max_latency_ms=899), "capability": route(shelf, world, needs=["embeddings"]),
    }
    assert {k: (d["decision"], d["considered"][0]["gate"]) for k, d in gates.items()} == {k: ("abstain", k) for k in gates}
    assert route(shelf, None)["registry_refusals"] == {ID: ["authority_unavailable"]}
    assert route(shelf, world, at="2027-04-01T00:00:00Z")["registry_refusals"] == {ID: ["qualification_expired"]}


def test_a_scope_that_does_not_cover_the_task_is_no_qualification(shelf: Shelf, world: World) -> None:
    shelf.sign(world, "qualification", shelf.qualification(scope={"max_classification": "public", "risk_ceiling": "low"}))
    assert route(shelf, world)["decision"] == "route"
    d = route(shelf, world, classification="internal")
    assert (d["decision"], d["registry_refusals"]) == ("abstain", {ID: ["qualification_scope"]})


def test_two_qualified_profiles_for_one_task_need_a_person(shelf: Shelf, world: World) -> None:
    shelf.sign(world, "qualification", shelf.qualification())
    first, record = dict(shelf.profile), list(shelf.qualifications)
    shelf.profile = {**first, "id": "triage-two"}
    assert route(shelf, world, catalogue={"profiles": [first, shelf.profile], "qualifications": record})["model_id"] == ID
    shelf.sign(world, "qualification", shelf.qualification())
    with pytest.raises(DsiError) as e:
        route(shelf, world, catalogue={"profiles": [first, shelf.profile]})
    assert e.value.code == "ambiguous_qualification"


def test_the_shipped_policy_still_abstains_for_every_model_task() -> None:
    from dsi_intelligence.model_registry.documents import Catalogue
    from dsi_intelligence.model_registry.registry import open_registry

    empty = {k: [] for k in ("weights", "adapters", "runtimes", "prompts", "profiles", "admissions", "qualifications", "withdrawn")}
    r, policy = open_registry(Catalogue({"schema": "dsi.model-catalogue.v1", "version": 1, **empty})), load_policy()
    kinds = {k for x in policy["routes"] if x["executor"] == "model" for k in x["kinds"]}
    assert kinds and all(choose(r, {**TASK, "kind": k}, policy=policy, at=AT, budget_bytes=10**12)["decision"] == "abstain" for k in kinds)


def test_the_folder_of_an_adapter_may_hold_nothing_else(shelf: Shelf, world: World) -> None:
    away = shelf.base / "adapter"
    adapter = {
        "schema": "dsi.model-adapter.v1", "id": "lora", "synthetic": False, "weights": digest(shelf.weights), "files": [file_of(away, "lora.gguf", b"x")],
        "licence": shelf.weights["licence"],
    }
    shelf.adapters, shelf.profile["adapter"], old = [adapter], digest(adapter), shelf.places
    shelf.places = lambda: {**old(), digest(adapter): str(away)}  # type: ignore[method-assign]
    shelf.sign(world, "admission", shelf.admission())
    assert run_refusals(shelf, world) == []
    registry = shelf.open(world)
    model = registry.find(shelf.id)
    assert registry.verify(model) == []
    file_of(away, "more.py", b"x")
    assert registry.file_problems(model) == ["adapter:changed_since_verified"]
    assert run_refusals(shelf, world) == ["adapter:unlisted_file"]


def test_a_prompt_is_its_exact_text(shelf: Shelf) -> None:
    m = shelf.open().find(ID)
    assert (prompt_matches(m, "Sort."), prompt_matches(m, "Sort. "), sha256("Sort.") == m.prompt["sha256"]) == (True, False, True)


def test_a_clean_process_finds_the_same_digest_and_identity(shelf: Shelf) -> None:
    c, p = shelf.write()
    argv = [sys.executable, "-m", "dsi_intelligence", "models", "verify", ID, "--catalogue", str(c), "--places", str(p)]
    root = Path(__file__).parents[2]
    outs = {subprocess.run(argv, cwd=root, env={"PATH": os.environ["PATH"], "PYTHONHASHSEED": seed}, capture_output=True, check=True).stdout for seed in ("1", "2")}
    [out] = outs
    assert shelf.open().digest.encode() in out and shelf.id.encode() in out and str(shelf.base).encode() not in out


@pytest.mark.skipif(not BIN, reason="set DSI_AUTHORITY_BIN to the built dsi-authority")
def test_local_governance_through_the_real_authority(shelf: Shelf, tmp_path: Path) -> None:
    rust = model_authority(tmp_path / "rust", real=True)
    decisions = ModelDecisions(rust.service)
    statement, context = shelf.admission(), context_for("admission")
    request = decisions.request_for("admission", statement, context, AUTHORS)
    envelope = rust.approve(request, statement={"authors": AUTHORS})
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(decisions.record, "admission", statement, envelope, context, AUTHORS) for _ in range(2)]
        outcomes = [attempt.result()["status"] for attempt in attempts]
    assert outcomes.count("done") == 1 and set(outcomes) <= {"done", "in_progress", "already_done"}
    admission = {"statement": statement, "request": request}
    shelf.admissions.append(admission)
    assert rust.service.standing(admission["request"]) is None
    assert decisions.standing(admission["request"]) == "test_authority_only"
    assert run_refusals(shelf, rust) == []
    for change, code in (({"verdict": "defer"}, "verdict_defer"), ({"capability": "retrieval"}, "evidence_of_other_capability")):
        receipt = shelf.receipt(**change)
        statement = shelf.qualification(evidence=[digest(receipt)])
        with pytest.raises(DsiError, match=code):
            decisions.request_for("qualification", statement, context_for("qualification"), AUTHORS, receipts=[receipt])
        assert run_refusals(shelf, rust) == [] and route(shelf, rust)["decision"] == "abstain"
    record = shelf.sign(rust, "qualification", shelf.qualification())
    assert rust.service.standing(record["request"]) is None
    assert decisions.standing(record["request"]) == "test_authority_only"
    assert route(shelf, rust)["decision"] == "route"
    assert route(shelf, rust, kind="research")["decision"] == "abstain"
    previous = canonical(shelf.catalogue()).encode()
    rust.revoke("record-digest", digest(record["statement"]))
    assert rust.service.standing(record["request"]) == "decision_revoked"
    assert route(shelf, rust)["decision"] == "abstain" and run_refusals(shelf, rust) == []

    with pytest.raises(DsiError, match="catalogue_downgrade"):
        load_catalogue(previous, min_version=shelf.version + 1)
    restored = open_registry(load_catalogue(previous), places=shelf.places(), standing=rust.service.standing)
    model = restored.find(ID)
    assert restored.verify(model) == []
    assert restored.qualification(model, TASK_KIND, AT) == (None, ["decision_revoked"])


def test_a_newer_stop_revokes_eligibility_without_changing_the_signed_history(shelf: Shelf, world: World) -> None:
    shelf.sign(world, "admission", shelf.admission())
    record = shelf.sign(world, "qualification", shelf.qualification())
    newer = shelf.receipt(verdict="stop", measured_at="2026-12-20T00:00:00Z")
    changed = shelf.open(world, evaluations=[newer])
    assert changed.qualification(changed.find(ID), TASK_KIND, AT) == (None, ["evaluation_superseded"])
    assert changed.catalogue.qualifications == [record] and changed.run_refusals(changed.find(ID), AT) == []


def test_a_specialist_with_two_required_capabilities_defers_on_partial_coverage(shelf: Shelf) -> None:
    from dsi_intelligence.specialists.profiles.catalog import profile

    name = "cross-chain-reasoning"
    shelf.profile.update(specialist={"id": name, "version": 1, "digest": profile(name)["digest"]}, tasks=["cross_chain_reasoning"])
    one = shelf.receipt(capability="blockchain-intelligence")
    two = shelf.receipt(capability="protocol-intelligence")
    statement = shelf.qualification(evidence=[digest(one)])
    assert evidence_problem(statement, [one]) == "evidence_coverage_incomplete"
    assert evidence_problem({**statement, "evidence": [digest(one), digest(two)]}, [two, one]) is None


def test_one_artifact_does_not_inherit_qualification_for_its_other_task(shelf: Shelf, world: World) -> None:
    unrelated = "risk_explanation"
    shelf.profile["tasks"].append(unrelated)
    shelf.sign(world, "qualification", shelf.qualification())
    r = shelf.open(world)
    m = r.find(ID)
    assert r.qualification(m, TASK_KIND, AT)[0] is not None
    assert r.qualification(m, unrelated, AT) == (None, ["not_qualified_for_task"])
    with pytest.raises(DsiError, match="unsupported_qualification_scope"):
        ModelDecisions(world.service).request_for(
            "qualification", shelf.qualification(task_kind=unrelated), context_for("qualification"), AUTHORS, receipts=[shelf.receipt()],
        )
