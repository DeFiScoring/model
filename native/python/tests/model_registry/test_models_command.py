from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from model_registry.registry_support import AT, AUTHORS, TASK_KIND, Shelf, context_for, model_authority

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.entrypoints import cli
from dsi_intelligence.model_registry import command


def run(*argv: Any) -> tuple[int, Any, str]:
    out: list[str] = []
    err: list[str] = []
    code = cli.main(["models", *map(str, argv)], cli.IO(out.append, err.append))
    text = "".join(out)
    return code, json.loads(text) if text.startswith("{") else text.strip(), "".join(err)


@pytest.fixture
def shelf(tmp_path: Path) -> Shelf:
    return Shelf(tmp_path / "shelf")


def test_status_tells_why_nothing_may_run(shelf: Shelf) -> None:
    c, p = shelf.write()
    code, out, _ = run("status", "--catalogue", c, "--places", p, "--verify", "--at", AT)
    [m] = out["models"]
    assert (code, m["may_run_in_trial"], m["run_refusals"], m["qualified"]) == (0, False, ["not_admitted"], {TASK_KIND: False})
    assert "weights:not_verified" in run("status", "--catalogue", c, "--at", AT)[1]["models"][0]["run_refusals"]


def test_verify_ends_with_a_refusal_when_a_file_differs(shelf: Shelf) -> None:
    c, p = shelf.write()
    assert run("verify", "triage-tiny", "--catalogue", c, "--places", p)[0] == 0
    (shelf.models / "tiny/tiny.gguf").write_bytes(b"x")
    code, out, _ = run("verify", "triage-tiny", "--catalogue", c, "--places", p)
    assert (code, out["verified"], out["problems"]) == (3, False, ["weights:size_differs"])
    code, _, err = run("verify", "latest", "--catalogue", c, "--places", p)
    assert (code, err) == (3, "refused: model_not_registered\n")


def test_request_and_apply_carry_one_signed_decision(shelf: Shelf, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = model_authority(tmp_path / "authority")
    monkeypatch.setattr(command, "connect", lambda **_: world.service)
    places = [x for k in ("program", "state", "anchor", "policy", "tools") for x in (f"--{k}", tmp_path / k)]
    given, envelope = tmp_path / "in.json", tmp_path / "envelope.json"
    given.write_text(json.dumps({"statement": shelf.admission(), "context": context_for("admission"), "authors": AUTHORS}))
    code, request, _ = run("request", "admission", given)
    assert (code, request["operation"], request["input_digest"]) == (0, "model_admit", digest(shelf.admission()))
    envelope.write_text(json.dumps(world.approve(request)))
    assert run("apply", "admission", given, "--envelope", envelope)[1]["code"] == "authority_unavailable"
    code, out, _ = run("apply", "admission", given, "--envelope", envelope, *places)
    assert (code, out["status"], out["synthetic"]) == (0, "done", True)
    shelf.admissions.append({"statement": shelf.admission(), "request": request})
    c, p = shelf.write()
    model = run("status", "--catalogue", c, "--places", p, "--verify", "--at", AT, *places)[1]["models"][0]
    assert (model["may_run_in_trial"], model["run_refusals"]) == (False, ["test_authority_only"])
    assert run("status", "--catalogue", c, *places[:4])[0] == 2, "some of the five places"


def test_a_qualification_without_its_real_receipts_is_not_even_a_request(shelf: Shelf, tmp_path: Path) -> None:
    f = tmp_path / "in.json"
    fake = shelf.receipt(synthetic=True)
    for receipts, why in (([], "evidence_incomplete"), ([fake], "evaluation_with_a_stand_in")):
        evidence = [digest(r) for r in receipts] or [digest(shelf.receipt())]
        f.write_text(json.dumps({"statement": shelf.qualification(evidence=evidence), "context": context_for("qualification"), "authors": AUTHORS, "receipts": receipts}))
        assert run("request", "qualification", f)[::2] == (3, f"refused: {why}\n")


def test_describe_and_digest_help_to_write_a_manifest(shelf: Shelf, tmp_path: Path) -> None:
    code, out, _ = run("describe", "gguf", shelf.models, "tiny/tiny.gguf")
    assert (code, out["files"], out["template_sha256"]) == (0, shelf.weights["files"], shelf.weights["template_sha256"])
    f = tmp_path / "w.json"
    f.write_text(json.dumps(shelf.weights))
    assert run("digest", "weights", f)[:2] == (0, digest(shelf.weights))


@pytest.mark.parametrize("argv", [[], ["status"], ["nothing"], ["verify"], ["digest", "catalogue", "x"], ["apply", "admission", "x"], ["status", "--min-version", "x", "--catalogue", "y"]])
def test_an_unclear_call_is_refused(argv: list[str]) -> None:
    assert run(*argv)[0] == 2


def test_a_catalogue_that_others_can_change_is_refused(shelf: Shelf) -> None:
    c, _ = shelf.write()
    c.chmod(0o666)
    assert run("status", "--catalogue", c)[::2] == (3, "refused: file_not_owned: only its owner may write it\n")


@pytest.mark.parametrize("part", ["weights", "tokenizer", "runtime", "prompt", "tools", "policy", "corpus", "profile"])
def test_qualification_rejects_receipts_for_substituted_parts(shelf: Shelf, tmp_path: Path, part: str) -> None:
    receipt = shelf.receipt(parts={**shelf.receipt()["parts"], part: "9" * 64})
    statement = shelf.qualification(evidence=[digest(receipt)])
    given = tmp_path / "qualification.json"
    given.write_text(json.dumps({"statement": statement, "context": context_for("qualification"), "authors": AUTHORS, "receipts": [receipt]}))
    catalogue, _ = shelf.write()
    assert run("request", "qualification", given, "--catalogue", catalogue)[::2] == (3, "refused: evidence_of_other_artifact\n")


def test_qualification_request_checks_evaluated_manifest_before_asking_for_a_signature(shelf: Shelf, tmp_path: Path) -> None:
    receipt = shelf.receipt(parts={**shelf.receipt()["parts"], "tokenizer": "9" * 64})
    statement = shelf.qualification(evidence=[digest(receipt)])
    statement["binding"]["parts"] = receipt["parts"]
    catalogue, _ = shelf.write()
    given = tmp_path / "qualification.json"
    given.write_text(json.dumps({"statement": statement, "context": context_for("qualification"), "authors": AUTHORS, "receipts": [receipt]}))
    assert run("request", "qualification", given, "--catalogue", catalogue, "--at", AT)[::2] == (3, "refused: qualification_of_other_artifact\n")
    given.write_text(json.dumps({"statement": shelf.qualification(), "context": context_for("qualification"), "authors": AUTHORS, "receipts": [shelf.receipt()]}))
    code, request, _ = run("request", "qualification", given, "--catalogue", catalogue, "--at", AT)
    assert (code, request["operation"], request["subject"]["digest"]) == (0, "model_qualify", digest(shelf.qualification()))


def test_qualification_request_and_apply_reject_withdrawn_evidence(shelf: Shelf, tmp_path: Path) -> None:
    given = tmp_path / "qualification.json"
    envelope = tmp_path / "envelope.json"
    receipt = shelf.receipt()
    given.write_text(json.dumps({"statement": shelf.qualification(), "context": context_for("qualification"), "authors": AUTHORS, "receipts": [receipt]}))
    shelf.withdrawn = [receipt["digest"]]
    catalogue, _ = shelf.write()
    envelope.write_text("{}")
    assert run("request", "qualification", given, "--catalogue", catalogue, "--at", AT)[::2] == (3, "refused: evaluation_withdrawn\n")
    with pytest.raises(DsiError, match="evaluation_withdrawn"):
        command.run(["apply", "qualification", str(given), "--catalogue", str(catalogue), "--envelope", str(envelope)], None, clock=lambda: utc_ms(AT))


def test_qualification_requires_task_bound_criteria_and_judgement_lineage(shelf: Shelf, tmp_path: Path) -> None:
    same = shelf.receipt()
    cases = (
        (shelf.receipt(task_kind="risk_explanation"), "evidence_of_other_task"),
        (shelf.receipt(evidence={"criteria": None}), "evidence_wrong_form"),
        (shelf.receipt(evidence={"identity_proof": None}), "evaluation_lineage_incomplete"),
        (shelf.receipt(evidence={"judged_at": "2027-01-01T00:00:00Z"}), "evaluation_judgement_time_invalid"),
        (shelf.receipt(evidence={"criteria": "f" * 64}), "evidence_incomplete"),
    )
    given = tmp_path / "qualification.json"
    for r, why in cases:
        named = same if why == "evidence_incomplete" else r
        given.write_text(json.dumps({
            "statement": shelf.qualification(evidence=[digest(named)]), "context": context_for("qualification"), "authors": AUTHORS, "receipts": [r],
        }))
        assert run("request", "qualification", given, "--at", AT)[::2] == (3, f"refused: {why}\n")
