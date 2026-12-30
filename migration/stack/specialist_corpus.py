"""Reproduce the installed corpus and readiness stages without starting inference."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.datasets.facts import FACTS_SCHEMA, SCOPE
from dsi_intelligence.datasets.use import use_subject
from research import USE, Channel, admitted, at

DATASET = "specialist-evaluation"
PURPOSE = "evaluation"


def write(path: Path, document: dict[str, Any]) -> str:
    path.write_text(json.dumps(document) + "\n", encoding="utf-8")
    return str(path)


def command(program: Path, work: Path, *words: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(program), *words],
        cwd=work,
        env={"PATH": "/usr/bin:/bin", "HOME": str(work), "DSI_HOME": str(work / "private"), "LANG": "C.UTF-8"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def reply(result: subprocess.CompletedProcess[str], stage: str) -> dict[str, Any]:
    if result.returncode:
        raise ValueError(f"{stage}_failed")
    document: dict[str, Any] = json.loads(result.stdout)
    return document


def prepare(program: Path, work: Path, channel: Channel) -> str:
    view = channel.store.view(use="indexing", purpose=PURPOSE, audience=USE["audience"])
    knowledge = json.loads((work / "channel/knowledge.json").read_bytes())
    for field in USE:
        del knowledge[field]
    facts = [
        {
            "schema": FACTS_SCHEMA,
            "record_id": passage["id"],
            "passage_digest": passage["digest"],
            "event_at": None,
            "published_at": None,
            "known_at": at(-48),
            "fetched_at": at(-47),
            "unknown": {"event_at": "no event", "published_at": "not stated"},
            "role": "protocol",
            "entity": None,
            "scope": dict.fromkeys(SCOPE),
            "correction_of": None,
            "group": None,
        }
        for passage in view["passages"]
    ]
    common = {"purpose": PURPOSE, "knowledge": knowledge, "exclusion": {"version": "none"}, "facts": facts}
    request = write(work / "dataset-build.json", {**common, "name": DATASET, "audience": USE["audience"], "as_of": at(0)})
    built = reply(command(program, work, "datasets", "build", request), "dataset_build")
    manifest = work / "private/research/datasets" / f"{DATASET}-v1.manifest.json"
    subject = use_subject(json.loads(manifest.read_bytes()))
    if subject["manifest_digest"] != built["manifest_digest"] or subject["items"] != 1:
        raise ValueError("unexpected_dataset_identity")
    decision: dict[str, Any] = {
        "schema": "dsi.decision.v1",
        "id": "decision.synthetic-dataset",
        "kind": "human-approval",
        "subject": {"kind": "evidence", "digest": digest(subject)},
        "outcome": "allow",
        "reason": "reviewed",
        "decided_by": {"id": "actor.reviewer", "role": "human-owner", "kind": "human"},
        "policy_digest": None,
        "evidence_ids": [],
        "decided_at": at(0),
        "expires_at": at(1),
    }
    return write(work / "dataset-summary.json", {**common, "manifest": str(manifest), "decision": decision, "built_by": "actor.builder"})


def observe(program: Path, work: Path, request: str, *, profile: str, task: str) -> tuple[dict[str, Any], dict[str, Any]]:
    summary = reply(command(program, work, "datasets", "summary", request, "--simulated"), "corpus_summary")
    if summary["synthetic"] is not True or summary["authority"] != "simulated":
        raise ValueError("expected_simulated_corpus")
    catalogue = write(
        work / "empty-catalogue.json",
        {
            "schema": "dsi.model-catalogue.v1",
            "version": 1,
            **{key: [] for key in ("weights", "adapters", "runtimes", "prompts", "profiles", "admissions", "qualifications", "withdrawn")},
        },
    )
    places = write(work / "model-places.json", {"schema": "dsi.model-places.v1", "roots": {}})
    status = reply(
        command(program, work, "models", "status", "--catalogue", catalogue, "--places", places, "--verify", "--at", summary["rights_checked_at"]),
        "registry_status",
    )
    scope = write(
        work / "readiness-scope.json",
        {
            "schema": "dsi.readiness-scope.v1",
            "specialists": [
                {"id": profile, "model": "unregistered-synthetic", "tasks": [task], "corpus": summary["id"]},
            ],
        },
    )
    ready = reply(
        command(
            program,
            work,
            "readiness",
            "report",
            scope,
            write(work / "model-status.json", status),
            write(work / "corpus-summary.json", summary),
            "--at",
            summary["rights_checked_at"],
        ),
        "readiness",
    )
    (row,) = ready["specialists"]
    corpus = next(g for g in row["gates"] if g["gate"] == "corpus")
    if row["next"]["reason"] != "model_not_registered" or corpus["state"] != "synthetic_only" or row["corpus"]["digest"] != summary["digest"]:
        raise ValueError("unexpected_readiness_result")
    return summary, ready


def withdrawn(program: Path, work: Path, request: str, *, restored: bool = False) -> dict[str, Any]:
    result = command(program, work, "datasets", "summary", request, "--simulated")
    reason = "stale_revocation_state" if restored else "corpus_not_current"
    if result.returncode != 3 or result.stdout or not result.stderr.startswith(f"refused: {reason}"):
        raise ValueError("withdrawn_corpus_not_refused")
    ready = reply(
        command(program, work, "readiness", "report", str(work / "readiness-scope.json"), str(work / "model-status.json")),
        "readiness_after_withdrawal",
    )
    (row,) = ready["specialists"]
    corpus = next(g for g in row["gates"] if g["gate"] == "corpus")
    if corpus["reason"] != "no_corpus_summary" or row["corpus"] is not None:
        raise ValueError("readiness_reused_withdrawn_corpus")
    return {"state": "refused", "reason": reason, "exit": result.returncode, "corpus_gate": corpus, "report": ready["digest"]}


def main() -> None:
    from specialist import CALC, PROFILE, SOURCE_NOTE, installed

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--prefix", type=Path, required=True)
    p.add_argument("--commit", required=True)
    args = p.parse_args()
    dsi, build = installed(args.prefix.resolve(), args.commit)
    program = dsi.parent.parent / "libexec/dsi/dsi-intelligence"
    with tempfile.TemporaryDirectory(prefix="dsi-corpus-") as directory:
        work = Path(directory)
        place = work / "channel"
        place.mkdir(mode=0o700)
        channel = Channel(place)
        channel.notice({})
        channel.release(admitted(place, "public", [SOURCE_NOTE], purposes=("engineering", PURPOSE)))
        channel.close()
        request = prepare(program, work, channel)
        _, ready = observe(program, work, request, profile=PROFILE, task="liquidity_liquidation")
        previous = work / "previous"
        shutil.copytree(place / "release", previous)
        channel.notice({"records": [{"record_id": r, "reason_code": "incorrect"} for r in channel.records]})
        denied = withdrawn(program, work, request)
        shutil.rmtree(place / "release")
        shutil.copytree(previous, place / "release")
        reinstated = withdrawn(program, work, request, restored=True)
    print(
        json.dumps(
            {
                "build": build,
                "readiness": ready,
                "withdrawn": denied,
                "restored": reinstated,
                "calculation": {"method": CALC, "state": "not_run"},
                "inference": "not_run",
                "qualification": "blocked",
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
