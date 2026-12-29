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
from pathlib import Path

import pytest
from approvals.approval_support import now_ms
from conftest import Repo
from domain_tools.world import World, needs_programs
from workflows.test_domain import GAVE, MINUTE, Domain, label_of, says

from dsi_intelligence.core.canonical import canonical, digest, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.wire import call
from dsi_intelligence.platform_contract.contract import SPECIALIST_COMMAND
from dsi_intelligence.specialists.profiles.tools import as_evidence, domain_request
from dsi_intelligence.workflows import bundle
from dsi_intelligence.workflows.domain import check_input

GOLDEN = json.loads(Path(__file__).with_name("specialist-golden.v1.json").read_text())
PROGRAM = Path(sys.executable).with_name("dsi-intelligence")
PROBE = Path(__file__).resolve().parents[3] / "typescript/test/specialist-probe.ts"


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

    files = supported["files"]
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
    private = [{**evidence[0], "gives": "source", "evidence": {**item["evidence"], "classification": "restricted"}}]
    for change in (
        {"calculation.ndjson": new_values, "evidence.json": bundle.as_bytes(evidence), "report.json": bundle.as_bytes(rehashed)},
        {"evidence.json": bundle.as_bytes(private), "report.json": bundle.as_bytes({**r, "evidence_digest": digest(private)})},
        {"cohort.json": files["cohort.json"] + b"\n"},
        {"report.json": bundle.as_bytes({**r, "qualification": {**r["qualification"], "data": "observed"}})},
        {"calculation.ndjson": files["calculation.ndjson"].replace(b"raw token units", b"whole tokens")},
        {"evidence.json": bundle.as_bytes([{"gives": "source"}])},
    ):
        with pytest.raises(DsiError, match="not_available"):
            query(report=bundle.save(root, {**files, **change}))

    node = shutil.which("node")
    assert node is not None, "the typed process test requires the locked Node runtime"
    done = subprocess.run(
        [node, str(PROBE), str(PROGRAM), str(c.home), c.tools_file, pin, c.revision, supported["bundle"], abstained["bundle"]],
        env={"PATH": os.environ["PATH"], "DSI_SPECIALIST_MEASURE": os.environ.get("DSI_SPECIALIST_MEASURE", "2")},
        timeout=420, capture_output=True, text=True,
    )
    assert done.returncode == 0, done.stderr
    print(done.stdout)
    assert json.loads(done.stdout)["calls"] >= 2

    if os.environ.get("DSI_SPECIALIST_MEASURE"):
        timings, largest = [], 0
        with subprocess.Popen(args, env=env, cwd="/", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as peer:
            try:
                assert peer.stdin is not None and peer.stdout is not None
                for i in range(31):
                    value = {**req, "report": supported["bundle"] if i % 2 == 0 else abstained["bundle"]}
                    request = {"schema": "dsi.process-request.v1", "id": f"request.{i + 1}", "command": SPECIALIST_COMMAND,
                               "revision": c.revision, "input": value, "input_digest": digest(value), "deadline_ms": 20_000}
                    start = time.monotonic()
                    peer.stdin.write(canonical(request).encode() + b"\n")
                    peer.stdin.flush()
                    assert select.select([peer.stdout], [], [], 20)[0], "offline peer did not answer"
                    line = peer.stdout.readline()
                    timings.append((time.monotonic() - start) * 1000)
                    answer = json.loads(line)
                    assert answer["error"] is None and answer["input_digest"] == digest(value)
                    assert answer["output"]["report"] == value["report"]
                    largest = max(largest, len(line))
                peer.stdin.close()
                assert peer.wait(timeout=5) == 0
            finally:
                if peer.poll() is None:
                    peer.kill()
        warmth = sorted(timings[1:])
        print(json.dumps({"warm_calls": len(warmth), "first_ms": timings[0], "p50_ms": statistics.median(warmth),
                          "p95_ms": warmth[28], "max_wire_bytes": largest}))
