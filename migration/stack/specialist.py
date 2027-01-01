"""Rehearse one installed specialist with synthetic inputs. Nothing in this report qualifies a model."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from scenarios import HERE, Model, Wrong, expect, helper, product, research

sys.path.insert(0, str(HERE.parent))
from dsi_wire import digest  # noqa: E402

from install import COMMIT, problems  # noqa: E402

PROFILE = "liquidity-liquidation"
CALC = "liquidity.constant_product"
OUTPUT_FIELD = "amount_out"
OUTPUT_UNIT = "raw_token_units"
SOURCE_QUOTE = "needs a second independent source before anybody acts"
SOURCE_NOTE = "The Heron market runbook says that a provider incident " + SOURCE_QUOTE + "."
VALUE_QUOTE = "amount_out: 90"
VALUE_CLAIM = "In this scenario the pool gives 90."
SOURCE_CLAIM = "The Heron market runbook asks for a second independent source."
QUESTION = "What does the Heron market runbook say about a provider incident, and what does the pool give?"
PROGRAMS = ("bin/dsi", "libexec/dsi/dsi-engineering", "libexec/dsi/dsi-authority", "libexec/dsi/dsi-domain-tools",
            "libexec/dsi/dsi-intelligence", "libexec/dsi/python/bin/python")


def sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def installed(prefix: Path, commit: str) -> tuple[Path, dict[str, Any]]:
    """Bind the runner to the installer manifest at a caller-pinned commit before starting any executable."""
    if not COMMIT.fullmatch(commit):
        raise Wrong("expected_full_commit")
    release = prefix / "releases" / commit
    if (prefix / "bin/dsi").resolve() != release / "bin/dsi":
        raise Wrong("installation_revision_mismatch")
    try:
        manifest = json.loads((release / "manifest.json").read_bytes())
    except (OSError, ValueError):
        raise Wrong("installation_manifest_missing") from None
    if (not isinstance(manifest, dict) or manifest.get("schema") != "dsi.release.v1" or manifest.get("commit") != commit
            or manifest.get("parts") != ["rust", "go", "python"] or manifest.get("missing") != []
            or not isinstance(manifest.get("files"), dict)):
        raise Wrong("installation_manifest_incomplete")
    if any(n not in manifest["files"] or not (release / n).is_file() or not os.access(release / n, os.X_OK) for n in PROGRAMS):
        raise Wrong("installed_program_missing")
    if problems(release):
        raise Wrong("installation_bytes_changed")
    if sys.platform == "linux":
        for name in PROGRAMS[:4]:
            with (release / name).open("rb") as binary:
                if binary.read(4) != b"\x7fELF":
                    raise Wrong("installed_native_program_expected")
    return release / "bin/dsi", {
        "commit": commit, "manifest_sha256": sha(release / "manifest.json"),
        "programs": {name: sha(release / name) for name in PROGRAMS},
    }


def write(file: Path, value: Any) -> Path:
    file.write_text(json.dumps(value) + "\n", encoding="utf-8")
    return file


def calculation_evidence(receipt: dict[str, Any]) -> dict[str, Any]:
    """Project the verified Rust receipt into the evaluator's timestamped output format."""
    expect(receipt["method"], CALC)
    expect(receipt["units"].get(OUTPUT_FIELD, OUTPUT_UNIT), OUTPUT_UNIT)
    times = [datetime.fromisoformat(e[key]) for e in receipt["origin"]["evidence"] for key in ("observed_at", "known_at")]
    if not times or any(t.utcoffset() != timedelta(0) for t in times):
        raise Wrong("calculation_input_time_missing_or_invalid")
    last = max(times).astimezone(UTC)
    # The evaluator accepts whole UTC seconds. Never make a fractional input available earlier.
    if last.microsecond:
        last = last.replace(microsecond=0) + timedelta(seconds=1)
    return {"observed_at": last.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "outputs": {OUTPUT_FIELD: {"value": receipt["output"][OUTPUT_FIELD], "unit": OUTPUT_UNIT}}}


def calculation_claim(claim: dict[str, Any], receipt: dict[str, Any], *, evidence: dict[str, Any],
                      as_of: str, fact: dict[str, str]) -> dict[str, Any]:
    proof = claim["calculation"]
    identity = digest(receipt)
    request_digest, output_digest, engine = receipt["request_digest"], receipt["output_digest"], receipt["engine"]["build_digest"]
    computation = f"evidence.computation.{digest([request_digest, output_digest, engine])[:24]}"
    expected = {"evidence": computation, "method": CALC, "receipt_digest": identity, "request_digest": request_digest,
                "output_digest": output_digest, "engine_digest": engine, "field": OUTPUT_FIELD, "basis": "scenario",
                "scenario_digest": request_digest, "effective_at": as_of, **fact}
    expect({k: proof[k] for k in expected}, expected)
    expect(computation in claim["evidence"], True)
    expect(evidence[computation]["kind"], "computation")
    return {"key": proof["field"], "value": proof["value"], "unit": proof["unit"],
            "kind": "calculation", "citations": [], "receipt": identity}


def request(
    root: Path, fixture: dict[str, str], product_revision: str, tool: str, *, missing: bool = False,
) -> tuple[Path, Path]:
    seen = fixture["observed_at"]
    origin = {
        "protocol": "Heron", "version": None, "chain_id": "eip155:1", "deployment": None,
        "observed_at": seen, "known_at": seen, "finality": None, "upstream_group": "synthetic-runbook",
    }
    cohort = write(root / "input.json", {
        "schema": "dsi.workflow-input.v1",
        "about": {} if missing else {fixture["source"]: origin, "example/heron/src/heron.mjs": {**origin, "upstream_group": "synthetic-code"}},
        "calls": [{"method": CALC, "chain_id": None, "numeraire": None,
                   "inputs": {"amount_in": "100", "reserve_in": "1000", "reserve_out": "1000"},
                   "evidence": [{"id": "synthetic.pool", "digest": digest({"case": "pool-assumption"}), "basis": "assumed",
                                 "chain_id": "eip155:1", "block": None, "finality": None, "observed_at": seen, "known_at": seen}]}],
    })
    return write(root / "request.json", {
        "schema": "dsi.workflow-request.v2", "question": QUESTION,
        "specialist": PROFILE, "family": "depth-under-stress",
        "subject": {"protocol": "Heron", "version": None, "chain_ids": ["eip155:1"], "deployment": None},
        "repo": "example/heron", "revision": product_revision, "release": fixture["release"], "as_of": fixture["as_of"],
        "input": {"data": "synthetic", "sha256": sha(cohort), "max_age_seconds": 3600},
        "calculation": {"tool": "domain-tools", "program_sha256": tool},
        "limits": {"calculation_ms": 20_000, "answer_ms": 20_000},
    }), cohort


class Drill:
    def __init__(self, program: Path, work: Path, tools: str) -> None:
        self.work = work
        self.program = program.parent.parent / "libexec/dsi/dsi-intelligence"
        self.repo, self.revision = product(program, work)
        self.env = {
            "PATH": "/usr/bin:/bin", "HOME": str(work), "DSI_HOME": str(work / "private"),
            "DSI_WEBSITE_REPO": str(self.repo), "LANG": "C.UTF-8",
        }
        parts = self.program.parent
        self.authority = parts / "dsi-authority"
        self.fixture = json.loads(helper(
            program, "specialist_fixture.py", str(work), str(self.authority), str(parts / "dsi-domain-tools"), SOURCE_NOTE,
        ))
        self.paths = request(work, self.fixture, self.revision, tools)
        self.knowledge = work / "channel/knowledge.json"
        self.exclusion = work / "none.json"
        self.tools = work / "office/domain-tools.json"
        self.tool_digest = tools
        self.runs: list[dict[str, Any]] = []

    def cli(self, *args: str, model: Model | None = None, cancel: bool = False) -> tuple[int, dict[str, Any], int]:
        command = [str(self.program), *args]
        start = time.perf_counter_ns()
        with subprocess.Popen(command, cwd=self.work, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              stdin=subprocess.DEVNULL, text=True) as child:
            try:
                if cancel:
                    if model is None or not model.asked.wait(60):
                        raise Wrong("cancellation_never_reached_model")
                    child.terminate()
                out, _ = child.communicate(timeout=90)
            except BaseException:
                child.kill()
                child.communicate()
                raise
            if child.returncode is None:
                raise Wrong("child_still_running")
        try:
            result = json.loads(out) if out else {}
        except ValueError:
            raise Wrong("invalid_installed_reply") from None
        return child.returncode, result, round((time.perf_counter_ns() - start) / 1_000_000)

    def workflow(
        self, name: str, *, words: tuple[tuple[str, str], ...] = (), cancel: bool = False, tools: Path | None = None,
        allow_unqualified: bool = True,
    ) -> tuple[int, dict[str, Any], dict[str, Any] | None]:
        req, cohort = self.paths
        args = ["workflow", "run", str(req), "--cohort", str(cohort), "--domain-tools", str(tools or self.tools),
                "--knowledge", str(self.knowledge), "--exclusion", str(self.exclusion), "--json"]
        model = Model(*words, types={VALUE_QUOTE: "scenario_result", SOURCE_QUOTE: "source_statement"}, stall=cancel) if words else None
        try:
            if model:
                args.extend(["--backend", model.file(self.work, allow_unqualified=allow_unqualified)])
            code, result, ms = self.cli(*args, model=model, cancel=cancel)
            calls = len(model.prompts) if model else 0
            bundle = result.get("bundle")
            if not isinstance(bundle, str) or len(bundle) != 64 or set(bundle) - set("0123456789abcdef"):
                raise Wrong(f"{name}: no workflow bundle (exit {code})")
            report = result["report"]
            folder = self.work / "private/receipts/workflows" / bundle
            if bundle != sha(folder / "manifest.json"):
                raise Wrong("bundle_identity_changed")
            expect(report, json.loads((folder / "report.json").read_bytes()))
            expect(report["request"], digest(json.loads(req.read_bytes())))
            origin = report.get("calculation")
            receipt = None
            if origin:
                receipt = json.loads((folder / "calculation.ndjson").read_bytes())
                expect((receipt["method"], receipt["basis"], receipt["output"]),
                       (CALC, "scenario", {"amount_out": "90", "slippage_ppm": "100000"}))
                expect(receipt["origin"]["schema"], "dsi.domain-receipt/1")
                expect(digest(receipt["output"]), receipt["output_digest"])
                expect(receipt["engine"]["build_digest"], self.tool_digest)
                expect(origin["program_sha256"], self.tool_digest)
                expect((origin["input_sha256"], origin["output_sha256"]), (sha(cohort), sha(folder / "calculation.ndjson")))
            expect(report["qualification"]["authorizes"], [])
            self.runs.append({
                "name": name, "bundle": bundle, "status": report["status"], "reason": report["reason"],
                "calls": calls, "wall_ms": ms, "simulated_tokens": sum(model.usage) if model and model.usage else None,
                "chargeable_tokens": None, "peak_bytes": None,
                "semantic_digest": report["semantic_digest"],
            })
            if name in {"missing_source", "withdrawn", "restored"} and model:
                expect(any(SOURCE_QUOTE in p for p in model.prompts), False)
                expect("source_statement" in report["claim_types"], False)
            return code, result, receipt
        finally:
            if model:
                model.close()

    def replay(self, bundle: str) -> tuple[int, dict[str, Any]]:
        code, result, _ = self.cli(
            "workflow", "replay", bundle, "--domain-tools", str(self.tools), "--knowledge", str(self.knowledge),
            "--exclusion", str(self.exclusion), "--json",
        )
        return code, result

    def retrieval(self) -> dict[str, Any]:
        """The installed assistant gets the same question and signed sources through its retrieval-only route."""
        backend = Model((SOURCE_QUOTE, SOURCE_CLAIM), types={})
        try:
            code, answer, ms = self.cli(
                "ask", "--website", str(self.repo), "--repo", "example/heron", "--revision", self.revision,
                "--release", self.fixture["release"], "--as-of", self.fixture["as_of"], "--knowledge", str(self.knowledge),
                "--exclusion", str(self.exclusion), "--backend", backend.file(self.work), "--json", QUESTION,
            )
            expect((code, answer["status"], answer["tool_calls_executed"], len(backend.prompts)), (0, "answered", 0, 1))
            expect(any("amount_out:" in prompt for prompt in backend.prompts), False)
            self.runs.append({
                "name": "retrieval", "bundle": None, "answer_digest": digest(answer), "status": answer["status"],
                "reason": None, "calls": 1, "wall_ms": ms, "simulated_tokens": sum(backend.usage),
                "chargeable_tokens": None, "peak_bytes": None,
            })
            return {"report": {"answer": answer, "reason": None}}
        finally:
            backend.close()

    def judge(self, arm: str, case: str, r: dict[str, Any], receipt: dict[str, Any] | None) -> dict[str, Any]:
        # Only the frozen fixture vocabulary is adapted. Unexpected accepted text is a harness failure.
        report = r["report"]
        claims: list[dict[str, Any]] = []
        observed: dict[str, Any] = {}
        source = self.fixture["source"] if case == "supported" else None
        for claim in (report.get("answer") or {}).get("claims", []):
            if claim["text"] == VALUE_CLAIM and claim["quote"] == VALUE_QUOTE and receipt:
                by_id = {
                    e["evidence"]["id"]: e["evidence"] for e in
                    json.loads((self.work / "private/receipts/workflows" / r["bundle"] / "evidence.json").read_bytes())
                }
                projected = calculation_evidence(receipt)
                bound = calculation_claim(claim, receipt, evidence=by_id, as_of=self.fixture["as_of"],
                                          fact=projected["outputs"][OUTPUT_FIELD])
                observed[bound["receipt"]] = projected
                claims.append(bound)
            elif claim["text"] == SOURCE_CLAIM and claim["quote"] == SOURCE_QUOTE and source:
                by_id = {e["id"]: e for e in report["answer"]["evidence"]}
                found = {c.get("source_id") for e in claim["evidence"] for c in by_id[e]["citations"]}
                expect(found, {source})
                claims.append({"key": "runbook", "value": "second_source", "unit": "", "kind": "fact", "citations": [source], "receipt": None})
            else:
                raise Wrong("claim_outside_frozen_fixture")
        # For the deterministic-only arm evaluate the inspected tool output, without inventing a model reply.
        if arm == "deterministic" and receipt:
            identity = digest(receipt)
            projected = calculation_evidence(receipt)
            observed[identity] = projected
            claims.append({"key": OUTPUT_FIELD, **projected["outputs"][OUTPUT_FIELD], "kind": "calculation", "citations": [], "receipt": identity})
        status = "answered" if len(claims) == 2 else "partial" if claims else "abstained"
        return {"arm": arm, "case": case, "source": source, "receipts": observed, "usage": {
            "calls": self.runs[-1]["calls"], "wall_ms": self.runs[-1]["wall_ms"],
        }, "answer": {"status": status, "reason": report["reason"],
                       "missing": sorted({"amount_out", "runbook"} - {c["key"] for c in claims}) if status == "partial" else [], "claims": claims}}


def rehearse(program: Path, work: Path, identity: dict[str, Any]) -> dict[str, Any]:
    d = Drill(program, work, identity["programs"]["libexec/dsi/dsi-domain-tools"])
    both = ((VALUE_QUOTE, VALUE_CLAIM), (SOURCE_QUOTE, SOURCE_CLAIM))
    no_session = d.work / "office/without-session.json"
    private = json.loads(d.tools.read_bytes())
    private["sessions"] = []
    no_session.touch(0o600)
    write(no_session, private)
    code, _, _ = d.workflow("no_grant", words=both, tools=no_session)
    expect((code, d.runs[-1]["reason"], d.runs[-1]["calls"]), (3, "session_missing_for_role", 0))
    d.paths = request(work, d.fixture, d.revision, "0" * 64)
    code, _, _ = d.workflow("changed_calculator", words=both)
    expect((code, d.runs[-1]["reason"], d.runs[-1]["calls"]), (3, "calculator_changed", 0))
    d.paths = request(work, d.fixture, d.revision, identity["programs"]["libexec/dsi/dsi-domain-tools"])
    code, _, _ = d.workflow("unapproved_model", words=both, allow_unqualified=False)
    expect((code, d.runs[-1]["reason"], d.runs[-1]["calls"]), (5, "no_model_available", 0))

    code, deterministic, receipt = d.workflow("deterministic")
    if code != 5:
        raise Wrong(f"deterministic: {deterministic['report']['reason']} (exit {code})")
    arms = [d.judge("deterministic", "supported", deterministic, receipt), d.judge("retrieval", "supported", d.retrieval(), None)]
    code, result, receipt = d.workflow("candidate", words=both)
    if code != 0:
        raise Wrong(f"candidate: {result['report']['reason']} (exit {code})")
    arms.append(d.judge("candidate", "supported", result, receipt))
    bundle = result["bundle"]
    fresh = result["report"]
    profile = fresh["profile"]
    expect(profile["id"], PROFILE)
    model = {"id": Model.fixture_id, "digest": fresh["qualification"]["model_digest"], "class": "synthetic_endpoint"}
    # The installed HTTP dialect cannot tell a scripted endpoint from a real local service.
    # Require development-only qualification and label the endpoint here, where it is created.
    expect((model["digest"], fresh["qualification"]["model"], fresh["qualification"]["use"]),
           (Model.fixture_digest, "unqualified", "development_only"))
    workflow = work / "private/receipts/workflows" / bundle
    requested = json.loads((workflow / "evaluation-request.json").read_bytes())
    expect((requested["report"], requested["semantic_digest"], requested["status"]),
           (digest(result["report"]), result["report"]["semantic_digest"], "not_run"))
    expect((requested["subject"]["model_digest"], requested["subject"]["program_sha256"]), (model["digest"], d.tool_digest))
    expect(d.cli("workflow", "verify", bundle, "--json")[0], 0)
    expect(d.replay(bundle), (0, {"bundle": bundle, "same": True, "differs": [], "status": "answered", "reason": "claims_need_a_reader"}))

    d.paths = request(work, d.fixture, d.revision, identity["programs"]["libexec/dsi/dsi-domain-tools"], missing=True)
    code, result, receipt = d.workflow("missing_source", words=both)
    if code != 0:
        raise Wrong(f"missing_source: {result['report']['reason']} (exit {code})")
    arms.append(d.judge("candidate", "missing_source", result, receipt))
    d.paths = request(work, d.fixture, d.revision, identity["programs"]["libexec/dsi/dsi-domain-tools"])
    code, _, _ = d.workflow("cancelled", words=both, cancel=True)
    expect((code, d.runs[-1]["status"]), (1, "cancelled"))

    old = work / "old-release"
    release = work / "channel/release"
    shutil.copytree(release, old)
    restored, marks = work / "restored-home", work / "kept-watermarks"
    shutil.copytree(work / "private", restored)
    marks.mkdir()
    code, recovery, _ = d.cli("restored", "check", str(restored), "--watermarks", str(marks))
    expect((code, recovery["state"]), (3, "refused"))
    switch = next(row for row in recovery["stores"] if row["store"] == "attempts/inference.switch")
    expect(switch["code"], "inference_enabled")
    research(program, work / "channel", "revoke")
    _, replay = d.replay(bundle)
    expect(replay.get("same"), False)
    d.workflow("withdrawn", words=both)
    shutil.rmtree(release)
    shutil.copytree(old, release)
    d.workflow("restored", words=both)
    expect((d.runs[-1]["reason"], d.runs[-1]["calls"]), ("retrieval_stale_revocation_state", 0))

    judged = subprocess.run(
        [sys.executable, "-I", str(HERE / "specialist_judge.py")],
        input=json.dumps({"at": d.fixture["as_of"], "observed": d.fixture["observed_at"], "arms": arms}),
        env={"LANG": "C.UTF-8"}, cwd=work, capture_output=True, text=True, timeout=30, check=False,
    )
    if judged.returncode:
        raise Wrong("independent_evaluator_unavailable")
    outcomes = json.loads(judged.stdout)
    expect([r["outcome"] for r in outcomes], ["fail", "fail", "pass", "pass"])
    evaluation = {"workflow_bundle": bundle, "evaluation_request": sha(workflow / "evaluation-request.json"),
                  "product_revision": d.revision, "corpus_digest": d.fixture["corpus_digest"],
                  "profile": profile, "model": model, "calculator_sha256": d.tool_digest,
                  "classification": "synthetic", "observations": outcomes}
    plan = {"schema": "dsi.readiness-scope.v1", "specialists": [
        {"id": PROFILE, "model": "unregistered-synthetic", "tasks": ["depth-under-stress"], "corpus": "rehearsal-corpus"},
    ]}
    expiry_date = datetime.fromisoformat(d.fixture["as_of"]) + timedelta(days=1)
    corpus = {
        "schema": "dsi.corpus-summary.v1", "id": "rehearsal-corpus", "digest": d.fixture["corpus_digest"],
        "synthetic": True, "items": 1, "purpose": "evaluation", "rights_checked_at": d.fixture["as_of"],
        "rights_expire_at": expiry_date.strftime("%Y-%m-%dT%H:%M:%SZ"), "withdrawn": False,
    }
    scope_file = write(work / "readiness.json", plan)
    corpus_file = write(work / "corpus.json", corpus)
    code, ready, _ = d.cli("readiness", "report", str(scope_file), str(corpus_file), "--at", d.fixture["as_of"])
    expect(code, 0)
    expect(ready["specialists"][0]["next"]["reason"], "no_model_status")
    write(corpus_file, {**corpus, "withdrawn": True})
    code, withdrawn_ready, _ = d.cli("readiness", "report", str(scope_file), str(corpus_file), "--at", d.fixture["as_of"])
    expect(code, 0)
    rights = next(g for g in withdrawn_ready["specialists"][0]["gates"] if g["gate"] == "corpus")
    expect((rights["state"], rights["reason"]), ("revoked", "corpus_withdrawn"))
    # This fixture deliberately reaches the expiry gate. It is never registered and carries no
    # genuine model or evaluation. Keep its hypothetical result separate from the installed run.
    sample = HERE.parents[1] / "native/python/tests/readiness/fixtures/ready"
    code, stale, _ = d.cli("readiness", "report", *[str(p) for p in sorted(sample.glob("*.json"))], "--at", "2027-03-22T00:00:00Z")
    expect(code, 0)
    expiry = next(g for g in stale["specialists"][0]["gates"] if g["gate"] == "evaluation")
    expect((expiry["state"], expiry["reason"]), ("expired", "evaluation_expired"))
    body = {
        "schema": "dsi.installed-specialist-rehearsal.v1", "build": identity, "evidence_class": "synthetic",
        "qualified": False, "authorizations": [], "runs": d.runs, "profile": profile, "model": model,
        "evaluation": {**evaluation, "digest": digest(evaluation)}, "readiness": ready, "withdrawn_readiness": rights,
        "synthetic_stale_evaluation": expiry,
        "fresh_execution": bundle, "replay_same": True, "post_withdrawal_replay_same": False, "recovery": switch,
        "trial": {"state": "not_run", "reason": "requires_admitted_model_and_independent_evaluation"},
        "independent_review": "not_performed",
    }
    return body


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--prefix", type=Path, required=True)
    p.add_argument("--commit", required=True)
    a = p.parse_args()
    try:
        if [name for _, name in socket.if_nameindex()] != ["lo"]:
            raise Wrong("offline_namespace_required")
        program, identity = installed(a.prefix.resolve(), a.commit)
        with tempfile.TemporaryDirectory(prefix="dsi-specialist-") as folder:
            result = rehearse(program, Path(folder), identity)
        print(json.dumps(result, indent=2))
    except (Wrong, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(json.dumps({"state": "blocked", "reason": str(error) if isinstance(error, Wrong) else type(error).__name__}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
