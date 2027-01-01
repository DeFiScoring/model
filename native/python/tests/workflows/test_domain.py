"""The workflow with the specialist profiles and the typed calculations of `dsi-domain-tools`."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from approvals.approval_support import now_ms
from conftest import Repo
from domain_tools.world import World, needs_programs
from knowledge.knowledge_support import USE, iso
from workflows.workflow_support import MINUTE, NOTE, PRODUCT, Case, Json, label_of, says

from dsi_intelligence.core.canonical import canonical, digest, sha256
from dsi_intelligence.core.contracts import problems
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.domain_tools.client import Calculation
from dsi_intelligence.platform_contract.publish import NotAvailable, publish
from dsi_intelligence.workflows import running

SWAP = {"amount_in": "100", "reserve_in": "1000", "reserve_out": "1000"}
GAVE = {"type": "scenario_result", "text": "In this scenario the pool gives 90.", "quote": "amount_out: 90"}
READ = {"type": "source_statement", "text": "The runbook asks for a second independent source.", "quote": "needs a second independent source before anybody acts"}
PIN = "b" * 64
ONE = "eip155:1"


class Client:
    """The answer of a pool as fixed text. The real program gives the same in the tests that start it."""

    def __init__(self, state: str = "calculated", reason: str | None = None, *, result: Json | None = None, error: DsiError | None = None, pin: str = PIN, wait: float = 0) -> None:
        self.asked: list[Json] = []
        self._answer, self._error, self._pin, self._wait = (state, reason, None if state == "abstained" else result or {"amount_out": "90"}), error, pin, wait

    def calculate(self, q: Json, *, classification: str) -> Calculation:
        self.asked.append(q)
        assert classification == "public"
        time.sleep(self._wait)
        if self._error:
            raise self._error
        method = {"id": q["method"], "version": "1", "units": "units of the pool", "rounding": "down", "assumptions": ["no fee"]}
        assumed = any(e["basis"] == "assumed" for e in q["evidence"])
        receipt = {"tool": {"name": "domain-tools", "version": "0.1.0", "digest": self._pin}, "method": method, "basis": "scenario" if assumed else "observed"}
        return Calculation(*self._answer, receipt, digest(receipt))


class Domain(Case):
    """A Case with the second form of the request."""

    client: Any = None
    tools_file = "/operator/domain-tools.json"
    pin = PIN

    def prepare(self, change: Callable[[Json], Any] | None = None) -> None:
        seen = iso(self.ch.time - MINUTE)
        evidence = {
            "id": "synthetic.pool", "digest": "c" * 64, "basis": "assumed", "chain_id": ONE, "block": None,
            "finality": None, "observed_at": seen, "known_at": seen}
        self.input: Json = {
            "schema": "dsi.workflow-input.v1", "about": {self.document(): self.about(seen)},
            "calls": [{"method": "liquidity.constant_product", "chain_id": None, "numeraire": None, "inputs": SWAP, "evidence": [evidence]}]}
        if change:
            change(self.input)

    def about(self, seen: str) -> Json:
        return {"protocol": "Heron", "version": None, "chain_id": ONE, "deployment": None, "observed_at": seen, "known_at": seen, "finality": None, "upstream_group": "runbook"}

    def document(self) -> str:
        return next(p["citation"]["source_id"] for p in self.store.view(**USE)["passages"] if NOTE in p["text"])

    def request(self, **over: Any) -> Json:
        parts = {
            "input": {"data": "synthetic", "sha256": sha256(self.cohort.read_bytes()), "max_age_seconds": 3600},
            "calculation": {"tool": "domain-tools", "program_sha256": self.pin}, "limits": {"calculation_ms": 20_000, "answer_ms": 20_000}}
        parts = {k: {**v, **over.pop(k, {})} for k, v in parts.items()}
        return {
            "schema": "dsi.workflow-request.v2", "question": "What does the Heron market runbook say about a provider incident, and what does the pool give?",
            "specialist": "liquidity-liquidation", "family": "depth-under-stress", "subject": {"protocol": "Heron", "version": None, "chain_ids": [ONE], "deployment": None},
            "repo": PRODUCT, "revision": self.revision, "release": self.release, "as_of": self.as_of, **parts, **over}

    def written(self, **over: Any) -> list[str]:
        self.cohort.write_bytes(canonical(self.input).encode())
        file = self.base / "request.json"
        file.write_text(json.dumps(self.request(**over)))
        return ["run", str(file), "--cohort", str(self.cohort), "--domain-tools", self.tools_file, "--knowledge", str(self.knowledge), "--json"]

    def replay(self, id: str, *more: str) -> tuple[int, Json]:
        code, out, _ = asyncio.run(self.command("replay", id, "--domain-tools", self.tools_file, "--knowledge", str(self.knowledge), "--json", *more))
        return code, json.loads(out)


def good(call: Json) -> str:
    prompt = call["messages"][1]["content"]
    return says(*({**c, "evidence": [label_of(prompt, c["quote"])]} for c in (GAVE, READ)))(call)


@pytest.fixture
def case(repo: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Domain:
    c = Domain(repo, tmp_path)
    c.prepare()
    c.client = Client()
    monkeypatch.setattr(running, "connect", lambda file, **_: c.client)
    return c


def ended(r: Json) -> tuple[int, str, str]:
    return r["code"], r["report"]["status"], r["report"]["reason"]


def test_a_specialist_answers_from_the_calculation_and_the_research(case: Domain) -> None:
    r = case.go(good)
    report = r["report"]
    assert ended(r) == (0, "answered", "claims_need_a_reader"), (report["steps"], report["evidence_left_out"], (report["answer"] or {}).get("rejected_claims"))
    assert [c["text"] for c in report["answer"]["claims"]] == [GAVE["text"], READ["text"]] and report["claim_types"] == ["scenario_result", "source_statement"]
    assert report["escalation"]["needed"] and "assumed_inputs" in report["uncertainty"] and report["qualification"]["authorizes"] == []
    assert [(c["method"], c["status"], c["basis"]) for c in report["calculations"]] == [("liquidity.constant_product", "ok", "scenario")]
    receipts = json.loads(r["files"]["receipts.json"])
    assert [x["result"] for x in receipts] == ["passed", "incomplete", "incomplete", "incomplete"] and all(problems("receipt", x) == [] for x in receipts)
    assert all(problems("evidence", x["evidence"]) == [] for x in json.loads(r["files"]["evidence.json"]))
    assert json.loads(r["files"]["specialist.json"])["receipt"] == receipts[2]
    (line,) = r["files"]["calculation.ndjson"].splitlines()
    assert json.loads(line)["output"] == {"amount_out": "90"} and len(case.client.asked) == 1


def test_the_answer_step_uses_the_calculation_of_the_step_before_and_a_replay_repeats_all(case: Domain) -> None:
    r = case.go(good)
    assert case.replay(r["bundle"]) == (0, {"bundle": r["bundle"], "same": True, "differs": [], "status": "answered", "reason": "claims_need_a_reader"})
    case.client = Client(result={"amount_out": "91"})
    code, other = case.replay(r["bundle"])
    assert (code, other["same"], other["reason"]) == (4, False, "model_request_changed") and "calculation.ndjson" in other["differs"]


def test_a_source_that_the_input_does_not_name_is_left_out_with_a_reason(case: Domain) -> None:
    case.input["about"] = {}
    r = case.go(lambda c: says({**GAVE, "evidence": [label_of(c["messages"][1]["content"], GAVE["quote"])]})(c))
    assert ended(r)[1] == "answered" and {x["reason"] for x in r["report"]["evidence_left_out"]} == {"chain_id_unknown"}
    assert NOTE not in str(r["files"]["record.json"]) and all(x["gives"] == "calculation" for x in json.loads(r["files"]["evidence.json"]))


def test_restricted_research_is_left_out(repo: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    c = Domain(repo, tmp_path, access="programme-internal")
    c.prepare()
    monkeypatch.setattr(running, "connect", lambda file, **_: Client())
    r = c.go(lambda x: says({**GAVE, "evidence": [label_of(x["messages"][1]["content"], GAVE["quote"])]})(x) if NOTE not in str(x) else pytest.fail("the model saw it"))
    assert ended(r)[1] == "answered" and "rights_exceeded" in {x["reason"] for x in r["report"]["evidence_left_out"]}
    assert all(NOTE.encode() not in data for data in r["files"].values())


def test_without_a_model_the_calculation_is_kept(case: Domain) -> None:
    r = case.go(None)
    assert ended(r) == (5, "abstained", "no_model_available") and r["report"]["calculations"][0]["status"] == "ok"


@pytest.mark.parametrize(("client", "want"), [
    (Client("abstained", "evidence_stale"), (5, "abstained", "tool_unknown")),
    (Client(error=DsiError("refused", "halted")), (3, "refused", "halted")),
    (Client(error=DsiError("unavailable", "peer_failed")), (6, "failed", "peer_failed")),
    (Client(pin="d" * 64), (3, "refused", "calculator_changed")),
    (Client(wait=1), (6, "failed", "deadline_exceeded")),
], ids=["no number", "halted", "crashed", "another program", "too slow"])
def test_no_result_is_no_answer(case: Domain, client: Client, want: tuple[int, str, str]) -> None:
    case.client = client
    r = case.go(lambda _: pytest.fail("the model was asked"), limits={"calculation_ms": 300})
    assert ended(r) == want
    if want[2] != "tool_unknown":
        assert (r["report"]["calculation"], r["report"]["answer"]) == (None, None)


def test_a_stopped_run_starts_no_further_calculation(case: Domain) -> None:
    case.input["calls"] *= 3
    case.client = Client(wait=0.5)
    assert ended(case.go(good, limits={"calculation_ms": 200}))[2] == "deadline_exceeded" and len(case.client.asked) == 1


def test_a_partial_result_has_to_be_named_and_stays_a_failed_check(case: Domain) -> None:
    case.client = Client("partial", "price_stale")
    r = case.go(good)
    assert GAVE["text"] not in [c["text"] for c in r["report"]["answer"]["claims"]] and "incomplete_result_not_named" in str(r["report"]["answer"]["rejected_claims"])
    assert r["report"]["calculations"][0]["reason"] == "price_stale" and "incomplete_figures" in r["report"]["escalation"]["reasons"]


def drop(d: Json, *at: Any) -> None:
    for k in at[:-1]:
        d = d[k]
    del d[at[-1]]


def put(value: Any, *at: Any) -> Callable[[Json], None]:
    def change(d: Any) -> None:
        for k in at[:-1]:
            d = d[k]
        d[at[-1]] = value
    return change


FIRST = ("calls", 0, "evidence", 0)


@pytest.mark.parametrize(("change", "code"), [
    (put("2027-01-01T00:00:00Z", *FIRST, "known_at"), "cohort_after_as_of"),
    (put("soon", *FIRST, "known_at"), "input_malformed"),
    (put([], "calls"), "input_malformed"),
    (put([], "calls", 0, "evidence"), "input_malformed"),
    (put({"amount_in": 1.5}, "calls", 0, "inputs"), "input_malformed"),
    (put({"position": 1}, *FIRST, "block"), "input_malformed"),
    (put({"document.x": {}}, "about"), "input_malformed"),
    (put(1, "labels"), "input_malformed"),
    (put("lending.morpho.position", "calls", 0, "method"), "tool_not_allowed"),
    (lambda d: d["calls"].append({**d["calls"][0], "evidence": [{**d["calls"][0]["evidence"][0], "basis": "observed"}]}), "input_contradicts_itself"),
], ids=lambda x: x if isinstance(x, str) else "")
def test_an_input_that_does_not_fit_is_not_calculated(case: Domain, change: Callable[[Json], Any], code: str) -> None:
    change(case.input)
    assert ended(case.go(good)) == (3, "refused", code) and case.client.asked == []


def test_other_bytes_and_real_data_are_refused(case: Domain) -> None:
    assert ended(case.go(good, input={"sha256": "0" * 64}))[2] == "cohort_changed"
    assert ended(case.go(good, input={"data": "observed"}))[2] == "cohort_rights_not_checked" and case.client.asked == []


@pytest.mark.parametrize("over", [{"family": "exposure"}, {"specialist": "protocol-researcher"}, {"subject": {}}, {"input": {"max_age_seconds": 0}}, {"score": 1}], ids=str)
def test_a_malformed_request_leaves_no_report(case: Domain, over: Json) -> None:
    with pytest.raises(DsiError) as e:
        case.go(good, **over)
    assert e.value.kind == "usage" and not (case.home / "receipts" / "workflows").exists()


def test_each_form_of_a_request_has_its_own_program(case: Domain) -> None:
    argv = case.written()
    for words in (["--calculator", "/x"], ["--domain-tools", "/x", "--calculator", "/x"], []):
        at = argv.index("--domain-tools")
        with pytest.raises(DsiError, match="options_do_not_fit"):
            asyncio.run(case.command(*argv[:at], *words, *argv[at + 2:]))


def test_a_passage_that_is_withdrawn_while_the_model_writes_takes_the_claims_with_it(case: Domain) -> None:
    def respond(call: Json) -> str:
        case.store.apply_notice(case.ch.notice({"records": [{"record_id": case.records[0]["record_id"], "reason_code": "incorrect"}]}))
        return good(call)

    r = case.go(respond)
    assert ended(r) == (3, "refused", "evidence_withdrawn") and r["report"]["answer"] is None and "specialist.json" not in r["files"]
    assert READ["text"].encode() not in b"".join(r["files"].values())


def test_the_platform_does_not_get_this_form(case: Domain) -> None:
    r = case.go(good)
    ask = {"schema": "dsi.platform-request.v1", "kind": "protocol_intelligence", "report": r["bundle"], "audience": "public", "network": "net.synthetic", "revision": case.revision, "max_age_ms": 60_000}

    async def search(**_: Any) -> Json:
        return {"items": [], "gaps": []}

    with pytest.raises(NotAvailable) as e:
        asyncio.run(publish(ask, root=case.home / "receipts" / "workflows", search=search, now=case.ch.time))
    assert e.value.why == "report_form_not_offered"


@needs_programs
def test_the_real_rust_program_calculates_under_the_authority(repo: Repo, tmp_path: Path) -> None:
    c = Domain(repo, tmp_path, now=now_ms() // MINUTE * MINUTE)
    c.prepare()
    office = tmp_path / "office"
    office.mkdir()
    w = World(office)
    c.pin, c.tools_file = json.loads(w.places["tools"].read_text())["domain-tools"]["digest"], str(w.file())
    r = c.go(good)
    assert ended(r) == (0, "answered", "claims_need_a_reader"), (r["report"]["steps"], (r["report"]["answer"] or {}).get("rejected_claims"))
    kept = json.loads(r["files"]["calculation.ndjson"])
    assert kept["output"]["amount_out"] == "90" and kept["origin"]["schema"] == "dsi.domain-receipt/1"
    assert c.replay(r["bundle"])[1]["same"] and all(w.token.encode() not in data for data in r["files"].values())
    assert ended(c.go(good, calculation={"program_sha256": "0" * 64}))[2] == "calculator_changed"
    # An assumption has no age. An observation has one.
    c.input["calls"][0]["evidence"][0].update(basis="observed", block={"position": 100, "hash": "0xh100"}, finality="final")
    late = c.go(good, input={"max_age_seconds": 1})
    assert ended(late)[1] == "abstained" and late["report"]["calculations"][0]["reason"] == "evidence_stale"
    # The installed program as a process, without a model.
    c.prepare()
    env = {"DSI_HOME": str(c.home), "DSI_WEBSITE_REPO": str(c.repo.dir), "PATH": "/usr/bin:/bin", "HOME": "/nonexistent"}
    done = subprocess.run([Path(sys.executable).with_name("dsi-intelligence"), "workflow", *c.written()], env=env, cwd="/", capture_output=True, text=True, timeout=60)
    alone = c.read(done.returncode, done.stdout, done.stderr)
    assert ended(alone) == (5, "abstained", "no_model_available") and alone["files"]["calculation.ndjson"] == r["files"]["calculation.ndjson"]
    w.halt()
    assert ended(c.go(good)) == (3, "refused", "halted")


def test_replay_does_not_dispatch_tools_for_an_unrelated_report(case):
    from dsi_intelligence.workflows import bundle

    original = case.go(good)
    files = {k: v for k, v in original["files"].items() if k != bundle.MANIFEST}
    report = json.loads(files["report.json"])
    report["request"] = "0" * 64
    files["report.json"] = bundle.as_bytes(report)
    altered = bundle.save(original["dir"].parent, files)
    with pytest.raises(DsiError, match="report_request_changed"):
        case.replay(altered)
    assert len(case.client.asked) == 1
