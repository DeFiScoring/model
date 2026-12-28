"""A real authority with one open session, and the real `dsi-domain-tools`. The keys are made per run and approve nothing outside the test."""

from __future__ import annotations

import base64
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from approvals.approval_support import BIN, now_ms, person
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from dsi_intelligence.core.canonical import canonical, digest
from dsi_intelligence.core.times import iso
from dsi_intelligence.core.wire import call
from dsi_intelligence.domain_tools.calls import Evidence, domain_call
from dsi_intelligence.domain_tools.client import connect

Json = dict[str, Any]
TOOLS = os.environ.get("DSI_DOMAIN_TOOLS_BIN")
needs_programs = pytest.mark.skipif(not (BIN and TOOLS), reason="set DSI_AUTHORITY_BIN and DSI_DOMAIN_TOOLS_BIN to the built programs")
SESSION = "application/vnd.dsi.session-request.v1+json"
WHO = {"actor": "analyst", "role": "quant-researcher", "purpose": "study", "task_id": "task.calculate"}
AS_OF, REVISION = "2026-01-01T00:00:00Z", "a" * 40
SEEN = Evidence(
    id="synthetic.one", digest="c" * 64, observed_at="2025-12-31T23:59:00Z", known_at="2025-12-31T23:59:30Z", chain_id="eip155:1", position=100,
    block_hash="0xh100", finality="final",
)


def question(method: str, input: Json, **over: Any) -> Json:
    return domain_call(method, input, **{"as_of": AS_OF, "revision": REVISION, "evidence": [SEEN], "max_age_seconds": 3600, **over})


class World:
    def __init__(self, root: Path) -> None:
        assert BIN and TOOLS
        self.root, self.program, self.tools = root, str(Path(BIN).absolute()), str(Path(TOOLS).absolute())
        self.places = {"state": root / "authority", "anchor": root / "anchor", "policy": root / "policy.json", "tools": root / "tools.json"}
        self.places["tools"].write_bytes(subprocess.run([self.tools, "pin"], check=True, capture_output=True, env={}, cwd="/").stdout)
        key, t = Ed25519PrivateKey.generate(), now_ms()
        public = base64.urlsafe_b64encode(key.public_key().public_bytes_raw()).rstrip(b"=").decode()
        entry = {"keyid": "key-analyst", "public_key": public, "not_before": iso(t - 3_600_000), "not_after": iso(t + 3_600_000), "status": "active"}
        self.places["policy"].write_text(json.dumps({
            "schema": "dsi.trust-policy.v1", "epoch": 1, "environment": "test",
            "principals": {"owner-1": person("owner-1", "human", "human-owner"), "analyst": person("model-a", "model", WHO["role"])},
            "issuers": {"issuer-analyst": {"principals": ["analyst"], "audiences": ["knowledge"], "keys": [entry]}},
            "operations": {"knowledge_admit": {"reviewer_roles": ["human-owner"], "purposes": ["delivery"], "max_age_ms": 3_600_000, "max_run_ms": 60_000}},
        }))
        self._do("init", "state", "anchor", "policy")
        epoch = self._ask("status", {})["epoch"]
        wish = {"schema": "dsi.session-request.v1", **WHO, "ttl_ms": 600_000, "nonce": digest(str(root)), "issued_at": iso(t), "authority_epoch": epoch}
        body = canonical(wish).encode()
        sig = key.sign(b"DSSEv1 %d %s %d %s" % (len(SESSION), SESSION.encode(), len(body), body))
        signatures = [{"keyid": "key-analyst", "sig": base64.b64encode(sig).decode()}]
        self.token = self._ask("session.open", {"envelope": {"payloadType": SESSION, "payload": base64.b64encode(body).decode(), "signatures": signatures}})["session"]

    def _named(self, *names: str) -> list[str]:
        return [str(x) for n in names for x in (f"--{n}", self.places[n])]

    def _do(self, action: str, *names: str, more: tuple[str, ...] = ()) -> None:
        subprocess.run([self.program, action, *self._named(*names), *more], check=True, capture_output=True, env={}, cwd="/")

    def _ask(self, command: str, value: Any) -> Any:
        return call([self.program, "serve", "worker", *self._named(*self.places)], env={}, cwd="/", command=command, value=value, deadline_ms=10_000)

    def halt(self) -> None:
        self._do("halt", "state", "anchor", more=("--by", "operator", "--reason", "drill"))

    def file(self, *, mode: int = 0o600, **over: Any) -> Path:
        file = self.root / "domain-tools.json"
        file.unlink(missing_ok=True)
        file.write_text(json.dumps({"program": self.tools, **self.places, "sessions": [{**WHO, "session": self.token}], **over}, default=str))
        file.chmod(mode)
        return file

    def connect(self, **o: Any) -> Any:
        return connect(self.file(), role=WHO["role"], **o)
