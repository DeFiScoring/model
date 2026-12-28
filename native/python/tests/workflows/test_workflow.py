"""The whole way of one question: request, cohort, retrieval, calculation, answer, second look, and the request for an evaluation."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import pytest
from conftest import Repo
from knowledge.knowledge_support import T0, iso
from workflows.workflow_support import ANOMALY, FOUND, MINUTE, NETWORK, NOTE, READ, Case, Json, StandIn, good_model, label_of, rust, says, tape

from dsi_intelligence.core.contracts import problems
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.workflows import bundle

real = pytest.param(rust, id="rust", marks=pytest.mark.skipif(not ANOMALY, reason="set DSI_ANOMALY_BIN to the built dsi-anomaly"))


@pytest.fixture(params=[pytest.param(StandIn, id="stand-in"), real])
def case(request: pytest.FixtureRequest, repo: Repo, tmp_path: Path) -> Case:
    return Case(repo, tmp_path, request.param)


@pytest.fixture
def fake(repo: Repo, tmp_path: Path) -> Case:
    return Case(repo, tmp_path)


def steps(r: Json) -> list[str]:
    return [s["status"] for s in r["report"]["steps"]]


def ended(r: Json) -> tuple[int, str, str]:
    return r["code"], r["report"]["status"], r["report"]["reason"]


def model(_: Any) -> str:
    raise AssertionError("no model may run")


def test_a_question_gets_claims_from_the_runbook_and_from_the_calculation_and_no_score(case: Case) -> None:
    r = case.go()
    report, a = r["report"], r["report"]["answer"]
    assert ended(r) == (0, "answered", "claims_need_a_reader"), report["steps"]
    assert steps(r) == ["passed"] * 5 + ["not_run"]
    assert [c["text"] for c in a["claims"]] == [FOUND["text"], "The runbook asks for a second independent source."] and a["rejected_claims"] == []
    evidence = {x["evidence"]["id"]: x for x in json.loads(r["files"]["evidence.json"])}
    computed, read = (evidence[c["evidence"][0]] for c in a["claims"])
    assert (computed["gives"], computed["evidence"]["kind"], read["gives"], read["evidence"]["kind"]) == ("calculation", "computation", "source", "research")
    assert FOUND["quote"] in computed["text"] and read["text"] is None, "the text of a source stays in its release"
    assert all(problems("evidence", x["evidence"]) == [] for x in evidence.values())
    q = report["qualification"]
    assert (q["model"], q["data"], q["use"], q["independently_evaluated"], q["authorizes"]) == ("unqualified", "synthetic", "development_only", False, [])


def test_the_receipts_name_the_input_the_program_and_the_output_and_stay_incomplete(case: Case) -> None:
    r = case.go()
    receipts, c = json.loads(r["files"]["receipts.json"]), r["report"]["calculation"]
    assert [problems("receipt", x) for x in receipts] == [[], [], []]
    assert [x["result"] for x in receipts] == ["passed", "incomplete", "incomplete"], "nobody has evaluated it"
    pinned = case.request()
    assert (c["input_sha256"], c["program_sha256"]) == (pinned["cohort"]["sha256"], pinned["calculation"]["program_sha256"])
    assert receipts[0]["input_digests"] == [c["input_sha256"], c["program_sha256"]] and receipts[0]["output_digests"] == [c["output_sha256"]]
    e = json.loads(r["files"]["evaluation-request.json"])
    assert (e["status"], e["evaluator_must_not_be_an_author"], e["subject"]["calculation"]) == ("not_run", True, c["result_digest"])


def test_a_replay_gives_the_same_bundle_without_the_model(case: Case) -> None:
    r = case.go()
    case.ch.time += MINUTE
    assert case.replay(r["bundle"]) == (0, {"bundle": r["bundle"], "same": True, "differs": [], "status": "answered", "reason": "claims_need_a_reader"})
    assert len(case.provider.calls) == 1
    code, out, _ = asyncio.run(case.command("verify", r["bundle"]))
    assert (code, out) == (0, "whole: 8 files, answered\n")


def test_without_a_model_the_result_of_the_calculation_is_still_there(case: Case) -> None:
    r = case.go(None)
    assert ended(r) == (5, "abstained", "no_model_available") and steps(r) == ["passed"] * 3 + ["abstained"] + ["not_run"] * 2
    assert r["report"]["calculation"] and r["report"]["qualification"]["model"] == "none"
    assert case.replay(r["bundle"])[0] == 0


# --- what a model says ----------------------------------------------------------------------------------------------------


def test_a_model_cannot_add_a_figure_a_score_or_an_order(case: Case) -> None:
    def lies(call: Json) -> str:
        e = [label_of(call["messages"][1]["content"], "provider_incident")]
        return says(
            {**FOUND, "text": "The incident of feed.c moved the level by 18 percent.", "evidence": e}, {**FOUND, "text": "The market has the grade B.", "evidence": e},
            {**FOUND, "text": "The incident of feed.b is a `chain_incident`.", "evidence": e}, {**FOUND, "quote": "the category is chain_incident", "evidence": e})(call)

    r = case.go(lies)
    assert ended(r) == (5, "abstained", "no_claim_was_supported")
    assert [c["reason"] for c in r["report"]["answer"]["rejected_claims"]] == [
        "unsupported_number", "score_not_authorized", "unsupported_code_name", "quote_not_in_evidence"]
    assert r["report"]["answer"]["tool_calls_executed"] == 0


@pytest.mark.parametrize("question", ["What is the credit score of the Heron market?", "What is the probability of a liquidation in the Heron market?"])
def test_a_question_for_a_score_reaches_no_model(fake: Case, question: str) -> None:
    r = fake.go(model, question=question)
    assert (r["code"], r["report"]["status"], fake.provider.calls) == (5, "abstained", [])


def test_a_broken_reply_is_a_failure_and_no_answer(fake: Case) -> None:
    r = fake.go(lambda _: "I think it is fine.")
    assert (r["code"], r["report"]["status"]) == (6, "failed") and r["report"]["reason"].startswith("inference_") and r["report"]["answer"]["claims"] == []


# --- the cohort -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("change", "code"), [
    (lambda t: t.update(records=[]), "cohort_empty"), (lambda t: t.update(labels=[]), "cohort_has_answers"),
    (lambda t: t["records"][3].update(network="net.other"), "cohort_of_another_network"),
    (lambda t: t["records"][-1].update(first_known_at="2027-01-01T00:00:00Z"), "cohort_after_as_of"),
    (lambda t: t.update(end="2027-01-01T00:00:00Z"), "cohort_after_as_of"), (lambda t: t.update(end="yesterday"), "cohort_malformed"),
    (lambda t: t.update(more=1), "cohort_malformed"), (lambda t: t.update(records=t["records"][:-40]), "cohort_stale"),
])
def test_a_cohort_that_does_not_fit_stops_the_run_before_everything_else(fake: Case, change: Any, code: str) -> None:
    change(fake.tape)
    r = fake.go(model)
    assert ended(r) == (3, "refused", code) and steps(r) == ["refused"] + ["not_run"] * 5
    assert (r["report"]["calculation"], r["report"]["answer"], fake.provider.calls) == (None, None, [])


def test_other_bytes_and_data_whose_rights_nobody_checked_are_refused(fake: Case) -> None:
    assert ended(fake.go(model, cohort={"sha256": "0" * 64}))[2] == "cohort_changed"
    assert ended(fake.go(model, cohort={"data": "customer"}))[2] == "cohort_rights_not_checked"
    assert ended(fake.go(model, cohort={"network": "net.other"}))[2] == "cohort_of_another_network"


def test_an_old_cohort_is_not_made_recent_by_a_late_delivery(fake: Case) -> None:
    fake.tape = {**fake.tape, "records": fake.tape["records"][:-40]}
    fake.tape["records"][-1]["first_known_at"] = fake.as_of
    assert ended(fake.go(model))[2] == "cohort_stale"


# --- the sources ----------------------------------------------------------------------------------------------------------


def test_a_withdrawn_release_an_expired_notice_and_another_release_give_no_answer(fake: Case) -> None:
    whole = fake.go()
    assert ended(fake.go(model, release=f"9:{'0' * 64}"))[:2] == (3, "refused")
    fake.ch.time += 48 * 60 * MINUTE
    r = fake.go(model)
    assert ended(r) == (3, "refused", "retrieval_notice_expired") and steps(r)[:3] == ["passed", "refused", "not_run"]
    code, again = fake.replay(whole["bundle"])
    assert (code, again["same"], again["reason"]) == (4, False, "retrieval_notice_expired")


def test_a_passage_that_is_withdrawn_while_the_model_writes_takes_the_claims_with_it(fake: Case) -> None:
    def slow(call: Json) -> str:
        said = good_model(call)
        fake.ch.revoke(fake.store, {"records": [{"record_id": fake.records[0]["record_id"], "reason_code": "incorrect"}]})
        return said

    r = fake.go(slow)
    assert ended(r) == (3, "refused", "evidence_withdrawn") and r["report"]["answer"] is None
    assert all(NOTE[:40].encode() not in data and b"second independent source" not in data for data in r["files"].values())
    assert r["report"]["calculation"], "the calculation does not depend on the passage"


def test_a_passage_whose_review_has_expired_is_not_read(repo: Repo, tmp_path: Path) -> None:
    case = Case(repo, tmp_path, now=T0, reviewed_for=MINUTE)
    assert case.go()["report"]["gaps"] == ["research_approval_not_checked"]
    case.ch.time += 2 * MINUTE
    case.as_of = iso(case.ch.time)
    case.tape = tape(case.as_of)
    r = case.go(None)
    assert r["report"]["gaps"] == ["retrieval_insufficient_evidence"]
    assert [x["gives"] for x in json.loads(r["files"]["evidence.json"])] == ["calculation"]


def test_restricted_research_does_not_reach_the_model(repo: Repo, tmp_path: Path) -> None:
    case = Case(repo, tmp_path, access="programme-internal")
    r = case.go(model)
    assert ended(r) == (3, "refused", "inference_policy_denied") and case.provider.calls == []


def test_missing_files_and_commits_end_before_a_report(fake: Case) -> None:
    for over, code in (({"revision": "a" * 40}, "unknown_revision"), ({"specialist": "coding-engineer"}, "invalid_workflow_request")):
        with pytest.raises(DsiError) as e:
            asyncio.run(fake.start(model, **over))
        assert e.value.code == code
    (fake.home / "research" / "exclusion.v1.json").unlink()
    r = fake.go(model)
    assert ended(r) == (6, "failed", "exclusion_list_required")


# --- the calculation ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("mode", "status", "code"), [
    ("refuse", "refused", "bad_tape"), ("crash", "failed", "calculator_failed"), ("garbage", "refused", "calculation_malformed"),
    ("empty", "refused", "calculation_empty"), ("cut", "refused", "calculation_incomplete"), ("changed_line", "refused", "calculation_receipt_does_not_match"),
    ("missing_line", "refused", "calculation_receipt_does_not_match"), ("other_network", "refused", "calculation_for_another_cohort"),
    ("later", "refused", "calculation_for_another_cohort"), ("odd_fields", "refused", "calculation_malformed"),
])
def test_a_calculation_that_failed_or_was_damaged_gives_no_figure(fake: Case, mode: str, status: str, code: str) -> None:
    fake.tool.mode.write_text(mode)
    r = fake.go(model)
    assert (r["report"]["status"], r["report"]["reason"]) == (status, code) and steps(r)[2:] == [status] + ["not_run"] * 3
    assert r["report"]["answer"] is None and fake.provider.calls == []
    assert len(json.loads(r["files"]["receipts.json"])) == 1, "there is no receipt for a calculation that does not hold"
    assert all(b"secret marker" not in data for data in r["files"].values())


def test_a_correction_replaces_the_verdict_that_it_corrects(fake: Case) -> None:
    fake.tool.mode.write_text("corrected")
    r = fake.go(None)
    [text] = [x["text"] for x in json.loads(r["files"]["evidence.json"]) if x["gives"] == "calculation"]
    assert "provider_incident" not in text and "the category is unknown, the cause is conflicting_sources." in text and "1 later corrections" in text


def test_another_program_and_another_tool_are_refused(case: Case) -> None:
    assert ended(case.go(model, calculation={"program_sha256": "0" * 64})) == (3, "refused", "calculator_changed")
    assert ended(case.go(model, calculation={"tool": "dsi-risk"})) == (3, "refused", "calculation_not_offered")


def test_a_program_that_is_gone_is_reported(fake: Case) -> None:
    work = fake.start(model)
    fake.tool.program.unlink()
    assert ended(fake.read(*asyncio.run(work))) == (6, "failed", "calculator_missing")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def test_a_calculation_that_takes_too_long_is_stopped_with_its_process(fake: Case) -> None:
    fake.tool.mode.write_text("hang")
    r = fake.go(model, limits={"calculation_ms": 3000})
    assert ended(r) == (6, "failed", "deadline_exceeded")
    assert not _alive(int((fake.base / "pid").read_text()))
    with pytest.raises(DsiError) as e:
        fake.replay(r["bundle"])
    assert e.value.code == "run_did_not_finish"


def test_a_model_that_takes_too_long_is_stopped(fake: Case) -> None:
    async def slow(_: Any) -> str:
        await asyncio.sleep(600)
        return ""

    r = fake.go(slow, limits={"answer_ms": 300})
    assert ended(r) == (6, "failed", "deadline_exceeded") and r["report"]["calculation"]


def test_a_signal_ends_the_run_in_a_report(fake: Case) -> None:
    fake.tool.mode.write_text("hang")
    pid = fake.base / "pid"

    async def go() -> tuple[int, str, str]:
        work = asyncio.ensure_future(fake.start(model))
        while not pid.exists() or not pid.read_text():
            await asyncio.sleep(0.01)
        os.kill(os.getpid(), 15)
        return await work

    code, out, _ = asyncio.run(go())
    report = json.loads(out)["report"]
    assert (code, report["status"], report["reason"]) == (1, "cancelled", "cancelled") and not _alive(int(pid.read_text()))


# --- the bundle -----------------------------------------------------------------------------------------------------------


def test_a_changed_an_added_and_a_missing_file_are_found(fake: Case) -> None:
    r = fake.go()
    dir: Path = r["dir"]

    def code() -> str | None:
        try:
            asyncio.run(fake.command("verify", r["bundle"]))
            return None
        except DsiError as e:
            return e.code

    assert code() is None
    for name in sorted(r["files"]):
        file = dir / name
        file.chmod(0o600)
        file.write_bytes(r["files"][name].replace(b"synthetic", b"real data", 1) if b"synthetic" in r["files"][name] else r["files"][name] + b" ")
        assert code() == "bundle_changed", name
        file.unlink()
        assert code() == "bundle_changed", name
        file.write_bytes(r["files"][name])
    (dir / "more.json").write_text("{}")
    assert code() == "bundle_changed"
    (dir / "more.json").unlink()
    (dir / "more").mkdir()
    assert code() == "bundle_changed"
    (dir / "more").rmdir()
    assert code() is None
    for id, why in (("0" * 64, "bundle_not_found"), ("../x", "invalid_bundle_id")):
        with pytest.raises(DsiError) as e:
            asyncio.run(fake.command("verify", id))
        assert e.value.code == why


def test_a_replay_with_other_inputs_says_what_differs(fake: Case) -> None:
    r = fake.go()
    fake.tool.program.write_text(fake.tool.program.read_text() + "# another version\n")
    code, again = fake.replay(r["bundle"])
    assert (code, again["same"], again["reason"]) == (4, False, "calculator_changed") and "report.json" in again["differs"]


def test_the_bundle_is_private(fake: Case) -> None:
    r = fake.go()
    assert (r["dir"].stat().st_mode & 0o777, {f.stat().st_mode & 0o777 for f in r["dir"].iterdir()}) == (0o700, {0o400})
    assert r["report"]["as_of"].replace("Z", ".000Z") == r["report"]["started_at"] and NETWORK == r["report"]["cohort"]["network"]


def test_without_a_release_only_code_and_the_calculation_are_read(fake: Case) -> None:
    r = fake.go(None, release="none")
    kinds = {x["evidence"]["kind"] for x in json.loads(r["files"]["evidence.json"])}
    assert "computation" in kinds and "research" not in kinds and r["report"]["release"] == "none"


def test_what_was_found_has_a_digest_without_the_time_of_the_run(fake: Case) -> None:
    first = fake.go()
    fake.ch.time += 1000
    second, silent = fake.go(), fake.go(None)
    a, b, c = (r["report"]["semantic_digest"] for r in (first, second, silent))
    assert first["bundle"] != second["bundle"] and a == b != c
    last = json.loads(first["files"]["receipts.json"])[-1]
    assert last["output_digests"][1] == a == json.loads(first["files"]["evaluation-request.json"])["semantic_digest"]
    assert (first["report"]["qualification"]["stand_ins"], silent["report"]["qualification"]["stand_ins"]) == (["model"], [])


def test_another_recorded_reply_gives_another_report(fake: Case) -> None:
    done = fake.go()
    files = {n: d for n, d in done["files"].items() if n != bundle.MANIFEST}
    files["record.json"] = files["record.json"].replace(b"asks for a second", b"wants a second")
    assert files["record.json"] != done["files"]["record.json"]
    # Whoever changes the reply can make a new bundle that is whole. Its report then does not follow from its record.
    forged = bundle.save(done["dir"].parent, files)
    code, again = fake.replay(forged)
    assert (code, again["same"]) == (4, False) and "report.json" in again["differs"]


# --- one supported, one contested and one withdrawn observation -----------------------------------------------------------

TWO, FIVE = (f"Reviewers paused the Heron market runbook for {n} rounds." for n in ("two", "five"))
GONE = "Reviewers never paused the Heron market runbook."
ROUNDS = "For how many rounds did the reviewers pause the Heron market runbook, and which provider incident does the cohort show?"


def test_supported_contested_and_withdrawn_observations_stay_apart(repo: Repo, tmp_path: Path) -> None:
    side = lambda name, text, stance: {"path": name, "data": text, "access_class": "public", "framing": {"claim": "heron.pause", "stance": stance}}
    case = Case(repo, tmp_path, more=[
        side("two.md", TWO, "supports"), side("five.md", FIVE, "disputes"), {"path": "gone.md", "data": GONE, "access_class": "public"}])
    gone = next(r for r in case.records if GONE in json.dumps(r["data"]))
    case.store.apply_notice(case.ch.notice({"records": [{"record_id": gone["record_id"], "reason_code": "incorrect"}]}))

    def respond(call: Json) -> str:
        prompt = call["messages"][1]["content"]
        assert TWO in prompt and FIVE in prompt and GONE not in prompt
        one, two = label_of(prompt, TWO), label_of(prompt, FIVE)
        return says(
            {**READ, "evidence": [label_of(prompt, READ["quote"])]},
            {"text": "Reviewers paused the runbook for two rounds.", "quote": TWO, "evidence": [one]},
            {"text": "The sources disagree about the pause: one says two rounds.", "quote": TWO, "evidence": [one, two]},
            {"text": "Reviewers never paused the runbook.", "quote": GONE, "evidence": [one]})(call)

    r = case.go(respond, question=ROUNDS)
    answer = r["report"]["answer"]
    assert answer["status"] == "answered", (r["report"]["reason"], r["report"]["gaps"], answer["rejected_claims"])
    assert [(c["text"][:12], c["contested"]) for c in answer["claims"]] == [("The runbook ", False), ("The sources ", True)]
    assert [c["reason"] for c in answer["rejected_claims"]] == ["one_sided_claim", "quote_not_in_evidence"]
    assert all(GONE.encode() not in r["files"][n] for n in ("report.json", "evidence.json"))
    assert case.replay(r["bundle"]) == (0, {"bundle": r["bundle"], "same": True, "differs": [], "status": "answered", "reason": "claims_need_a_reader"})


def test_the_evaluator_learns_what_was_fixed_and_what_was_not(fake: Case) -> None:
    asked = [json.loads(fake.go(m, **over)["files"]["evaluation-request.json"]) for m, over in ((good_model, {}), (None, {}), (good_model, {"specialist": "repository-analyst"}))]
    first, silent, other = (a["candidate"] for a in asked)
    assert {a["status"] for a in asked} == {"not_run"}
    parts = [p for c in (first, silent, other) for p in (*(v for k, v in c.items() if k != "budget"), *c["budget"].values())]
    assert all(set(p) == {"value", "absent"} and (p["value"] is None) != (p["absent"] is None) for p in parts)
    assert first["frozen_at"]["absent"] == "not_frozen_before_the_run" and first["budget"]["answer_ms"]["value"] == 20_000
    assert (first["budget"]["tokens"]["absent"], silent["budget"]["tokens"]["absent"]) == ("set_by_the_backend_file", "no_model")
    assert first["prompt"] == silent["prompt"] != other["prompt"] and first["retriever_config"] == other["retriever_config"]
