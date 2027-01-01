"""The readiness report. Every summary here is invented."""

from __future__ import annotations

import builtins
import json
import os
import socket
import subprocess
import sys
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from model_registry.registry_support import AT as SHELF_AT
from model_registry.registry_support import Shelf, model_authority
from readiness.readiness_support import AT, CASES, FIXTURES, TASK, case, corpus, d, evaluation, model, raws, ready, scope, seal, status, trial

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.entrypoints import cli
from dsi_intelligence.readiness.command import run as readiness_run
from dsi_intelligence.readiness.gates import GATES
from dsi_intelligence.readiness.inputs import read
from dsi_intelligence.readiness.report import compare, report
from dsi_intelligence.readiness.text import render

Json = dict[str, Any]
ROOT = Path(__file__).resolve().parents[2]
EVAL_EXAMPLE = ROOT / "eval/tests/portfolio/fixtures/receipt.synthetic.v1.json"


def of(*xs: Any, at: str = AT, **o: Any) -> Json:
    return report(read(raws(xs), historical=True), at=at, **o)


def row(x: dict[str, Json], **o: Any) -> Json:
    [r] = of(*x.values(), **o)["specialists"]
    return r


def gate(r: Json, name: str) -> tuple[str, str | None]:
    g = next(g for g in r["gates"] if g["gate"] == name)
    return g["state"], g["reason"]


def run(*argv: Any) -> tuple[int, str, str]:
    out: list[str] = []
    err: list[str] = []
    code = cli.main(["readiness", *map(str, argv)], cli.IO(out.append, err.append))
    return code, "".join(out), "".join(err)


@pytest.mark.parametrize(("name", "state", "gate", "reason", "issue"), [
    ("ready", "independently_reviewed", None, None, None),
    ("missing-data", "trial_complete", "corpus", "no_corpus_summary", 212),
    ("missing-model", "unavailable", "model", "model_not_registered", 210),
    ("stale-approval", "expired", "review", "qualification_expired", 28),
    ("changed-corpus", "trial_complete", "evaluation", "corpus_changed", 220),
])
def test_the_public_examples_name_the_next_blocked_step(name: str, state: str, gate: str | None, reason: str | None, issue: int | None) -> None:
    files = sorted((FIXTURES / name).glob("*.json"))
    assert {f.stem: json.loads(f.read_bytes()) for f in files} == case(name), "run readiness_support.py to renew the examples"
    code, out, _ = run("report", *files, "--at", AT, "--historical")
    r = json.loads(out)
    [s] = r["specialists"]
    n = s["next"] or {"gate": None, "reason": None, "issue": None}
    assert (code, s["state"], n["gate"], n["reason"], n["issue"]) == (0, state, gate, reason, issue)
    assert r["inputs"]["refused"] == {} and r["states"] == {state: 1}
    assert r["historical"] is True
    assert run("report", *reversed(files), "--at", AT, "--historical")[1] == out, "the order of the files does not matter"


def test_every_gate_that_does_not_pass_has_a_reason_an_issue_and_a_step() -> None:
    assert set(CASES) == {p.name for p in FIXTURES.iterdir()}
    for name in CASES:
        r = row(case(name))
        assert [g["gate"] for g in r["gates"]] == list(GATES)
        for g in r["gates"]:
            assert (g["state"] == "pass") == (g["reason"] is None) == (g["issue"] is None) == (g["next"] is None)


def test_manual_corpus_can_only_replay_historical_readiness() -> None:
    files = sorted((FIXTURES / "ready").glob("*.json"))
    code, out, _ = run("report", *files, "--at", AT)
    snapshot = json.loads(out)
    [item] = snapshot["specialists"]
    assert code == 0 and snapshot["historical"] is False
    assert item["state"] != "independently_reviewed" and not item["approved"]
    assert gate(item, "corpus") == ("blocked", "corpus_summary_historical")
    assert item["corpus"]["evidence"] == {"source": "historical", "current": False}


def test_a_saved_status_and_trial_cannot_establish_current_readiness() -> None:
    [item] = report(read(raws(ready().values())), at=AT)["specialists"]
    assert item["state"] == "blocked" and not item["approved"]
    assert gate(item, "files") == ("unavailable", "registry_source_unverified")
    assert gate(item, "trial") == ("blocked", "trial_resource_evidence_unverified")
    documents = {**ready(), "trial": trial(memory=None, cold_load_ms=None)}
    [item] = report(read(raws(documents.values())), at=AT)["specialists"]
    assert gate(item, "trial") == ("blocked", "trial_resources_unmeasured")
    assert item["trial"]["peak_bytes"] is None


def test_a_live_report_reads_the_registry_and_rejects_a_substituted_status(tmp_path: Path) -> None:
    s = Shelf(tmp_path / "shelf")
    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps(s.catalogue()))
    places = tmp_path / "places.json"
    places.write_text(json.dumps({"schema": "dsi.model-places.v1", "roots": s.places()}))
    sources = tmp_path / "sources.json"
    sources.write_text(json.dumps({"registry": {"catalogue": str(catalogue), "places": str(places)}, "corpora": []}))
    # The live path uses the process clock. The supplied time can only drive offline reports.
    argv = ["report", "--sources", str(sources)]
    out: list[str] = []
    now = utc_ms(SHELF_AT)
    assert now is not None
    args = partial(readiness_run, io=SimpleNamespace(out=out.append), clock=lambda: now)
    assert args(argv) == 0
    [item] = json.loads(out[0])["specialists"]
    assert item["model"] == s.profile["id"]
    assert gate(item, "files") == ("pass", None)
    assert gate(item, "admission") == ("blocked", "not_admitted")
    model_path = s.models / s.weights["files"][0]["path"]
    model_path.write_bytes(b"substituted")
    assert args(argv) == 0
    [altered] = json.loads(out[-1])["specialists"]
    assert gate(altered, "files")[0] == "blocked" and not altered["approved"]
    injected = tmp_path / "status.json"
    injected.write_text(json.dumps(status(model())))
    with pytest.raises(DsiError, match="live_evidence_conflict"):
        args([*argv, str(injected)])
    with pytest.raises(DsiError, match="invalid_arguments"):
        args([*argv, "--at", AT])


def test_without_any_summary_the_report_is_empty_and_without_a_status_the_model_is_unknown() -> None:
    assert of()["specialists"] == [] and "No specialist" in render(of())
    r = row({"scope": scope()})
    assert (r["state"], gate(r, "model"), r["trial"], r["identity"]) == ("unavailable", ("unavailable", "no_model_status"), None, None)
    assert gate(row({"scope": scope(model=None), "status": status()}), "model") == ("unavailable", "no_model_named")
    [s] = of(status(model()))["specialists"]
    assert (s["specialist"], s["tasks"], gate(s, "corpus")) == ("invented-model", [TASK], ("unavailable", "no_corpus_named")), "no scope: every model"


def test_nothing_invented_counts_as_real() -> None:
    fake = row({**ready(), "status": status(model(synthetic=True))})
    assert fake["state"] == "synthetic_only" and gate(fake, "trial")[0] == gate(fake, "evaluation")[0] == "synthetic_only"
    r = row({**ready(), "trial": trial(synthetic=True), "evaluation": evaluation(synthetic=True)})
    assert (r["state"], r["runs"]) == ("synthetic_only", {"trials": 1, "real_trials": 0, "evaluations": 1, "real_evaluations": 0})
    assert gate(row({**ready(), "corpus": corpus(synthetic=True)}), "corpus") == ("synthetic_only", "corpus_is_synthetic")
    example = json.loads(EVAL_EXAMPLE.read_bytes())
    r = row({**ready(), "status": status(model(profile=example["profile"])), "evaluation": example})
    assert gate(r, "evaluation") == ("synthetic_only", "evaluation_with_a_stand_in"), "the published example of the evaluator is accepted and passes nothing"


def test_current_evaluator_wire_format_is_visible_but_the_stand_in_cannot_qualify() -> None:
    example = json.loads(EVAL_EXAMPLE.with_name("receipt.synthetic.v2.json").read_bytes())
    r = row({**ready(), "status": status(model(profile=example["profile"])), "evaluation": example})
    assert gate(r, "evaluation") == ("synthetic_only", "evaluation_with_a_stand_in")
    assert (r["runs"]["evaluations"], r["approved"]) == (1, {})


def test_future_registry_status_cannot_establish_approval_at_an_earlier_cutoff() -> None:
    with pytest.raises(DsiError, match="status_in_the_future"):
        row({**ready(), "status": status(model(), at="2026-12-28T00:00:00Z")})


def test_an_arm_that_never_ran_is_no_stand_in_and_has_no_numbers() -> None:
    unrun = evaluation(result="unrun", synthetic=True, use=None, gates=[], measured_at=None, expires_at=None, verdict="defer", open=["unrun"])
    r = row({**ready(), "evaluation": unrun})
    assert gate(r, "evaluation") == ("blocked", "evaluation_not_completed")
    assert (r["evaluation"]["p50_ms"], r["evaluation"]["age_days"], r["evaluation"]["cost"]["status"]) == (None, None, "unknown")


def test_a_trial_cannot_qualify_itself() -> None:
    m = model()
    m["qualifications"][TASK]["evidence"] = [digest(trial())]
    r = row({**ready(), "status": status(m)})
    assert (r["state"], gate(r, "review")) == ("trial_complete", ("blocked", "review_without_evaluation"))
    x = ready()
    del x["evaluation"]
    assert row(x)["state"] == "trial_complete"
    r = row({**ready(), "evaluation": evaluation(verdict="defer", open=["not_reproduced"])})
    assert (gate(r, "evaluation"), gate(r, "review")) == (("blocked", "verdict_defer"), ("blocked", "review_without_evaluation"))


def test_newer_comparable_stop_is_not_hidden_by_previously_signed_pass() -> None:
    x = ready()
    recent = evaluation(verdict="stop", measured_at="2026-12-24T00:00:00Z")
    r = row({**x, "new_evaluation": recent})
    assert r["evaluation"]["verdict"] == "stop"
    assert r["state"] != "independently_reviewed"


def test_other_capability_cannot_qualify_a_task_even_when_the_approval_names_it() -> None:
    x = ready()
    x["evaluation"] = seal({**x["evaluation"], "capability": "retrieval"})
    row_model = x["status"]["models"][0]
    row_model["qualifications"][next(iter(row_model["qualifications"]))]["evidence"] = [digest(x["evaluation"])]
    assert row(x)["state"] != "independently_reviewed"


def test_same_capability_for_a_different_task_cannot_establish_readiness() -> None:
    x = ready()
    x["evaluation"] = evaluation(task_kind="cross_chain_reasoning")
    x["status"]["models"][0]["qualifications"][TASK]["evidence"] = [digest(x["evaluation"])]
    r = row(x)
    assert gate(r, "evaluation") == ("blocked", "evaluation_of_other_task")
    assert gate(r, "review") == ("blocked", "review_without_evaluation")
    assert r["evaluation"] is None


def test_every_named_receipt_must_still_support_a_readiness_review() -> None:
    x = ready()
    negative = evaluation(verdict="defer", measured_at="2026-12-19T00:00:00Z")
    x["status"]["models"][0]["qualifications"][TASK]["evidence"].append(digest(negative))
    r = row({**x, "prior_deferred_evaluation": negative})
    assert gate(r, "evaluation") == ("pass", None)
    assert gate(r, "review") == ("blocked", "review_without_evaluation")


def test_a_matching_profile_digest_does_not_hide_replaced_trial_weights() -> None:
    r = row({**ready(), "trial": trial(parts={**trial()["parts"], "weights": d("substituted weights")})})
    assert gate(r, "trial") == ("blocked", "trial_of_other_parts")


def test_a_scope_label_cannot_display_one_specialists_review_as_anothers() -> None:
    r = row({**ready(), "scope": scope(id="risk-explanation")})
    assert gate(r, "review") == ("blocked", "specialist_profile_mismatch") and not r["approved"]


@pytest.mark.parametrize(("change", "reason"), [
    ({"result": "partial"}, "evaluation_not_completed"), ({"identity": "unverified"}, "evaluation_without_identity"),
    ({"contamination": "not_scanned"}, "contamination_not_excluded"), ({"contamination": "overlap_found"}, "contamination_not_excluded"),
    ({"verdict": "stop"}, "verdict_stop"), ({"verdict": "go", "open": ["x"]}, "verdict_go"), ({"verdict": "go", "against": ["x"]}, "verdict_go"),
    ({"expires_at": AT}, "evaluation_expired"), ({"expires_at": None}, "evaluation_expired"), ({"measured_at": None}, "evaluation_expired"),
    ({"measured_at": "2026-12-28T00:00:00Z"}, "evaluation_expired"), ({"parts": {**evaluation()["parts"], "weights": d("other")}}, "evaluation_of_other_parts"),
    ({"parts": {k: v for k, v in evaluation()["parts"].items() if k != "corpus"}}, "corpus_changed"),
])
def test_an_evaluation_counts_only_when_nothing_is_open(change: Json, reason: str) -> None:
    r = row({**ready(), "evaluation": evaluation(**change)})
    assert gate(r, "evaluation")[1] == reason and r["state"] != "independently_reviewed"


@pytest.mark.parametrize(("change", "wanted"), [
    ({"result": "failed", "reasons": ["x"]}, ("blocked", "trial_failed")), ({"identity": "mismatch"}, ("blocked", "trial_without_identity")),
    ({"finished_at": "2026-12-28T00:00:00Z"}, ("blocked", "trial_in_the_future")), ({"finished_at": "2026-09-01T00:00:00Z"}, ("expired", "trial_too_old")),
])
def test_a_trial_counts_only_when_it_is_whole_and_recent(change: Json, wanted: tuple[str, str]) -> None:
    assert gate(row({**ready(), "trial": trial(**change)}), "trial") == wanted


def test_a_withdrawal_or_an_end_changes_the_next_report() -> None:
    x = ready()
    assert row(x, at="2027-02-28T23:59:59Z")["state"] == "independently_reviewed"
    assert row(x, at="2027-03-01T00:00:00Z")["state"] == "expired", "the approval ends"
    assert gate(row(x, at="2027-03-01T00:00:00Z"), "admission") == ("expired", "admission_expired")
    r = row({**x, "corpus": corpus(withdrawn=True)})
    assert (r["state"], r["next"]["reason"]) == ("revoked", "corpus_withdrawn")
    for refusals, wanted in (
        (["not_admitted"], ("blocked", "not_admitted")), (["weights:other", "admission_expired"], ("expired", "admission_expired")),
        (["admission_expired", "profile_withdrawn"], ("revoked", "profile_withdrawn")),
    ):
        assert gate(row({**x, "status": status(model(run_refusals=refusals))}), "admission") == wanted
    m = model(qualifications={}, qualification_refusals={TASK: ["weights:not_verified", "revoked"]}, run_refusals=["weights:not_verified"])
    r = row({**x, "status": status(m)})
    assert (gate(r, "files"), gate(r, "review"), r["state"]) == (("unavailable", "files_not_verified"), ("revoked", "revoked"), "revoked")
    assert gate(row({**x, "status": status(model(run_refusals=["weights:size_differs"]))}), "files") == ("blocked", "weights:size_differs")
    assert gate(row({**x, "corpus": corpus(rights_expire_at=None)}), "corpus") == ("expired", "rights_end_unknown")
    assert gate(row({**x, "corpus": corpus(items=0)}), "corpus") == ("blocked", "corpus_empty")


def test_every_task_needs_its_own_review() -> None:
    r = row({**ready(), "scope": scope(tasks=[TASK, "extract"])})
    assert (r["state"], gate(r, "review")) == ("trial_complete", ("blocked", "not_qualified_for_task"))


def test_the_same_run_twice_is_one_run_and_a_run_of_another_model_is_no_evidence() -> None:
    r = of(*ready().values(), trial(), evaluation(), corpus(), scope())
    assert r["inputs"]["repeated"] == 4 and r["specialists"][0]["runs"]["trials"] == 1
    cleanup = {"server_started": False, "server_gone": True, "prompts_erased": True}
    blocked = trial(profile=None, result="blocked", reasons=["x"], arms={"control": None, "candidate": None}, cleanup=cleanup)
    r = of(scope(), status(model()), corpus(), trial(profile=d("other")), evaluation(profile=d("other")), blocked)
    assert (r["inputs"]["runs_of_other_models"], r["inputs"]["runs_without_a_model"]) == (2, 1)
    assert gate(r["specialists"][0], "trial") == ("unavailable", "no_trial_receipt") and r["specialists"][0]["trial"] is None


def test_a_good_run_is_not_hidden_by_a_later_failed_one_or_by_a_stand_in() -> None:
    late = {"finished_at": "2026-12-26T00:00:00Z"}
    r = of(*ready().values(), trial(result="failed", reasons=["x"], **late), trial(synthetic=True, **late))["specialists"][0]
    assert gate(r, "trial")[0] == "pass" and (r["trial"]["result"], r["trial"]["synthetic"], r["runs"]["real_trials"]) == ("completed", False, 2)


def test_a_corrupted_or_unknown_summary_is_counted_and_never_used_or_shown() -> None:
    broken = {**evaluation(), "verdict": "stop"}
    extra = seal({**evaluation(), "private_note": "secret-text"})
    bad = [broken, extra, {"schema": "dsi.portfolio-receipt/2"}, {"schema": ["x"]}, [], trial(result="failed"), corpus(rights_checked_at="2026-02-30T00:00:00Z")]
    r = report(read([*raws([scope(), status(model()), *bad]), b"{", b'{"a":1,"a":2}', b"\xff"]), at=AT)
    assert r["inputs"]["refused"] == {
        "corpus:impossible_date": 1, "evaluation:seal_broken": 1, "evaluation:wrong_form": 2, "trial:wrong_form": 1, "unknown_kind": 2, "unreadable": 3,
    }
    assert r["specialists"][0]["runs"]["evaluations"] == 0 and "secret" not in json.dumps(r) + render(r)
    assert gate(row({**ready(), "evaluation": broken}), "evaluation") == ("unavailable", "no_evaluation_receipt")


def test_two_different_answers_to_one_question_are_refused() -> None:
    for a, b in ((scope(), scope(model=None)), (status(), status(model())), (corpus(), corpus(items=1))):
        with pytest.raises(DsiError, match="two_"):
            of(a, b)
    twice = scope()
    twice["specialists"] *= 2
    with pytest.raises(DsiError, match="specialist_twice"):
        of(twice)
    with pytest.raises(DsiError, match="status_in_the_future"):
        of(status(), at="2026-12-25T00:00:00Z")


def test_an_unknown_number_stays_unknown() -> None:
    use = {**evaluation()["use"], "accepted_cases": 0, "cost_usd_per_accepted_case": 0}
    gates = [{"metric": "accepted_task", "status": "unknown", "target": 0.8, "measured": {"families": 0, "families_passed": 0}},
             {"metric": "abstention_recall", "status": "unknown", "target": 0.9, "measured": {"families": 5, "families_passed": 5, "unobserved": 2}}]
    r = row({**ready(), "evaluation": evaluation(use=use, gates=gates), "trial": trial(memory=None, cold_load_ms=None)})
    e = r["evaluation"]
    assert e["cost"] == {"usd_per_accepted_case": None, "accepted_cases": 0, "attempts": 320, "status": "unknown"}
    assert (e["accepted_answers"], e["refused_when_it_should"], e["answered_when_it_could"]) == (None, None, None)
    assert (r["trial"]["peak_bytes"], r["trial"]["cold_load_ms"]) == (None, None)
    text = render(of(*{**ready(), "evaluation": evaluation(use=use, gates=gates)}.values()))
    assert "accepted unknown, refused when it should unknown" in text and "cost for each accepted case unknown" in text
    e = row(ready())["evaluation"]
    assert e["evidence"] == "reported"
    assert (e["accepted_answers"], e["cost"]["usd_per_accepted_case"], e["cost"]["status"]) == ({"passed": 90, "of": 100}, 0.01, "known")
    e = row({**ready(), "evaluation": evaluation(synthetic=True)})["evaluation"]
    assert e["evidence"] == "synthetic" and e["cost"]["status"] == "unknown"


def test_open_reasons_lose_everything_behind_the_first_word() -> None:
    r = of(*{**ready(), "evaluation": evaluation(verdict="defer", open=["simpler_arm_unrun:private-arm", "not_reproduced"])}.values())
    assert r["specialists"][0]["evaluation"]["open"] == ["not_reproduced", "simpler_arm_unrun"] and "private-arm" not in json.dumps(r)


def test_the_text_says_what_the_report_says() -> None:
    text = render(of(*ready().values()))
    for part in ("protocol-intelligence: independently_reviewed", "trial  completed, reported, 7 days old, peak memory 2500000000 bytes", "accepted 90 of 100",
                 "1 at once: p50 700 ms, p95 900 ms, answered 6 of 6, right 5 of 6", "It ran no model"):
        assert part in text, part
    assert "next   model: model_not_registered (#210)" in render(of(*case("missing-model").values()))


def test_a_comparison_names_changed_gates_and_compares_only_equal_groups() -> None:
    old, late = of(*ready().values()), "2026-12-28T00:00:00Z"
    faster = trial(cold_load_ms=1500, finished_at="2026-12-26T00:00:00Z")
    new = of(*{**ready(), "trial": faster, "corpus": corpus(withdrawn=True)}.values(), at=late)
    [c] = compare(old, new)["specialists"]
    assert (c["old"], c["new"], c["gates"]) == ("independently_reviewed", "revoked", [
        {"gate": "corpus", "old": "pass", "new": "revoked", "reason": "corpus_withdrawn"},
        {"gate": "evaluation", "old": "pass", "new": "blocked", "reason": "corpus_without_current_rights"},
        {"gate": "review", "old": "pass", "new": "blocked", "reason": "review_without_evaluation"},
    ])
    assert c["trial"]["comparable"] and c["trial"]["numbers"]["cold_load_ms"] == {"old": 2000, "new": 1500, "change": -500}
    for change, differs in (
        ({"plan": {**trial()["plan"], "repeats": 9}}, "budget"), ({"prompts_digest": d("x")}, "prompts"), ({"synthetic": True}, "synthetic"),
        ({"runtime": {**trial()["runtime"], "build": "b"}}, "build"), ({"machine": {**trial()["machine"], "cpus": 8}}, "machine"),
    ):
        [c] = compare(old, of(*{**ready(), "trial": trial(**change)}.values(), at=late))["specialists"]
        assert c["trial"] == {"comparable": False, "differs": [differs], "numbers": {}}
    other = evaluation(cohort={**evaluation()["cohort"], "cases": 1}, budget={**evaluation()["budget"], "max_calls": 1})
    [c] = compare(old, of(*{**ready(), "evaluation": other}.values(), at=late))["specialists"]
    assert c["evaluation"]["differs"] == ["cohort", "budget"]
    unknown = of(*{**ready(), "trial": trial(memory=None)}.values(), at=late)
    assert compare(old, unknown)["specialists"][0]["trial"]["numbers"]["peak_bytes"] == {"old": 2500000000, "new": None, "change": None}
    assert compare(old, of(*{**ready(), "scope": scope(id="another")}.values(), at=late))["added"] == ["another"]


def test_the_command_refuses_what_it_does_not_know(tmp_path: Path) -> None:
    f, g = tmp_path / "old.json", tmp_path / "new.json"
    f.write_text(run("report", "--at", AT)[1])
    g.write_text(run("report", "--at", "2026-12-28T00:00:00Z")[1])
    code, out, _ = run("compare", f, g)
    assert (code, json.loads(out)["specialists"]) == (0, [])
    assert run("compare", g, f)[0] == 2, "in the wrong order"
    changed = json.loads(f.read_text())
    f.write_text(json.dumps({**changed, "states": {"independently_reviewed": 1}}))
    assert run("compare", f, g)[0] == 2, "a changed report"
    f.write_text("[" * 100_000)
    assert run("compare", f, g)[0] == 2
    for bad in ([], ["report", "--at", "today"], ["report", tmp_path / "none"], ["report", "--max-age-days", "x"], ["compare", g, g, "--text"], ["promote"]):
        assert run(*bad)[0] == 2, bad


def test_the_status_of_the_real_registry_is_an_accepted_summary(tmp_path: Path) -> None:
    s, world = Shelf(tmp_path / "shelf"), model_authority(tmp_path / "authority")
    [r] = report(read(raws([s.open().status(SHELF_AT)]), historical=True), at=SHELF_AT)["specialists"]
    assert (gate(r, "files")[0], gate(r, "admission")) == ("pass", ("blocked", "not_admitted"))
    s.sign(world, "admission", s.admission())
    s.sign(world, "qualification", s.qualification())
    st = s.open(world).status(SHELF_AT)
    r = of(scope(model=s.profile["id"]), st, at=SHELF_AT)["specialists"][0]
    assert (gate(r, "admission")[0], r["admitted_until"], gate(r, "review")) == ("pass", "2027-03-01T00:00:00Z", ("blocked", "review_without_evaluation"))
    end = "2027-03-01T00:00:00Z"
    [expired] = report(read(raws([scope(model=s.profile["id"]), s.open(world).status(end)])), at=end)["specialists"]
    assert gate(expired, "admission")[0] == gate(expired, "review")[0] == "expired"
    assert expired["state"] == "expired" and not expired["approved"]
    s.withdrawn.append(s.id)
    [r] = of(s.open(world).status(SHELF_AT), at=SHELF_AT)["specialists"]
    assert r["state"] == "revoked"
    assert str(tmp_path) not in json.dumps(st)


def test_a_report_opens_only_the_named_files_and_no_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    files = sorted((FIXTURES / "ready").glob("*.json"))
    run("report", *files, "--at", AT)
    opened: list[str] = []
    real = builtins.open

    def refuse(*_: Any, **__: Any) -> Any:
        raise AssertionError("not allowed")

    def watched(self: Path, mode: str = "r", *a: Any, **k: Any) -> Any:
        assert mode == "rb"
        opened.append(str(self))
        return real(self, mode, *a, **k)

    monkeypatch.setattr(Path, "open", watched)
    for where, name in ((socket, "socket"), (subprocess, "Popen"), (os, "mkdir"), (os, "replace"), (os, "remove")):
        monkeypatch.setattr(where, name, refuse)
    code, out, _ = run("report", *files, "--at", AT)
    assert code == 0 and opened == [str(f) for f in files] and str(FIXTURES) not in out


def test_the_report_never_loads_the_evaluator() -> None:
    code = "import sys, dsi_intelligence.readiness.command; print([m for m in sys.modules if m.startswith('dsi_eval')])"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True).stdout.strip() == "[]"


def test_the_state_of_a_row_needs_every_gate_before_it_and_names_the_worst_end() -> None:
    r = row({**ready(), "status": status(model(run_refusals=["weights:size_differs"]))})
    assert (gate(r, "trial")[0], r["state"]) == ("pass", "blocked"), "a trial of files that are different now"
    r = row({**ready(), "corpus": corpus(withdrawn=True)}, at="2027-03-01T00:00:00Z")
    assert gate(r, "admission")[0] == "expired" and r["state"] == "revoked"


def test_specialists_come_in_one_order_and_a_real_failure_is_shown_before_a_stand_in() -> None:
    rows = [scope(id=x)["specialists"][0] for x in ("b", "a")]
    both = {**scope(), "specialists": rows}
    assert [r["specialist"] for r in of(both)["specialists"]] == ["a", "b"]
    r = row({**ready(), "trial": trial(result="failed", reasons=["x"])})
    x = of(*{**ready(), "trial": trial(result="failed", reasons=["x"])}.values(), trial(synthetic=True, finished_at="2026-12-26T00:00:00Z"))["specialists"][0]
    assert (x["trial"], gate(x, "trial")) == (r["trial"], ("blocked", "trial_failed"))
