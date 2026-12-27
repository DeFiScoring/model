"""Answers like `dsi-authority serve worker` for the cases of test_sessions.py. It proves how this package asks, and nothing about
the authority. mode.txt beside the state selects a wrong answer.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso
from dsi_intelligence.core.wire import serve

PLACES = dict(zip(sys.argv[3::2], sys.argv[4::2], strict=True))
STATE = Path(PLACES["--state"])
MODE = (STATE / "mode.txt").read_text() if (STATE / "mode.txt").exists() else ""


def no(code: str) -> None:
    raise DsiError("refused", code)


def decide(r: Any) -> Any:
    p, s = r["permission"], json.loads((STATE / "sessions.json").read_text()).get(r["session"])
    tool = json.loads(Path(PLACES["--tools"]).read_text()).get("model-gateway")
    if s is None:
        no("session_unknown")
    if [p["actor"]["id"], p["actor"]["role"], p["purpose"], p["task_id"]] != s:
        no("session_mismatch")
    if tool is None:
        no("tool_unpinned")
    if tool != {k: p["tool"][k] for k in ("version", "digest")}:
        no("tool_mismatch")
    if any(i["classification"] not in ("public", "internal") for i in p["inputs"]):
        no("data_class_exceeds_clearance")
    now = time.time() * 1000
    record = {
        "schema": "dsi.decision.v1", "id": "decision.stand-in", "kind": "permission", "subject": {"kind": "permission", "digest": digest(p)}, "outcome": "allow",
        "reason": "allowed", "decided_by": {"id": "capability-broker", "role": "capability-broker", "kind": "tool"}, "policy_digest": "0" * 64,
        "evidence_ids": [], "decided_at": iso(now), "expires_at": p["expires_at"],
    }
    if MODE == "other-subject":
        record["subject"]["digest"] = "1" * 64
    return {"grant": {"grant_id": digest(p), "operation": "model_infer"}, "decision": record, "audit_id": "audit.1"}


def handle(m: Any) -> Any:
    if (STATE / "halted").exists():
        no("halted")
    if MODE == "true":
        return True
    if MODE == "late":
        time.sleep(30)
    return {
        "authorize": lambda v: decide(v["request"]), "redeem": lambda _: {"operation": "model_infer", "audit_id": "audit.2"},
        "check": lambda _: {"active": True}, "settle": lambda _: {"charged": {}, "audit_id": "audit.3"},
    }[m["command"]](m["input"])


serve(sys.stdin.buffer, sys.stdout.buffer, handle)
