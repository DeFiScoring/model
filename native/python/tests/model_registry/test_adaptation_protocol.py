"""The adaptation statement and an independent registry process agree on the wire shape."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from model_registry.registry_support import AT, AUTHORS, END, START, TASK_KIND, Shelf, context_for
from model_registry.test_models_command import run

from dsi_intelligence.approvals.adapters import request_of
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.model_registry.decisions import subject_problem
from dsi_intelligence.model_registry.documents import Catalogue, check, load_catalogue
from dsi_intelligence.model_registry.qualification import evaluation_problem, receipt_problem


def test_adaptation_statement_crosses_the_process_boundary_without_qualification(tmp_path: Path) -> None:
    shelf = Shelf(tmp_path / "synthetic", synthetic=True)
    evaluator = Path(__file__).resolve().parents[2] / "eval"
    given = {
        "profile": shelf.profile, "task_kind": TASK_KIND, "scope": shelf.profile["scope"],
        "max_context_tokens": shelf.profile["serving"]["context_tokens"], "issued_at": START, "expires_at": END,
    }
    made = subprocess.run(
        [sys.executable, "-P", str(evaluator / "tests" / "adaptation_fixture.py")],
        cwd=tmp_path, env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(evaluator)},
        input=json.dumps(given), text=True, capture_output=True, timeout=30, check=True,
    )
    packet = json.loads(made.stdout)
    proposal = check("qualification", packet["statement"])
    [receipt] = packet["receipts"]
    assert proposal["profile"] == shelf.id and proposal["evidence"] == [digest(receipt)]

    f = tmp_path / "review.json"
    context = context_for("qualification")
    f.write_text(json.dumps({**packet, "authors": AUTHORS, "context": context}))
    assert run("request", "qualification", f)[::2] == (3, "refused: qualification_binding_required\n")

    # This legacy catalogue fixture has no signature or standing. The public builder refuses it above.
    request = request_of("model_qualify", "models", context, proposal, AUTHORS)
    record = {"statement": proposal, "request": request}
    for changed, reason in (
        ({"scope": {"max_classification": "restricted", "risk_ceiling": "low"}}, "qualification_over_profile"),
        ({"max_context_tokens": 2049}, "qualification_over_profile"),
        ({"profile": digest("different fixture profile")}, "qualification_without_profile"),
        ({"task_kind": "other_task"}, "qualification_over_profile"),
        ({"expires_at": START}, "time_range_reversed"),
    ):
        mutated = {**record, "statement": {**proposal, **changed}}
        assert subject_problem("qualification", mutated) == "not_signed_for_this_statement"
        with pytest.raises(DsiError, match=reason):
            Catalogue(shelf.catalogue(qualifications=[mutated]))

    shelf.qualifications.append(record)
    old_catalogue, places = shelf.write()
    before = old_catalogue.read_bytes()
    code, out, _ = run("status", "--catalogue", old_catalogue, "--places", places, "--verify", "--at", AT)
    [model] = out["models"]
    assert (code, model["qualified"]) == (0, {TASK_KIND: False})
    assert {"synthetic", "authority_unavailable"} <= set(model["qualification_refusals"][TASK_KIND])
    expired = run("status", "--catalogue", old_catalogue, "--places", places, "--at", END)[1]["models"][0]
    assert "qualification_expired" in expired["qualification_refusals"][TASK_KIND]
    assert old_catalogue.read_bytes() == before

    shelf.version += 1
    shelf.withdrawn.append(digest(proposal))
    changed_catalogue, places = shelf.write()
    [model] = run("status", "--catalogue", changed_catalogue, "--places", places, "--verify", "--at", AT)[1]["models"]
    assert model["qualified"] == {TASK_KIND: False}
    assert "withdrawn" in model["qualification_refusals"][TASK_KIND]
    with pytest.raises(DsiError, match="catalogue_downgrade"):
        load_catalogue(before, min_version=shelf.version)


def test_independently_issued_portfolio_receipt_is_readable_without_granting_qualification(tmp_path: Path) -> None:
    evaluator = Path(__file__).resolve().parents[2] / "eval"
    produced = subprocess.run(
        [sys.executable, "-P", "-c", "import json; from tests.portfolio.test_receipt import made; print(json.dumps(made()[1]))"],
        cwd=tmp_path, env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(evaluator)},
        capture_output=True, text=True, timeout=30, check=True,
    )
    receipt = json.loads(produced.stdout)
    assert receipt_problem(receipt) is None
    now = utc_ms(AT)
    assert now is not None
    assert evaluation_problem(receipt, now) == "evaluation_with_a_stand_in"
