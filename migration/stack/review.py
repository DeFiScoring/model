"""Has `dsi repair` make a patch, verifies it with the installed independent verifier, and builds a draft. It runs with the interpreter of the
Python part.

review.py FOLDER PROGRAMS CHECKOUT < ORDER prints one JSON object with what the verifier said of each patch. ORDER has `clone`, `repo`,
`base_sha`, `write`, `plan`, `node`, `patches`: a list of `{path: content}` by name, and `repair`: the arguments of the repair command.
Its patch comes first, under the name "repair". CHECKOUT is the commit that the programs were built from, because the jail is probed first.
The jail needs root on a machine that can be thrown away. All keys and people are synthetic, they are made for this run, and they approve
nothing outside FOLDER.
"""

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from dsi_intelligence.core.canonical import canonical, digest, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.wire import call
from guard import SESSION, TOOLS, at, public, text
from signer import envelope

Json = dict[str, Any]
PEOPLE = {
    "writer": ("model", "typescript-cloudflare-engineer"),
    "verifier": ("tool", "independent-code-reviewer"),
    "code": ("human", "independent-code-reviewer"),
    "security": ("human", "security-reviewer"),
    "lead": ("tool", "lead-orchestrator"),
    "tester": ("tool", "test-simulation-engineer"),
    "scanner": ("tool", "security-reviewer"),
}
CREW = {"lead": "lead", "writer": "writer", "verifier": "tester", "security": "scanner"}
"""Who takes which part in the repair. None of its two reviewers takes part in the review of the draft."""
REVIEWS = {"review.code": "code", "review.security": "security"}
TASK = "task.repair"


def actor(name: str) -> Json:
    kind, role = PEOPLE[name]
    return {"id": name, "kind": kind, "role": role}


def candidate_of(order: Json, files: dict[str, str]) -> tuple[Json, str]:
    """The patch as the verifier reads it, and its digest. The digest is computed here and compared with the one of the verifier."""
    head = {"schema": "dsi.candidate.v1", "repo": order["repo"], "base_sha": order["base_sha"]}
    names = sorted(files)
    sent = [{"path": n, "mode": "100644", "content": files[n]} for n in names]
    return {**head, "files": sent}, digest({**head, "files": [{"path": n, "mode": "100644", "digest": sha256(files[n].encode())} for n in names]})


def secret(file: Path, data: bytes) -> str:
    file.touch(0o600)
    file.write_bytes(data)
    return str(file)


class Desk:
    """An authority, a probed jail and the verifier."""

    def __init__(self, folder: Path, programs: Path, checkout: Path, order: Json) -> None:
        self.folder, self.programs, self.order = folder, programs, order
        self.keys = {name: Ed25519PrivateKey.generate() for name in PEOPLE}
        people = {n: {"identity": f"identity-{n}", "kind": k, "roles": [r], "status": "active"} for n, (k, r) in PEOPLE.items()}
        rule = {"reviewer_roles": [PEOPLE[CREW[k]][1] for k in ("verifier", "security")], "purposes": ["delivery"], "max_age_ms": 3_600_000, "max_run_ms": 60_000}
        policy = {"schema": "dsi.trust-policy.v1", "epoch": 1, "environment": "test", "principals": people, "operations": {"task_review": rule}}
        times = {"not_before": at(-3600), "not_after": at(3600), "status": "active"}
        issuers = {f"issuer-{n}": self.issuer(n, times) for n in PEOPLE}
        (folder / "policy.json").write_text(json.dumps({**policy, "issuers": issuers}))
        self.places = ["--state", str(folder / "authority"), "--anchor", str(folder / "anchor"), "--policy", str(folder / "policy.json")]
        subprocess.run([programs / "dsi-authority", "init", *self.places], check=True, stdout=subprocess.DEVNULL, timeout=30)
        self.jail = ["--disposable-vm", "synthetic-rehearsal", "--program", f"/usr/bin/node={order['node']}"]
        self.runner(checkout)
        self.epoch = self.authority("status", {})["epoch"]

    def issuer(self, name: str, times: Json) -> Json:
        return {"principals": [name], "audiences": ["review", "scheduler"], "keys": [{"keyid": f"key-{name}", "public_key": public(self.keys[name]), **times}]}

    def runner(self, checkout: Path) -> None:
        """Every probe runs on exactly the image that the verifier will use, and its digest is registered."""
        revision = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"], check=True, capture_output=True, text=True, timeout=30).stdout.strip()
        argv = [str(self.programs / "dsi-isolation"), "probe", "--runner", str(self.folder / "probed"), *self.jail[:2]]
        argv += ["--revision", revision, "--checkout", str(checkout)]
        done = subprocess.run([*argv, *self.jail[2:]], capture_output=True, text=True, timeout=120)
        if done.returncode != 0:
            raise SystemExit(f"the jail is not qualified: {done.stderr.strip()[-300:]}")
        pin = {"sandbox-runner": {"version": "2", "digest": json.loads(done.stdout)["qualification"]["runner_digest"]}}
        (self.folder / "tools.json").write_text(json.dumps({**TOOLS, **pin}))

    def authority(self, command: str, value: Json) -> Any:
        argv = [str(self.programs / "dsi-authority"), "serve", "worker", *self.places, "--tools", str(self.folder / "tools.json")]
        return call(argv, env={}, cwd="/", command=command, value=value, deadline_ms=10_000)

    def unfinished(self) -> Any:
        """Work that the authority allowed and that nobody has reported as ended."""
        done = subprocess.run([self.programs / "dsi-authority", "status", *self.places], capture_output=True, text=True, timeout=30)
        return json.loads(done.stdout)["open"]

    def session(self, name: str) -> str:
        wish = {"schema": "dsi.session-request.v1", "actor": name, "role": PEOPLE[name][1], "purpose": "review", "task_id": TASK, "ttl_ms": 600_000}
        body = {**wish, "nonce": digest(name), "issued_at": at(0), "authority_epoch": self.epoch}
        return str(self.authority("session.open", {"envelope": envelope(self.keys[name], name, SESSION, body)})["session"])

    def pem(self, name: str) -> bytes:
        return bytes(self.keys[name].private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))

    def host(self) -> str:
        """The file of an operator that connects `dsi repair` to this authority. Its signer has the keys of the crew only."""
        keys, signer = self.folder / "keys", self.folder / "signer"
        keys.mkdir(0o700)
        for name in CREW.values():
            secret(keys / f"{name}.pem", self.pem(name))
        signer.write_text(f"#!/bin/sh\nexec {shlex.join([sys.executable, str(Path(__file__).with_name('signer.py')), str(keys)])}\n")
        signer.chmod(0o700)
        pins, uses = json.loads((self.folder / "tools.json").read_text()), {"worktree_write": "worktree-editor", "sandbox_execute": "sandbox-runner"}
        value: Json = {"schema": "dsi.authority-host.v1", "program": str(self.programs / "dsi-authority"), "signer": str(signer)}
        value |= {"purpose": "delivery", "issue": 110, "timeout_ms": 20_000, "tools": {use: {"name": tool, **pins[tool]} for use, tool in uses.items()}}
        value |= {"actors": {part: {"id": n, "kind": PEOPLE[n][0], "issuer": f"issuer-{n}"} for part, n in CREW.items()}}
        places = {"state": "authority", "anchor": "anchor", "policy": "policy.json", "tool_list": "tools.json"}
        return secret(self.folder / "host.json", json.dumps({**value, **{k: str(self.folder / p) for k, p in places.items()}}).encode())

    def repair(self, host: str | None) -> tuple[int, str, str]:
        """The command of a user, with or without an authority in the environment of the operator."""
        home = self.folder / ("connected" if host else "alone")
        home.mkdir(0o700)
        env = {"PATH": os.environ["PATH"], "HOME": str(home), "DSI_HOME": str(home / "private"), **({"DSI_AUTHORITY_HOST": host} if host else {})}
        argv = [str(self.programs.parent.parent / "bin/dsi"), "repair", *self.order["repair"]]
        done = subprocess.run(argv, cwd=home, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
        return done.returncode, done.stdout, done.stderr.strip()

    def signed(self, name: str, subject: str) -> Json:
        d: Json = {"schema": "dsi.decision.v1", "id": f"review.{name}", "kind": "review", "subject": {"kind": "patch", "digest": subject}, "outcome": "allow"}
        d |= {"reason": "reviewed", "decided_by": actor(name), "policy_digest": None, "evidence_ids": [], "decided_at": at(0), "expires_at": at(1800)}
        signature = self.keys[name].sign(b"dsi.signed-decision.v1\n" + canonical({"decision": d, "epoch": self.epoch}).encode())
        return {"schema": "dsi.signed-decision.v1", "decision": d, "epoch": self.epoch, "signature": text(signature)}

    def review(self, command: str, value: Json) -> Any:
        """A process that builds a draft gets no key, no plan and no jail."""
        argv = [str(self.programs / "dsi-review"), "serve", "verify" if command == "verify" else "bundle", *self.places]
        if command == "verify":
            plan = secret(self.folder / "plan.json", json.dumps(self.order["plan"]).encode())
            argv += ["--tools", str(self.folder / "tools.json"), "--key", secret(self.folder / "key.pem", self.pem("verifier")), "--verifier", "verifier"]
            argv += ["--plan", plan, "--repo", self.order["clone"], "--runner", str(self.folder / "runner"), *self.jail]
        return call(argv, env={}, cwd="/", command=command, value=value, deadline_ms=60_000)


def task_of(order: Json) -> Json:
    task: Json = {"schema": "dsi.task.v1", "id": TASK, "parent": None, "title": "Repair", "goal": "Pass the failing test", "profile": PEOPLE["writer"][1]}
    task |= {"mode": "write", "state": "scoped", "target": {"repo": order["repo"], "base_sha": order["base_sha"]}, "depends_on": [], "evidence_ids": []}
    task |= {"scope": {"read": order["write"], "write": order["write"], "exclude": []}, "missing_evidence": [], "lease": None, "checkpoint": None}
    limits = {"max_steps": 10, "max_wall_ms": 60_000, "max_tokens": 0, "max_files": 5, "max_changed_lines": 100}
    return {**task, "budget": limits, "terminal_reason": None, "created_at": at(0), "updated_at": at(0)}


def main(folder: Path, programs: Path, checkout: Path, order: Json) -> None:
    desk, task = Desk(folder, programs, checkout, order), task_of(order)
    alone = desk.repair(None)
    code, report, problem = desk.repair(desk.host())
    if code != 0:
        raise SystemExit(f"the repair ended with {code}: {problem or report}")
    made = json.loads(report)
    out: Json = {"alone": [alone[0], alone[2]], "writer": made["status"], "left open": desk.unfinished()}
    session = desk.session("verifier")
    for name, files in {"repair": {f["path"]: f["after"] for f in made["patch"]["files"]}, **order["patches"]}.items():
        candidate, subject = candidate_of(order, files)
        ask: Json = {"session": session, "purpose": "review", "task": task, "candidate": candidate, "author": actor("writer")}
        v = desk.review("verify", {**ask, "reviews": {k: desk.signed(who, subject) for k, who in REVIEWS.items()}})
        told: Json = {"result": v["result"], "findings": {k: [f["code"] for f in found] for k, found in v["findings"].items()}}
        words = {"title": "Repair", "rationale": "A test failed.", "reproduction": "Run the test on the base.", "rollback": "Revert the commit."}
        parts = {"task": task, "candidate": candidate, "envelope": v["envelope"], "risks": v["risks"], **words, "repo": order["repo"], "base_branch": "main"}
        draft = desk.review("bundle", parts)
        told |= {"same_digest": v["candidate_digest"] == draft["content"]["candidate_digest"] == subject, "ready": draft["ready"], "blockers": draft["blockers"]}
        out[name] = told
    # The writer cannot verify its own work, and this service has no way to submit a draft.
    for name, command, value in (("the writer as verifier", "verify", {**ask, "author": actor("verifier"), "reviews": {}}), ("submit", "submit", {})):
        try:
            out[name] = desk.review(command, value)["result"] if command == "verify" else desk.review(command, value)
        except DsiError as error:
            out[name] = str(error.code)
    print(json.dumps(out))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), json.load(sys.stdin))
