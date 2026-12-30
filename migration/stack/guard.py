"""Opens a session at the installed authority for a synthetic analyst. It runs with the interpreter of the Python part.

guard.py FOLDER AUTHORITY prints one JSON object: the name of each request of the analyst and "allow" or the code of its refusal.
guard.py FOLDER AUTHORITY GATEWAY takes the pin of a model server and writes FOLDER/authority.json for `dsi ask --authority`.
All keys and people are synthetic, they are made for this run, and they approve nothing outside FOLDER.
"""

import base64
import json
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from dsi_intelligence.core.canonical import canonical, digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.wire import call

Json = dict[str, Any]
PLACES = (("state", "authority"), ("anchor", "anchor"), ("policy", "policy.json"))
SESSION = "application/vnd.dsi.session-request.v1+json"
ACTOR = {"id": "analyst", "role": "repository-analyst", "kind": "model"}
TOOLS = {n: {"version": "1.0.0", "digest": digest(f"synthetic-tool:{n}")} for n in ("repo-reader", "worktree-editor", "pr-submitter", "model-gateway")}


def at(seconds: int) -> str:
    return datetime.fromtimestamp(int(time.time()) + seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def text(data: bytes, encode: Any = base64.b64encode) -> str:
    return str(encode(data).decode())


def public(key: Ed25519PrivateKey) -> str:
    return text(key.public_key().public_bytes_raw(), base64.urlsafe_b64encode).rstrip("=")


def trust(owner: Ed25519PrivateKey, analyst: Ed25519PrivateKey, *, actor: Json = ACTOR) -> Json:
    def person(identity: str, kind: str, role: str) -> Json:
        return {"identity": identity, "kind": kind, "roles": [role], "status": "active"}

    def issuer(who: str, key: Ed25519PrivateKey) -> Json:
        entry = {"keyid": f"key-{who}", "public_key": public(key), "not_before": at(-3600), "not_after": at(3600), "status": "active"}
        return {"principals": [who], "audiences": ["knowledge"], "keys": [entry]}

    people = {"owner-1": person("owner-1", "human", "human-owner"), actor["id"]: person("model-a", "model", actor["role"])}
    rule = {"reviewer_roles": ["human-owner"], "purposes": ["delivery"], "max_age_ms": 3_600_000, "max_run_ms": 60_000}
    issuers = {"issuer-owner": issuer("owner-1", owner), "issuer-analyst": issuer(actor["id"], analyst)}
    policy = {"schema": "dsi.trust-policy.v1", "epoch": 1, "environment": "test", "principals": people, "issuers": issuers}
    return {**policy, "operations": {"knowledge_admit": rule}}


Ask = Callable[[str, Json], Any]


def opened(
    folder: Path, program: str, gateway: Json, *, actor: Json = ACTOR, purpose: str = "answer", task_id: str = "task.read",
) -> tuple[Ask, str]:
    """A new authority in the folder with these tools, and the session of the analyst."""
    key = Ed25519PrivateKey.generate()
    for name, value in (("policy", trust(Ed25519PrivateKey.generate(), key, actor=actor)), ("tools", {**TOOLS, **gateway})):
        (folder / f"{name}.json").write_text(json.dumps(value))
    places = [x for n, p in PLACES for x in (f"--{n}", str(folder / p))]
    subprocess.run([program, "init", *places], check=True, stdout=subprocess.DEVNULL, timeout=30, env={})

    def ask(command: str, value: Json) -> Any:
        argv = [program, "serve", "worker", *places, "--tools", str(folder / "tools.json")]
        return call(argv, env={}, cwd="/", command=command, value=value, deadline_ms=10_000)

    wish: Json = {"schema": "dsi.session-request.v1", "actor": actor["id"], "role": actor["role"], "purpose": purpose, "task_id": task_id}
    wish |= {"ttl_ms": 600_000, "nonce": digest("one"), "issued_at": at(0), "authority_epoch": ask("status", {})["epoch"]}
    body = canonical(wish).encode()
    signature = key.sign(f"DSSEv1 {len(SESSION)} {SESSION} {len(body)} ".encode() + body)
    envelope = {"payloadType": SESSION, "payload": text(body), "signatures": [{"keyid": "key-analyst", "sig": text(signature)}]}
    return ask, ask("session.open", {"envelope": envelope})["session"]


def write_session(folder: Path, program: str, gateway: Json) -> None:
    """The file for the assistant. It holds the token, so only its owner may read it."""
    _, session = opened(folder, program, gateway)
    who = {"role": ACTOR["role"], "actor": ACTOR["id"], "purpose": "answer", "task_id": "task.read", "session": session}
    places = {name: str(folder / place) for name, place in (*PLACES, ("tools", "tools.json"))}
    file = folder / "authority.json"
    file.touch(0o600)
    file.write_text(json.dumps({"program": program, **places, "sessions": [who]}))


def ask_everything(folder: Path, program: str) -> None:
    ask, session = opened(folder, program, {})

    def permission(**over: Any) -> Json:
        p: Json = {"schema": "dsi.permission.v1", "id": "request.one", "actor": ACTOR, "task_id": "task.read", "purpose": "answer", "operation": "repo_read"}
        p |= {"tool": "repo-reader", "inputs": [], "paths": ["product-snapshot/src/heron.mjs"], "host": None, "max_bytes": 1000, "approval_digest": None}
        p |= {"budget": {"max_steps": 1, "max_wall_ms": 1000, "max_tokens": 0, "max_files": 0, "max_changed_lines": 0}, **over}
        return {**p, "tool": {"name": p["tool"], **TOOLS[p["tool"]]}, "requested_at": at(0), "expires_at": at(60)}

    def outcome(command: str, value: Json) -> str:
        try:
            ask(command, value)
        except DsiError as error:
            return str(error.code)
        return "allow"

    def data(classification: str) -> Json:
        return {"paths": [], "inputs": [{"digest": digest("x"), "classification": classification, "bytes": 1}]}

    model = {"operation": "model_infer", "tool": "model-gateway", "host": "local-model"}
    wishes = {
        "read the product": permission(),
        "a model with internal text": permission(**model, **data("internal")),
        "a model with restricted text": permission(**model, **data("restricted")),
        "write without the right": permission(operation="worktree_write", tool="worktree-editor", paths=["worktree/src/heron.mjs"]),
        "submit without the right": permission(operation="pr_submit", tool="pr-submitter", host="github-mock", **data("public")),
        "leave the workspace": permission(paths=["product-snapshot/src/../../secrets"]),
        "another task": permission(task_id="task.other"),
        "a real destination": permission(**{**model, "host": "api.example.com"}, **data("public")),
    }
    told = {name: outcome("authorize", {"request": {"session": session, "lease": None, "approval": None, "permission": p}}) for name, p in wishes.items()}
    told["a lease to write"] = outcome("lease.acquire", {"session": session, "worktree_id": "wt-1", "base_sha": "a" * 40, "ttl_ms": 60_000})
    print(json.dumps(told))


if __name__ == "__main__":
    if len(sys.argv) > 3:
        write_session(Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3]))
    else:
        ask_everything(Path(sys.argv[1]), sys.argv[2])
