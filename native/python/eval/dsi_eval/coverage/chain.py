"""Compares the Rust chain source with the website: its adapter kit, its interface and its record of admitted networks.

    website kit  <-  answers.json  <-  Python  ->  source_answers (Rust, dsi-chain)

The kit asks what it likes. Its first run gets no answers and only lists its questions. Python puts them to the Rust program
and starts the kit again, until no question is left. So neither side has to start the other, and the website's code keeps
its limits: no process, no network, no writes.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import CanonicalError, canonical, digest, loads, seal, sha256
from ..core.errors import fail
from .chain_story import GENESIS, NETWORKS, Stage, stages
from .pinned import ask_website, pinned, website
from .program import Program

Json = dict[str, Any]
PROGRAM, DIGEST = "DSI_CHAIN_PROGRAM", "DSI_CHAIN_PROGRAM_SHA256"
_LOCK = Path(__file__).with_name("chain-lock.v1.json")
_ADMISSION = "docs/decisions/cloudflare-network-admission.json"
_KIT = ("test/chain-conformance.mjs", "worker/lib/chain/interface.js")
#: The closed set of the website. The Rust source may use no other.
_ERRORS = ("unsupported", "unavailable", "rate_limited", "wrong_network", "range_too_large", "timeout", "malformed")
_MAX_ROUNDS = 5
_MAX_OUTPUT = 1 << 24
_FIELDS = ("decision", "effective_source", "reason")
#: Families of the website's record whose chain ID is an EIP-155 number. Aptos and the XRP Ledger have small numbers of their own.
_EIP155 = ("arbitrum-nitro", "avalanche", "bsc", "evm-l1", "evm-l2", "op-stack", "polygon-pos")


def load_lock() -> Json:
    found: Json = loads(_LOCK.read_bytes())
    return found


class Source:
    """The Rust program. `answers` holds what it said about each stage, by question."""

    def __init__(self, program: Program) -> None:
        self.program = program
        self.answers: dict[str, Json] = {}

    def _lines(self, jobs: Sequence[Json]) -> list[Json]:
        out = self.program.run(b"".join(canonical(j).encode() + b"\n" for j in jobs), max_output=_MAX_OUTPUT).split(b"\n")
        if out.pop() != b"" or len(out) != len(jobs):
            fail("failed", "chain_answer_count")
        try:
            return [loads(line) for line in out]
        except CanonicalError:
            fail("failed", "chain_answer_unreadable")

    def profiles(self) -> Json:
        return self._lines([{"profiles": True}])[0]

    def ask(self, wanted: Mapping[str, tuple[Stage, Sequence[str]]]) -> None:
        """Puts the questions of each stage, as texts of [operation, request], to a source in that state."""
        jobs = [
            {
                "network": stage.network.id,
                "genesis": GENESIS,
                "start": {"position": stage.network.at(0), "hash": "g"},
                "messages": list(stage.messages),
                "restart": stage.restart,
                "ask": [json.loads(k) for k in keys],
            }
            for stage, keys in wanted.values()
        ]
        for (name, (_, keys)), line in zip(wanted.items(), self._lines(jobs), strict=True):
            if "refused" in line or len(line.get("answers", ())) != len(keys):
                fail("failed", "chain_source_refused", name)
            if any("error" in a and a["error"]["code"] not in _ERRORS for a in line["answers"]):
                fail("failed", "chain_error_not_in_the_closed_set", name)
            self.answers.setdefault(name, {}).update(zip(keys, line["answers"], strict=True))


def _said(reply: Json) -> str:
    """The hash of the block that a reply is pinned to, or its error."""
    if "error" in reply:
        return ":".join(filter(None, (reply["error"]["code"], reply["error"].get("detail"))))
    return str((reply.get("block") or {}).get("hash", "not pinned"))


def _run_kit(clone: Path, lock: Json, source: Source, rows: Sequence[Stage]) -> list[Any]:
    """The answers of the website's code once every question has one."""
    by_id = {s.id: s for s in rows}
    halt = {s.network.name: s.id for s in rows if s.name.startswith("a final block")}
    jobs = [("kit", s) for s in rows if s.kit] + [("ask", s) for s in rows if s.expected]
    for _ in range(_MAX_ROUNDS):
        inputs = []
        for kind, s in jobs:
            answers = source.answers.get(s.id, {})
            if kind == "kit":
                failing = source.answers.get(halt[s.network.name], {}) if s.network.name in halt else None
                inputs.append([kind, {"name": s.id, "fixture": s.kit, "answers": answers, "failing": failing}])
            else:
                inputs.append([kind, {"questions": [list(q) for _, q, _ in s.expected], "answers": answers}])
        # With `failing: {}` JavaScript still sees an object, so the first run lists the questions for the halted source too.
        found = ask_website(clone, lock["commit"], {p: lock["files"][p] for p in _KIT}, "chain-kit.mts", inputs)
        if len(found) != len(jobs) or any("ok" not in f for f in found):
            fail("failed", "website_kit_failed")
        wanted: dict[str, tuple[Stage, list[str]]] = {}
        for (_, s), f in zip(jobs, found, strict=True):
            for key in f["ok"]["unrecorded"]:
                for target in {s.id, halt.get(s.network.name, s.id)}:
                    if key not in source.answers.get(target, {}):
                        keys = wanted.setdefault(target, (by_id[target], []))[1]
                        if key not in keys:
                            keys.append(key)
        if not wanted:
            return [f["ok"] for f in found]
        source.ask(wanted)
    fail("failed", "website_kit_keeps_asking")


def caip(row: Mapping[str, Any]) -> str | None:
    """The CAIP-2 name of a row in the website's record, from its own chain ID or genesis hash."""
    chain, genesis = (row.get(k) or {} for k in ("chain_id", "genesis"))
    if row.get("family") in _EIP155 and isinstance(chain.get("value"), int):
        return f"eip155:{chain['value']}"
    prefix = {"bitcoin": "bip122", "solana": "solana"}.get(str(row.get("slug")))
    return f"{prefix}:{genesis['value'][:32]}" if prefix and isinstance(genesis.get("value"), str) else None


def admissions(profiles: Json, record: Json) -> Json:
    """Whether the Rust profiles repeat the website's decision for each network. An older record is named, also when nothing in it changed."""
    names = [caip(r) for r in record["production"]]
    theirs = {name: r for name, r in zip(names, record["production"], strict=True) if name}
    rows, wrong = profiles["networks"], [f"{n}:twice" for n in theirs if names.count(n) > 1]
    for p in rows:
        other = theirs.get(p["network"])
        if other is None:
            wrong.append(f"{p['network']}:absent")
        else:
            wrong += [f"{p['network']}:{k}" for k in _FIELDS if p[k] != other.get(k)]
    if profiles["record"]["path"] != _ADMISSION or profiles["record"]["policy"] != record["policy"]["id"]:
        wrong.append("record")
    revisions = {"rust": profiles["record"]["revision"], "website": record["revision"]}
    return {"networks": len(rows), "differ": wrong, "record_revision": revisions, "rust_record_is_older": revisions["rust"] < revisions["website"]}


def compare(repo: str | Path | None, program: Program | None, *, revision: str = "current") -> Json:
    if program is None:
        fail("unavailable", "chain_program_missing")
    lock = load_lock()["revisions"].get(revision)
    if lock is None:
        fail("usage", "unknown_lock")
    clone, source = website(repo), Source(program)
    rows = [s for n in NETWORKS for s in stages(n)]
    found = iter(_run_kit(clone, lock, source, rows))
    kits = {s.id: next(found)["checks"] for s in rows if s.kit}
    replies = {s.id: next(found)["replies"] for s in rows if s.expected}
    asked = [(f"{s.id}: {label}", want, _said(r)) for s in rows if s.expected for (label, _, want), r in zip(s.expected, replies[s.id], strict=True)]
    record = _record(clone, lock)
    return seal(
        {
            "schema": "dsi.coverage-chain-comparison/1",
            "commit": lock["commit"],
            "lock_digest": digest(lock),
            "program_sha256": program.sha256,
            "kit": {"stages": len(kits), "checks": sum(map(len, kits.values())), "failed": [c["name"] for k in kits.values() for c in k if c["ok"] is not True]},
            "questions": {"asked": len(asked), "differ": [{"question": q, "expected": w, "answered": a} for q, w, a in asked if w != a]},
            "admission": admissions(source.profiles(), record),
            "answers_sha256": sha256(canonical(source.answers).encode()),
        }
    )


def _record(clone: Path, lock: Json) -> Json:
    with pinned(clone, lock["commit"], {_ADMISSION: lock["files"][_ADMISSION]}) as folder:
        found: Json = json.loads((folder / _ADMISSION).read_bytes())  # it is not canonical JSON
        return found


def problems(result: Json) -> int:
    return len(result["kit"]["failed"]) + len(result["questions"]["differ"]) + len(result["admission"]["differ"])
