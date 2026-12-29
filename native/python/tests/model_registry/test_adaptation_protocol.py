"""The adaptation statement and an independent registry process agree on the wire shape."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from approvals.approval_support import CONTEXT
from model_registry.registry_support import AT, AUTHORS, END, START, Shelf
from model_registry.test_models_command import run

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.model_registry.decisions import ModelDecisions, subject_problem
from dsi_intelligence.model_registry.documents import Catalogue, check, load_catalogue

_EXPORT_ADAPTATION = """\
import json
import sys

from dsi_eval.adaptation.example import statement
from dsi_eval.adaptation.state import statement_problems
from dsi_eval.core.canonical import digest, seal

given = json.load(sys.stdin)
profile = given.pop("profile")
receipt = seal({"schema": "dsi.portfolio-receipt/1", "profile": digest(profile),
                "synthetic": True, "identity": "unverified", "result": "completed", "verdict": "defer"})
proposal = statement(profile, evidence=[digest(receipt)], **given)
if statement_problems(proposal):
    raise SystemExit("invalid adaptation fixture")
print(json.dumps({"statement": proposal, "receipts": [receipt]}))
"""


def test_adaptation_statement_crosses_the_process_boundary_without_qualification(tmp_path: Path) -> None:
    shelf = Shelf(tmp_path / "synthetic", synthetic=True)
    evaluator = Path(__file__).resolve().parents[2] / "eval"
    given = {
        "profile": shelf.profile, "task_kind": "triage", "scope": shelf.profile["scope"],
        "max_context_tokens": shelf.profile["serving"]["context_tokens"], "issued_at": START, "expires_at": END,
    }
    made = subprocess.run(
        [sys.executable, "-P", "-c", _EXPORT_ADAPTATION],
        cwd=tmp_path, env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(evaluator)},
        input=json.dumps(given), text=True, capture_output=True, timeout=30, check=True,
    )
    packet = json.loads(made.stdout)
    proposal = check("qualification", packet["statement"])
    [receipt] = packet["receipts"]
    assert proposal["profile"] == shelf.id and proposal["evidence"] == [digest(receipt)]

    f = tmp_path / "review.json"
    f.write_text(json.dumps({**packet, "authors": AUTHORS, "context": CONTEXT}))
    assert run("request", "qualification", f)[::2] == (3, "refused: evidence_is_synthetic\n")

    # Building a request for catalogue inspection supplies no signature or standing.
    request = ModelDecisions.request_for("qualification", proposal, CONTEXT, AUTHORS)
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
    assert (code, model["qualified"]) == (0, {"triage": False})
    assert {"synthetic", "authority_unavailable"} <= set(model["qualification_refusals"]["triage"])
    assert "qualification_expired" in run("status", "--catalogue", old_catalogue, "--places", places, "--at", END)[1]["models"][0]["qualification_refusals"]["triage"]
    assert old_catalogue.read_bytes() == before

    shelf.version += 1
    shelf.withdrawn.append(digest(proposal))
    changed_catalogue, places = shelf.write()
    [model] = run("status", "--catalogue", changed_catalogue, "--places", places, "--verify", "--at", AT)[1]["models"]
    assert model["qualified"] == {"triage": False}
    assert "withdrawn" in model["qualification_refusals"]["triage"]
    with pytest.raises(DsiError, match="catalogue_downgrade"):
        load_catalogue(before, min_version=shelf.version)
