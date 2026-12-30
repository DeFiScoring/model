"""Public synthetic projection vectors through the installed Python, Rust and TypeScript boundary."""

from __future__ import annotations

import json
import os
import select
import shutil
import statistics
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from approvals.approval_support import now_ms
from conftest import Repo
from domain_tools.world import World, needs_programs
from workflows.test_domain import GAVE, MINUTE, Client, Domain, label_of, says

from dsi_intelligence.core.canonical import canonical, digest, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.wire import call
from dsi_intelligence.domain_tools.client import connect
from dsi_intelligence.knowledge.release.envelope import seal_envelope
from dsi_intelligence.platform_contract import scoped, specialist
from dsi_intelligence.platform_contract.contract import SPECIALIST_COMMAND
from dsi_intelligence.specialists.profiles.tools import as_evidence, domain_request
from dsi_intelligence.workflows import bundle, running
from dsi_intelligence.workflows.domain import check_input

SCOPED_GOLDEN = json.loads(Path(__file__).with_name("specialist-scoped-golden.v1.json").read_text())
GOLDEN = json.loads(Path(__file__).with_name("specialist-golden.v1.json").read_text())
PROGRAM = Path(sys.executable).with_name("dsi-intelligence")
PROBE = Path(__file__).resolve().parents[3] / "typescript/test/specialist-probe.ts"


def _signed_operator(case, request, pin, *, account, name, **updates):
    active = case.store.status()["notice"]["sha256"]
    scoped_request = {
        "schema": SCOPED_GOLDEN["request_schema"], "account": account, "release": case.release, "notice": active, "projection": request,
    }
    permit = {
        "schema": scoped.PERMIT, "account": account, "release": case.release, "notice": active,
        "revision": request["revision"], "cohort": pin, "reports": [request["report"]],
        "issued_at_ms": case.ch.time - 1_000, "expires_at_ms": case.ch.time + 600_000, **updates,
    }
    operator = {
        "schema": scoped.OPERATOR, "account": account, "keyring": case.ch.keyring,
        "permit": json.loads(seal_envelope(type=scoped.PERMIT, payload=permit, **case.ch.signer)),
        "knowledge": {**json.loads(case.knowledge.read_text()), "purpose": "research", "audience": "public"},
    }
    path = case.home / name
    path.write_text(canonical(operator))
    path.chmod(0o600)
    return path, scoped_request


@needs_programs
def test_the_installed_projection_repeats_rust_and_serves_the_typescript_client(repo: Repo, tmp_path: Path) -> None:
    c = Domain(repo, tmp_path, now=now_ms() // MINUTE * MINUTE)
    c.prepare()
    c.input["about"] = {}
    swap = c.input["calls"][0]
    swap["evidence"][0]["digest"] = digest(swap["inputs"])
    office = tmp_path / "office"
    office.mkdir()
    w = World(office)
    c.pin, c.tools_file = json.loads(w.places["tools"].read_text())["domain-tools"]["digest"], str(w.file())
    supported = c.go(lambda x: says({**GAVE, "evidence": [label_of(x["messages"][1]["content"], GAVE["quote"])]})(x))
    abstained = c.go(None)
    assert supported["report"]["status"] == "answered"
    assert abstained["report"]["status"] == "abstained"
    pin = supported["report"]["cohort"]["sha256"]
    root = c.home / "receipts" / "workflows"
    env = {"DSI_HOME": str(c.home), "PATH": "/usr/bin:/bin"}
    args = [str(PROGRAM), "platform", "serve", "--synthetic-cohort-digest", pin, "--specialist-tools", c.tools_file]
    req = {**GOLDEN["request"], "report": supported["bundle"], "revision": c.revision}

    def query(**patch):
        return call(args, env=env, cwd="/", command=SPECIALIST_COMMAND, value={**req, **patch}, deadline_ms=30_000)

    with pytest.raises(DsiError, match="authority_unavailable"):
        call([str(PROGRAM), "platform", "serve"], env=env, cwd="/", command=SPECIALIST_COMMAND, value=req, deadline_ms=30_000)

    for item, golden in zip((supported, abstained), GOLDEN["cases"], strict=True):
        result = query(report=item["bundle"])
        assert result["request"] == digest({**req, "report": item["bundle"]})
        assert result["source"] == {"kind": "synthetic_cohort", "digest": pin}
        value = result["value"]
        assert {k: result[k] for k in ("reason", "status")} == {k: golden[k] for k in ("reason", "status")}
        assert ({k: value[k] for k in ("field", "decimal", "unit")} if value else None) == golden["value"]
        assert GAVE["text"] not in json.dumps(result) and w.token not in json.dumps(result)

    for patch, code in (({"audience": "internal"}, "authority_unavailable"), ({"max_age_ms": 1}, "stale_report"),
                        ({"schema": "dsi.platform-specialist-request.v2"}, "invalid_platform_request"), ({"revision": "b" * 40}, "revision_changed")):
        with pytest.raises(DsiError, match=code):
            query(**patch)

    files = {name: data for name, data in supported["files"].items() if name != bundle.MANIFEST}
    r = supported["report"]
    original_request = json.loads(files["request.json"])
    checked = check_input(files["cohort.json"], original_request)
    work = domain_request(checked.calls[0], {**original_request, "max_age_seconds": 3600, "classification": "public"})
    forged = json.loads(files["calculation.ndjson"])
    forged["output"]["amount_out"] = "91"
    forged["output_digest"] = digest(forged["output"])
    item = as_evidence(forged, work, classification="public")
    evidence = [{"evidence": item["evidence"], "gives": "calculation", "text": item["text"]}]
    new_values = bundle.as_bytes(forged)
    rehashed = {**r, "evidence_digest": digest(evidence), "calculation": {
        **r["calculation"], "output_sha256": sha256(new_values), "result_digest": digest([forged]), "evidence": [item["evidence"]["id"]],
    }}
    altered_files = {"calculation.ndjson": new_values, "evidence.json": bundle.as_bytes(evidence), "report.json": bundle.as_bytes(rehashed)}
    with pytest.raises(specialist.NotAvailable, match="calculation_replay_changed"):
        specialist.project(req, {**files, **altered_files}, clock=now_ms, synthetic_cohort=pin, connect=lambda role: connect(c.tools_file, role=role))
    private = [{**evidence[0], "gives": "source", "evidence": {**item["evidence"], "classification": "restricted"}}]
    for change in (
        altered_files,
        {"evidence.json": bundle.as_bytes(private), "report.json": bundle.as_bytes({**r, "evidence_digest": digest(private)})},
        {"cohort.json": files["cohort.json"] + b"\n"},
        {"report.json": bundle.as_bytes({**r, "qualification": {**r["qualification"], "data": "observed"}})},
        {"calculation.ndjson": files["calculation.ndjson"].replace(b"raw token units", b"whole tokens")},
        {"evidence.json": bundle.as_bytes([{"gives": "source"}])},
        {"calculation.ndjson": files["calculation.ndjson"] * 2},
    ):
        with pytest.raises(DsiError) as error:
            query(report=bundle.save(root, {**files, **change}))
        assert error.value.code == "not_available", tuple(change)

    missing = {name: data for name, data in files.items() if name != "calculation.ndjson"}
    with pytest.raises(DsiError, match="not_available"):
        query(report=bundle.save(root, missing))

    account, another = (SCOPED_GOLDEN[k] for k in ("account", "another_account"))
    operator, bound = _signed_operator(c, req, pin, account=account, name="operator-a.json")
    other_file, other = _signed_operator(c, {**req, "report": abstained["bundle"]}, pin, account=another, name="operator-b.json")

    def query_scoped(value, *, file=operator, command=scoped.COMMAND):
        return call([*args, "--specialist-operator", str(file)], env=env, cwd="/", command=command, value=value, deadline_ms=30_000)

    first = query_scoped(bound)
    second = query_scoped(other, file=other_file)
    assert (first["schema"], first["account"], first["request"], first["projection"]["value"]["decimal"]) == (
        SCOPED_GOLDEN["result_schema"], account, digest(bound), "90",
    )
    assert second["account"] == another and second["projection"]["status"] == "abstained"
    assert first["expires_at_ms"] < first["projection"]["expires_at_ms"]

    for denied, owner in ((bound, other_file), (other, operator), ({**other, "projection": req}, other_file)):
        with pytest.raises(DsiError, match="not_available"):
            query_scoped(denied, file=owner)
    with pytest.raises(DsiError, match="not_available"):
        query_scoped(req, command=SPECIALIST_COMMAND)
    with pytest.raises(DsiError, match="invalid_platform_request"):
        query_scoped({**bound, "schema": "dsi.platform-specialist-scoped-request.v2"})
    with pytest.raises(DsiError, match="authority_unavailable"):
        call(args, env=env, cwd="/", command=scoped.COMMAND, value=bound, deadline_ms=30_000)

    node = shutil.which("node")
    assert node is not None, "the typed process test requires the locked Node runtime"
    done = subprocess.run(
        [node, str(PROBE), str(PROGRAM), str(c.home), c.tools_file, pin, c.revision, supported["bundle"], abstained["bundle"],
         str(operator), account, bound["release"], bound["notice"]],
        env={"PATH": os.environ["PATH"], "DSI_SPECIALIST_MEASURE": os.environ.get("DSI_SPECIALIST_MEASURE", "2")},
        timeout=420, capture_output=True, text=True,
    )
    assert done.returncode == 0, done.stderr
    print(done.stdout)
    assert json.loads(done.stdout)["calls"] >= 2

    if os.environ.get("DSI_SPECIALIST_MEASURE"):
        timings, largest = [], 0
        scoped_args = [*args, "--specialist-operator", str(operator)]
        with subprocess.Popen(scoped_args, env=env, cwd="/", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as peer:
            try:
                assert peer.stdin is not None and peer.stdout is not None
                for i in range(31):
                    value = bound
                    request = {"schema": "dsi.process-request.v1", "id": f"request.{i + 1}", "command": scoped.COMMAND,
                               "revision": c.revision, "input": value, "input_digest": digest(value), "deadline_ms": 20_000}
                    start = time.monotonic()
                    peer.stdin.write(canonical(request).encode() + b"\n")
                    peer.stdin.flush()
                    assert select.select([peer.stdout], [], [], 20)[0], "offline peer did not answer"
                    line = peer.stdout.readline()
                    timings.append((time.monotonic() - start) * 1000)
                    answer = json.loads(line)
                    assert answer["error"] is None and answer["input_digest"] == digest(value)
                    assert answer["output"]["projection"]["report"] == bound["projection"]["report"]
                    assert answer["output"]["account"] == bound["account"]
                    largest = max(largest, len(line))
                peer.stdin.close()
                assert peer.wait(timeout=5) == 0
            finally:
                if peer.poll() is None:
                    peer.kill()
        warmth = sorted(timings[1:])
        print(json.dumps({"scope": "account", "warm_calls": len(warmth), "first_ms": timings[0], "p50_ms": statistics.median(warmth),
                          "p95_ms": warmth[28], "max_wire_bytes": largest}))


    saved = operator.read_text()
    broken = json.loads(saved)
    sig = broken["permit"]["signature"]["sig"]
    broken["permit"]["signature"]["sig"] = ("A" if sig[0] != "A" else "B") + sig[1:]
    operator.write_text(canonical(broken))
    with pytest.raises(DsiError, match="not_available"):
        query_scoped(bound)
    operator.write_text(saved)
    expired, _ = _signed_operator(c, req, pin, account=account, name="expired.json", expires_at_ms=c.ch.time)
    with pytest.raises(DsiError, match="not_available"):
        query_scoped(bound, file=expired)

    manifest, = (c.ch.base / "release").rglob("envelope.json")
    original = manifest.read_bytes()
    altered = json.loads(original)
    sig = altered["signature"]["sig"]
    altered["signature"]["sig"] = ("A" if sig[0] != "A" else "B") + sig[1:]
    manifest.chmod(0o600)
    manifest.write_text(canonical(altered))
    with pytest.raises(DsiError, match="not_available"):
        query_scoped(bound)
    manifest.write_bytes(original)

    c.store.apply_notice(c.ch.notice())
    with pytest.raises(DsiError, match="not_available"):
        query_scoped(bound)
    refreshed, updated = _signed_operator(c, req, pin, account=account, name="refreshed.json")
    c.store.activate(**c.ch.release(c.records))
    with pytest.raises(DsiError, match="not_available"):
        query_scoped(updated, file=refreshed)


@pytest.mark.parametrize("version", ["1", "2"])
def test_partial_calculation_withholds_the_amount_and_requires_the_supported_method(repo, tmp_path, monkeypatch, version):
    class PartialClient(Client):
        def calculate(self, question, *, classification):
            response = super().calculate(question, classification=classification)
            receipt = {**response.receipt, "method": {
                **response.receipt["method"], "version": version, "units": "raw token units, parts per million",
            }}
            return replace(response, receipt=receipt, receipt_digest=digest(receipt))

    case = Domain(repo, tmp_path)
    case.prepare()
    case.input["about"] = {}
    row = case.input["calls"][0]
    row["evidence"][0]["digest"] = digest(row["inputs"])
    case.client = PartialClient("partial", "price_stale")
    monkeypatch.setattr(running, "connect", lambda *_args, **_kw: case.client)
    result = case.go(None)
    q = {**GOLDEN["request"], "report": result["bundle"], "revision": case.revision}
    options = dict(clock=lambda: case.ch.time, synthetic_cohort=result["report"]["cohort"]["sha256"], connect=lambda _: case.client)
    if version != "1":
        with pytest.raises(specialist.NotAvailable, match="calculation_units_unknown"):
            specialist.project(q, result["files"], **options)
        assert len(case.client.asked) == 1
    else:
        response = specialist.project(q, result["files"], **options)
        assert (response["status"], response["reason"], response["value"]) == ("abstained", "calculation_incomplete", None)
        assert "amount_out" not in json.dumps(response)


def test_scope_is_verified_again_before_emitting_the_projection(tmp_path, monkeypatch):
    from dsi_intelligence.platform_contract.service import Service

    now = 1769904000000
    q = {**GOLDEN["request"], "report": "c" * 64, "revision": "d" * 40}
    request = {
        "schema": scoped.REQUEST, **{k: SCOPED_GOLDEN[k] for k in ("account", "release", "notice")}, "projection": q,
    }
    states = iter([scoped.Scope("a" * 64, now + 30_000), scoped.Scope("b" * 64, now + 30_000)])
    monkeypatch.setattr(scoped, "authorize", lambda *_args, **_kw: next(states))
    monkeypatch.setattr(specialist, "read_bundle", lambda *_args: {})
    monkeypatch.setattr(specialist, "project", lambda *_args, **_kw: {"expires_at_ms": now + 60_000})
    logs = []
    service = Service(
        {"synthetic-cohort-digest": "a" * 64, "specialist-tools": "fixture", "specialist-operator": "fixture"},
        env={"DSI_HOME": str(tmp_path)}, clock=lambda: now, log=logs.append,
    )
    with pytest.raises(DsiError, match="not_available"):
        service.handle({"command": scoped.COMMAND, "input": request, "revision": q["revision"], "deadline_ms": 1000})
    assert logs == ["platform: not_available (scope_changed_during_replay)\n"]
