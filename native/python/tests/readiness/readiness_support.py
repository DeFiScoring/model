"""Invented summaries. No model and no evaluation is behind any of them.

`synthetic: false` in these files only sets the flag, because otherwise no gate behind it could be tested. Every name says "invented".
Run this file to write the public examples again: python tests/readiness/readiness_support.py
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from dsi_intelligence.core.canonical import digest, sha256
from dsi_intelligence.model_registry.qualification import MAPPING_DIGEST, RECEIPT_V1, RECEIPT_V2
from dsi_intelligence.specialists.profiles.catalog import profile as specialist_profile

Json = dict[str, Any]
FIXTURES = Path(__file__).with_name("fixtures")
AT = "2026-12-27T12:00:00Z"
TASK = "protocol_intelligence"
SPECIALIST_ID = "protocol-intelligence"
SPECIALIST = {"id": SPECIALIST_ID, "version": 1, "digest": specialist_profile(SPECIALIST_ID)["digest"]}
CASES = ("ready", "missing-data", "missing-model", "stale-approval", "changed-corpus")


def d(name: str) -> str:
    return sha256(f"invented {name}")


def scope(**o: Any) -> Json:
    row = {"id": SPECIALIST_ID, "model": "invented-model", "tasks": [TASK], "corpus": "invented-corpus", **o}
    return {"schema": "dsi.readiness-scope.v1", "specialists": [row]}


def corpus(**o: Any) -> Json:
    return {
        "schema": "dsi.corpus-summary.v1", "id": "invented-corpus", "digest": d("corpus"), "synthetic": False, "items": 160, "purpose": "evaluation",
        "rights_checked_at": "2026-12-20T00:00:00Z", "rights_expire_at": "2027-06-01T00:00:00Z", "withdrawn": False, **o,
    }


def _load(at_once: int) -> Json:
    spread = {"n": 6, "p50": 700, "p95": 900}
    return {
        "at_once": at_once, "wanted": 6, "requests": 6, "results": {"ok": 6}, "wall_ms": 4200, "total_ms": spread, "queue_ms": spread, "ttft_ms": spread,
        "decode_ms": spread, "requests_per_second": 1.4, "output_tokens_per_second": 20, "structured": {"asked": 6, "valid": 6, "right": 5}, "cases": 2,
        "cases_with_one_answer": 2,
    }


def trial(**o: Any) -> Json:
    arm = {
        "model_id": "invented-model", "cold_request": {"code": "ok", "total_ms": 1000, "ttft_ms": 300}, "loads": [_load(1), _load(2)],
        "cancellation": {"code": "cancelled", "answered_ms": 5, "backend_free_ms": 40},
    }
    return {
        "schema": "dsi.trial-receipt.v1", "result": "completed", "reasons": [], "synthetic": False, "identity": "verified", "profile": d("profile"),
        "parts": {
            "weights": d("weights"), "adapter": None, "runtime": d("runtime"), "prompt": d("prompt"),
            "specialist": SPECIALIST,
        },
        "registry_digest": d("registry"), "runtime": {"dialect": "llama.cpp", "version": "invented", "build": None}, "prompts_digest": d("prompts"),
        "plan": {"repeats": 3, "at_once": [1, 2], "request_ms": 60000, "total_ms": 600000, "startup_ms": 60000, "budget_bytes": 4000000000},
        "machine": {"os": "Invented", "arch": "x86_64", "python": "3.13", "cpus": 4, "memory_bytes": 16000000000}, "preflight": [{"name": "files", "state": "pass"}],
        "cold_load_ms": 2000,
        "memory": {"reserved_bytes": 3000000000, "after_load_bytes": 2000000000, "peak_bytes": 2500000000, "basis": "resident memory of the process group"},
        "arms": {"control": arm, "candidate": arm},
        "cost": {"currency": None, "total_micros": None, "accepted": 0, "per_accepted_micros": None, "per_accepted_status": "undefined", "missing": []},
        "cleanup": {"server_started": True, "server_gone": True, "prompts_erased": True}, "authority_refusals": [], "qualification": "unqualified",
        "limitations": ["Invented."], "started_at": "2026-12-20T10:00:00Z", "finished_at": "2026-12-20T10:05:00Z", **o,
    }


def _gate(metric: str, of: int, right: int) -> Json:
    rate = right / of
    return {"metric": metric, "status": "pass", "target": 0.8,
            "measured": {"families": of, "families_passed": right, "cases": of, "unobserved": 0, "rate": rate, "ci95": [rate - 0.05, rate]}}


def seal(body: Json) -> Json:
    rest = {k: v for k, v in body.items() if k != "digest"}
    return {**rest, "digest": digest(rest)}


def evaluation(*, schema: str = RECEIPT_V2, **o: Any) -> Json:
    names = ("template", "tokenizer", "quantization", "profile", "tools", "policy")
    body = {
        "schema": schema, "profile": d("profile"), "synthetic": False, "identity": "verified", "result": "completed",
        "capability": "protocol-intelligence", "candidate": d("candidate"),
        "parts": {"weights": d("weights"), "adapter": None, "runtime": d("runtime"), "prompt": d("prompt"), "corpus": d("corpus"), **{n: d(n) for n in names}, "profile": SPECIALIST["digest"]},
        "cohort": {"digest": d("cohort"), "split": "heldout", "cases": 160, "families": 160, "repeats": 2},
        "budget": {"max_calls": 8, "max_tokens": 32000, "max_ms": 60000, "context_tokens": 8192, "max_cost_usd": 0},
        "gates": [_gate("accepted_task", 100, 90), _gate("abstention_recall", 40, 38), _gate("needless_refusal", 100, 95)], "comparisons": [],
        "contamination": "no_overlap_found",
        "use": {"attempts": 320, "accepted_cases": 90, "wall_ms_p50": 800, "wall_ms_p95": 1500, "tokens_per_accepted_case": 900,
                "cost_usd_per_accepted_case": 0.01, "wall_ms_per_accepted_case": 1600},
        "measured_at": "2026-12-21T00:00:00Z", "expires_at": "2027-03-21T00:00:00Z",
        "evidence": {n: d(n) for n in ("plan", "report", "verdict", "run", "criteria")}, "verdict": "go", "open": [], "against": [], "qualified": False, **o,
    }
    if schema == RECEIPT_V1:
        return seal({k: v for k, v in body.items() if k not in ("task_kind", "specialist_role")})
    return seal({
        **body, "linkage": "bound_references", "task_kind": o.get("task_kind", TASK), "specialist_role": o.get("specialist_role", "protocol-specialist"),
        "evaluator_profile": body["parts"].get("profile"), "arm": d("arm"), "arm_kind": "single-model",
        "cohort": {"partition": d("evaluation partition"), **body["cohort"]},
        "evidence": {
            **{k: d(k) for k in ("plan", "report", "verdict", "run", "criteria", "environment", "outcomes", "scan", "corpus_partition", "development",
                                  "conduct_criteria", "identity_proof")},
            "evaluator": "dsi.portfolio-evaluator/2", "judged_at": body["measured_at"] or AT, "reproduction": None, "conduct": d("conduct"), **body["evidence"],
        },
    })


def model(**o: Any) -> Json:
    r = evaluation()
    return {
        "id": "invented-model", "kind": "chat", "profile": d("profile"), "weights": d("weights"), "adapter": None, "runtime": d("runtime"), "prompt": d("prompt"),
        "specialist": SPECIALIST, "synthetic": False, "family": "invented", "dialect": "llama.cpp",
        "admitted_until": "2027-03-01T00:00:00Z",
        "artifact_parts": {k: v for k, v in r["parts"].items() if k not in ("corpus", "policy", "tools")},
        "qualifications": {TASK: {"version": 1, "expires_at": "2027-03-01T00:00:00Z", "scope": {"max_classification": "public", "risk_ceiling": "low"},
                                  "evidence": [digest(r)], "parts": r["parts"], "candidate": r["candidate"], "mapping": MAPPING_DIGEST}},
        "may_run_in_trial": True, "run_refusals": [], "qualified": {TASK: True}, "qualification_refusals": {}, **o,
    }


def status(*models: Json, **o: Any) -> Json:
    return {"schema": "dsi.model-status.v1", "registry_digest": d("registry"), "version": 1, "at": "2026-12-26T00:00:00Z", "models": list(models), **o}


def ready() -> dict[str, Json]:
    return {"scope": scope(), "status": status(model()), "corpus": corpus(), "trial": trial(), "evaluation": evaluation()}


def case(name: str) -> dict[str, Json]:
    x = copy.deepcopy(ready())
    match name:
        case "missing-data":
            del x["corpus"], x["evaluation"]
        case "missing-model":
            x["status"] = status()
        case "stale-approval":
            x["status"]["models"][0]["qualifications"][TASK]["expires_at"] = "2026-12-26T12:00:00Z"
        case "changed-corpus":
            x["corpus"]["digest"] = d("another corpus")
    return x


def raws(xs: Iterable[Any]) -> list[bytes]:
    return [json.dumps(x).encode() for x in xs]


if __name__ == "__main__":
    for c in CASES:
        (FIXTURES / c).mkdir(parents=True, exist_ok=True)
        for k, v in case(c).items():
            (FIXTURES / c / f"{k}.json").write_text(json.dumps(v, indent=1) + "\n", "utf-8")
