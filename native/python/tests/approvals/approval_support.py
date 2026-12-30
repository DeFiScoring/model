"""Two authorities behind one set of tests: the real Rust program, and a small stand-in for machines without it.

The keys are made per run and approve nothing outside the test. The stand-in proves how this package asks, and nothing about the
authority. DSI_AUTHORITY_BIN names the built `dsi-authority`. Without it the Rust half is skipped, and a skipped test is not a pass.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from dsi_intelligence.approvals.service import AuthorityService, connect
from dsi_intelligence.core.canonical import canonical, digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso

Json = dict[str, Any]
BIN = os.environ.get("DSI_AUTHORITY_BIN")
TYPE = "application/vnd.dsi.authorization.v1+json"
BOUND = ("operation", "audience", "purpose", "actor", "task_id", "repo", "revision", "input_digest", "patch_digest")
CODES = {
    "operation": "wrong_operation", "audience": "wrong_audience", "purpose": "wrong_purpose", "actor": "wrong_actor", "task_id": "wrong_task",
    "repo": "wrong_repository", "revision": "revision_changed", "input_digest": "input_changed", "patch_digest": "patch_changed",
}
# The operations of the Rust policy: name -> (audience, kinds of subject that this package uses).
MINE = {"rights_grant": "knowledge", "knowledge_admit": "knowledge", "experience_admit": "memory", "gap_close": "research", "hosted_send": "hosted"}
CONTEXT = {
    "purpose": "delivery", "actor": "host-1", "task_id": "task.one", "issue": 47, "repo": "synthetic-owner/synthetic-repo", "revision": "a" * 40,
}


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def person(identity: str, kind: str, role: str) -> Json:
    return {"identity": identity, "kind": kind, "roles": [role], "status": "active"}


def trust_policy(public: str, *, max_run_ms: int = 60_000) -> Json:
    """Only test identities. The program accepts no other environment."""
    key = {"keyid": "key-people", "public_key": public, "not_before": "2026-01-01T00:00:00Z", "not_after": "2099-01-01T00:00:00Z", "status": "active"}
    return {
        "schema": "dsi.trust-policy.v1", "epoch": 1, "environment": "test",
        "principals": {
            "owner-1": person("owner-1", "human", "human-owner"), "owner-2": person("owner-2", "human", "human-owner"),
            "model-writer": person("model-w", "model", "python-ml-engineer"), "host-1": person("host-1", "tool", "lead-orchestrator"),
        },
        "issuers": {"issuer-people": {"principals": ["owner-1", "owner-2"], "audiences": ["hosted", "knowledge", "memory", "research"], "keys": [key]}},
        "operations": {o: {"reviewer_roles": ["human-owner"], "purposes": ["delivery"], "max_age_ms": 3_600_000, "max_run_ms": max_run_ms} for o in MINE},
    }


class World:
    """One authority with one signing key. approve() is the person who signs."""

    service: AuthorityService
    policy_digest: str

    def __init__(self, root: Path, *, max_run_ms: int = 60_000) -> None:
        self.root, self.key, self.count = root, Ed25519PrivateKey.generate(), 0
        self.policy = trust_policy(base64.urlsafe_b64encode(self.key.public_key().public_bytes_raw()).rstrip(b"=").decode(), max_run_ms=max_run_ms)

    def approve(self, request: Json, *, by: str = "owner-1", key: Ed25519PrivateKey | None = None, statement: Json | None = None, **decision: Any) -> Json:
        self.count += 1
        t = now_ms()
        kind = "review" if request["operation"] == "gap_close" else "human-approval"
        d = {
            "schema": "dsi.decision.v1", "id": f"decision.n{self.count}", "kind": kind, "subject": request["subject"], "outcome": "allow",
            "reason": "reviewed", "decided_by": {"id": by, "role": "human-owner", "kind": "human"}, "policy_digest": self.policy_digest, "evidence_ids": [],
            "decided_at": iso(t - 1000), "expires_at": iso(t + 600_000), **decision,
        }
        s = {
            "schema": "dsi.authorization.v1", "issuer": "issuer-people", "issues": [request["issue"]], "trust_epoch": 1, "authority_epoch": self.epoch(),
            "decision": d, **{k: request[k] for k in BOUND}, **(statement or {}),
        }
        body = canonical(s).encode()
        sig = (key or self.key).sign(b"DSSEv1 %d %s %d %s" % (len(TYPE), TYPE.encode(), len(body), body))
        signatures = [{"keyid": "key-people", "sig": base64.b64encode(sig).decode()}]
        return {"payloadType": TYPE, "payload": base64.b64encode(body).decode(), "signatures": signatures}

    def epoch(self) -> int:
        raise NotImplementedError

    def revoke(self, kind: str, id: str) -> None:
        raise NotImplementedError

    def halt(self) -> None:
        raise NotImplementedError


def decision_in(envelope: Json) -> Json:
    return json.loads(base64.b64decode(envelope["payload"]))["decision"]


class Rust(World):
    def __init__(self, root: Path, *, configure: Callable[[Json], None] | None = None, **o: Any) -> None:
        super().__init__(root, **o)
        if configure is not None:
            configure(self.policy)
        assert BIN
        self.files = {"--state": root / "authority", "--anchor": root / "anchor", "--policy": root / "policy.json"}
        self.files["--policy"].write_text(json.dumps(self.policy))
        (root / "tools.json").write_text("{}")
        checked = self.command("check-policy", str(self.files["--policy"]))
        self.policy_digest = checked["digest"]
        self.command("init", *self._store())
        self.service = connect(
            program=BIN, state=self.files["--state"], anchor=self.files["--anchor"], policy=self.files["--policy"], tools=root / "tools.json",
        )

    def _store(self, *names: str) -> list[str]:
        return [str(x) for k, v in self.files.items() if not names or k in names for x in (k, v)]

    def command(self, *argv: str, ok: tuple[int, ...] = (0,)) -> Json:
        assert BIN
        r = subprocess.run([BIN, *argv], capture_output=True, env={}, cwd="/", check=False)
        assert r.returncode in ok, r.stderr.decode()
        return json.loads(r.stdout)

    def epoch(self) -> int:
        # Exit 1 only says that something is still open or stopped.
        return self.command("status", *self._store(), ok=(0, 1))["epoch"]

    def revoke(self, kind: str, id: str) -> None:
        self.command("revoke", kind, id, *self._store(), "--by", "operator", "--reason", "synthetic")

    def halt(self) -> None:
        self.command("halt", *self._store("--state", "--anchor"), "--by", "operator", "--reason", "drill")


class StandIn(World):
    """Answers like the program for the cases in these tests. The same tests run against the program and find a difference."""

    def __init__(self, root: Path, **o: Any) -> None:
        super().__init__(root, **o)
        self.policy_digest = digest(self.policy)
        self.rows: dict[str, list[Json]] = {}
        self.used: set[str] = set()
        self.gone: set[tuple[str, str]] = set()
        self.halted, self.lock = False, threading.Lock()
        self.service = AuthorityService(self.ask)

    def epoch(self) -> int:
        return 1

    def revoke(self, kind: str, id: str) -> None:
        self.gone.add((kind, id))

    def halt(self) -> None:
        self.halted = True

    @staticmethod
    def _no(code: str) -> None:
        raise DsiError("refused", code)

    def _key(self, r: Json) -> str:
        return digest({k: r[k] for k in ("operation", "audience", "task_id", "repo", "revision", "input_digest", "patch_digest")})

    def _withdrawn(self, row: Json) -> str | None:
        found = {("actor", row["reviewer"]): "reviewer_withdrawn", ("approval", row["decision"]): "decision_revoked"}
        return next((why for k, why in found.items() if k in self.gone), None)

    def ask(self, command: str, value: Json) -> Any:
        # The answer crosses a process border, so nothing may be shared.
        value = json.loads(json.dumps(value))
        name = command.removeprefix("operation.")
        row = None
        if "ticket" in value:
            t = value["ticket"]
            row = next((r for r in self.rows.get(t["op_key"], []) if r["attempt"] == t["attempt"] and r["token"] == t["token"]), None)
            if row is None:
                self._no("operation_unknown")
        with self.lock:
            return json.loads(json.dumps(getattr(self, f"_{name}")(value, row)))

    def _begin(self, v: Json, _: Any) -> Any:
        r, e = v["request"], v["envelope"]
        if self.halted:
            self._no("halted")
        if not isinstance(e, dict):
            self._no("decision_required" if e is None else "envelope_malformed")
        body = base64.b64decode(e["payload"])
        try:
            self.key.public_key().verify(base64.b64decode(e["signatures"][0]["sig"]), b"DSSEv1 %d %s %d %s" % (len(TYPE), TYPE.encode(), len(body), body))
        except Exception:
            self._no("signature_invalid")
        s = json.loads(body)
        d = s["decision"]
        for k in BOUND:
            if s[k] != r[k]:
                self._no(CODES[k])
        if d["decided_by"]["id"] in r["authors"]:
            self._no("reviewer_is_author")
        if ("actor", d["decided_by"]["id"]) in self.gone:
            self._no("reviewer_withdrawn")
        key = self._key(r)
        rows = self.rows.setdefault(key, [])
        if rows and rows[-1]["state"] != "not_done":
            last = rows[-1]
            extra = {"result_digest": last["result"]} if last["state"] == "done" else {}
            return {"state": {"done": "already_done", "started": "in_progress"}.get(last["state"], "unknown"), "op_key": key, **extra}
        if d["id"] in self.used:
            self._no("decision_used")
        self.used.add(d["id"])
        deadline = now_ms() + self.policy["operations"][r["operation"]]["max_run_ms"]
        rows.append({
            "attempt": len(rows) + 1, "token": digest([key, len(rows)]), "state": "started", "asked": not v["asks"], "reviewer": d["decided_by"]["id"],
            "decision": d["id"], "deadline": deadline, "result": None,
        })
        ticket = {"op_key": key, **{k: rows[-1][k] for k in ("attempt", "token", "deadline")}}
        accepted = {"decision": d, "reviewer": d["decided_by"]["id"], "keyid": "key-people", "assurance": "human-approval", "expires_at": now_ms() + 600_000}
        return {"state": "started", "ticket": ticket, "accepted": accepted}

    def _confirm(self, _: Json, row: Json) -> Any:
        if row["state"] != "started":
            self._no("operation_not_started")
        row["asked"] = True
        return {"confirmed": True}

    def _check(self, _: Json, row: Json) -> Any:
        over = "operation_deadline" if now_ms() >= row["deadline"] else self._withdrawn(row)
        why = "halted" if self.halted else "operation_not_started" if row["state"] != "started" else over
        if why:
            self._no(why)
        return {"active": True}

    def _end(self, row: Json, state: str, result: str | None) -> str:
        if state == "done" and not row["asked"]:
            state = "unknown"
        if row["state"] != "done" and (row["state"] == "started" or state == "done"):
            row.update(state=state, result=result)
        return row["state"]

    def _finish(self, v: Json, row: Json) -> Any:
        return {"state": self._end(row, v["state"], v["result_digest"])}

    def _outcome(self, v: Json, _: Any) -> Any:
        key = self._key(v["request"])
        last = self.rows.get(key, [None])[-1]
        return {"op_key": key, "state": last and last["state"], "attempt": last and last["attempt"]}

    def _standing(self, v: Json, _: Any) -> Any:
        last = self.rows.get(self._key(v["request"]), [None])[-1]
        why = "halted" if self.halted else self._withdrawn(last) if last and last["state"] == "done" else "not_recorded"
        if why:
            self._no(why)
        return {"standing": True}

    def _reconcile(self, v: Json, _: Any) -> Any:
        row = self.rows[v["op_key"]][-1]
        if row["state"] == "started" and v["found"] == "not_done" and now_ms() < row["deadline"]:
            return {"state": None, "wait": True}
        return {"state": self._end(row, v["found"], None), "wait": False}
