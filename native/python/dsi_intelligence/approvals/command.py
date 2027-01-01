"""`dsi-intelligence approvals`: shows what a person has to sign, and carries out one signed decision through the Rust authority."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NoReturn

from ..core.canonical import loads, pretty
from ..core.contracts import assert_contract
from ..core.errors import EXIT, fail, refuse
from ..core.kit import has_exactly
from ..core.options import OptionError, parse
from ..core.state import state_root, store_dir
from ..intake.importer import current_candidate, list_candidates, resolve_citation
from ..intake.store import open_store
from ..knowledge.release.admissions import open_admission_log
from ..knowledge.release.command import exclusion_from_input
from ..knowledge.release.impact import create_impact_map
from ..knowledge.release.record import record_id
from ..knowledge.release.store import ReleaseStore, open_release_store
from ..memory.admission import assert_independently_reviewed, assert_reproduced, check_experience
from ..memory.store import open_memory, revocations_of
from ..research.queue import open_queue
from .adapters import GapClosure, KnowledgeAdmission, MemoryAdmission, Rights
from .service import AuthorityService, Json, connect

NAME = "approvals"
_STORE = "--program FILE --state DIR --anchor DIR --policy FILE --tools FILE"
SUMMARY = (
    "What a person has to sign, and one signed decision carried out: approvals request rights|knowledge|memory|gap INPUT.json --at TIME | "
    f"approvals apply rights|knowledge|memory|gap INPUT.json --envelope FILE --at TIME {_STORE}"
)
_CONTEXT = ("purpose", "actor", "task_id", "issue", "repo", "revision")
_INPUT = {
    "rights": ("grant", "context", "people"),
    "knowledge": ("record_id", "grant", "grant_context", "framing", "exclusion", "context", "people"),
    "memory": ("experience", "receipts", "release", "exclusion", "context", "people"),
    "gap": ("gap_id", "record_ids", "release", "exclusion", "context"),
}
_RELEASE = ("dir", "watermark", "keyring", "channel", "purpose", "audience")
_PLACES = ("program", "state", "anchor", "policy", "tools")
_EXIT = {"done": "ok", "already_done": "ok", "refused": "refused", "not_done": "refused"}


def _usage(detail: str = SUMMARY) -> NoReturn:
    fail("usage", "invalid_arguments", detail)


def _read(file: str) -> Any:
    try:
        return loads(Path(file).read_bytes())
    except (OSError, ValueError, RecursionError):
        return fail("usage", "input_unreadable")


def _input(kind: str, file: str) -> Json:
    given = _read(file)
    if not has_exactly(given, _INPUT[kind]):
        _usage(f"input: {', '.join(_INPUT[kind])}")
    contexts = [given[k] for k in ("context", "grant_context") if k in given]
    people = given.get("people", {})
    named = isinstance(people, dict) and all(isinstance(v, str) for v in people.values())
    if not named or not isinstance(given.get("grant", {}), dict) or not all(has_exactly(c, _CONTEXT) for c in contexts):
        _usage("context: " + ", ".join(_CONTEXT) + "; people: name in the material -> registered name")
    return given


class _Rights:
    def __init__(self, service: AuthorityService, given: Json, env: Mapping[str, str], at: str) -> None:
        self._rights, self._given = Rights(service, given["people"].get), given

    def request(self) -> Json:
        return self._rights.request_for(self._given["grant"], self._given["context"])

    def apply(self, envelope: Any) -> Json:
        return self._rights.grant(self._given["grant"], envelope, self._given["context"])


class _Knowledge:
    """One passage of the research store. Its grant has to be signed first, and still stand."""

    def __init__(self, service: AuthorityService, given: Json, env: Mapping[str, str], at: str) -> None:
        store = open_store(store_dir("research", env))
        candidate = next((c for c in list_candidates(store) if record_id(c) == given["record_id"]), None)
        if candidate is None:
            refuse("candidate_not_current")
        rights, people = Rights(service, given["people"].get), given["people"]
        grant = given["grant"]
        asked = rights.request_for(grant, given["grant_context"])
        # Whoever exported the source or granted the rights cannot be the one who admits it.
        authors = [people.get(n) if isinstance(n, str) else None for n in (candidate.get("exported_by"), grant["granted_by"])]
        if None in authors:
            refuse("person_not_registered")
        log = open_admission_log(dir=store_dir("research", env) / "admissions", watermark=state_root(env) / "watermarks" / "admissions.json")
        self._gate = KnowledgeAdmission(service, log, ready=lambda _: rights.problem(grant, asked))
        self._given = {
            "candidate": candidate, "grant": grant, "framing": given["framing"], "exclusion": exclusion_from_input(given["exclusion"]), "at": at,
            "resolve": lambda x: resolve_citation(store, x), "current": lambda x: current_candidate(store, x), "context": given["context"],
            "authors": list(dict.fromkeys(authors)), "principal": people.get,
        }

    def request(self) -> Json:
        return self._gate.request_for(self._given)

    def apply(self, envelope: Any) -> Json:
        return self._gate.admit(self._given, envelope)


def _open_release(k: Any, exclusion: Any) -> ReleaseStore:
    """The release that says what was withdrawn. Without a valid notice nobody knows that, so nothing is approved."""
    ok = has_exactly(k, _RELEASE) and isinstance(k["keyring"], dict) and all(isinstance(k[f], str) and k[f] for f in _RELEASE if f != "keyring")
    if not ok or not os.path.isabs(k["dir"]) or not os.path.isabs(k["watermark"]):
        _usage(f"release: {', '.join(_RELEASE)}, with absolute paths")
    # Opening a store creates its folder.
    if not os.path.isdir(k["dir"]):
        fail("unavailable", "source_not_found")
    store = open_release_store(dir=k["dir"], watermark=k["watermark"], keyring=k["keyring"], channel=k["channel"], exclusion=exclusion)
    store.notice_state()
    return store


class _Memory:
    """One entry of engineering memory. It is checked here too, so that nobody signs an entry that the store refuses."""

    def __init__(self, service: AuthorityService, given: Json, env: Mapping[str, str], at: str) -> None:
        self._service, self._env, self._at, self._exclusion = service, env, at, exclusion_from_input(given["exclusion"])
        x, receipts, people = check_experience(given["experience"], self._exclusion), given["receipts"], given["people"]
        if not isinstance(receipts, list):
            _usage("receipts: a list")
        for r in receipts:
            assert_contract("receipt", r)
        if x["kind"] == "repair":
            assert_reproduced(x, receipts, at)
        else:
            assert_independently_reviewed(x, receipts, at)
        self._store = _open_release(given["release"], self._exclusion)
        # Whoever proposed the entry, wrote the change or ran its checks cannot be the one who admits it.
        authors = [people.get(n) for n in (x["proposed_by"]["id"], *(r[k]["id"] for r in receipts for k in ("author", "verifier")))]
        if None in authors:
            refuse("person_not_registered")
        self._given: Json = {"experience": x, "receipts": receipts, "context": given["context"], "authors": list(dict.fromkeys(authors))}

    def request(self) -> Json:
        return MemoryAdmission.request_for(**self._given)

    def apply(self, envelope: Any) -> Json:
        gate = MemoryAdmission(self._service, lambda check, standing: open_memory(
            attempts=store_dir("attempts", self._env), verified=store_dir("verified", self._env), watermarks=state_root(self._env) / "watermarks",
            impact=create_impact_map(), revocations=revocations_of(self._store), exclusion=self._exclusion, authenticate=check, standing=standing,
        ))
        return gate.admit(envelope, **self._given, at=self._at)


class _Gap:
    """Closes one research gap with records that the active release serves."""

    def __init__(self, service: AuthorityService, given: Json, env: Mapping[str, str], at: str) -> None:
        ids = given["record_ids"]
        if not isinstance(given["gap_id"], str) or not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            _usage("gap_id: a text; record_ids: a list of IDs")
        release = given["release"]
        store = _open_release(release, exclusion_from_input(given["exclusion"]))
        served = {p["id"] for p in store.view(purpose=release["purpose"], audience=release["audience"])["passages"]}
        if not served.issuperset(ids):
            refuse("closure_without_released_evidence")
        research, marks = store_dir("research", env), state_root(env) / "watermarks"
        # Opening a store creates its folder, and a queue or a log that is not there holds nothing.
        if not (research / "queue").exists():
            refuse("gap_not_open")
        entries = open_admission_log(dir=research / "admissions", watermark=marks / "admissions.json").entries() if (research / "admissions").exists() else []

        def authors_of(_: Json, record_ids: Sequence[str]) -> list[str]:
            """Who exported the sources and granted their rights, from the signed admissions."""
            found = {i: [a for e in entries if e["record"]["record_id"] == i for a in e["context"]["authors"]] for i in record_ids}
            if not all(found.values()):
                refuse("admission_not_recorded")
            return list(dict.fromkeys(a for names in found.values() for a in names))

        self._gate = GapClosure(service, lambda check, standing: open_queue(
            dir=research / "queue", watermark=marks / "research-queue.json", withdrawn=store.revoked, released=lambda i: i in served, authenticate=check,
            standing=standing,
        ), authors_of)
        self._given: Json = {"gap_id": given["gap_id"], "record_ids": ids, "context": given["context"], "at": at}

    def request(self) -> Json:
        return self._gate.request_for(**self._given)

    def apply(self, envelope: Any) -> Json:
        return self._gate.close(envelope, **self._given)


_KINDS: dict[str, Callable[..., Any]] = {"rights": _Rights, "knowledge": _Knowledge, "memory": _Memory, "gap": _Gap}


def _no_authority(command: str, value: Json) -> NoReturn:
    fail("unavailable", "authority_unavailable")


async def run(argv: Sequence[str], io: Any) -> int:
    try:
        values, args = parse(argv, dict.fromkeys(("at", "envelope", *_PLACES), "text"), positionals=True)
    except OptionError:
        _usage()
    if len(args) != 3 or args[0] not in ("request", "apply") or args[1] not in _KINDS or not values.get("at"):
        _usage()
    action, kind, file = args
    given, env = _input(kind, file), getattr(io, "env", None)
    env = os.environ if env is None else env
    if action == "request":
        if set(values) != {"at"}:
            _usage()
        io.out(pretty(_KINDS[kind](AuthorityService(_no_authority), given, env, values["at"]).request()))
        return EXIT["ok"]
    # There is no default for a place, because a wrong one would mean a second record of what was approved.
    missing = [f"--{k}" for k in ("envelope", *_PLACES) if not values.get(k)]
    if missing:
        fail("usage", "option_required", ", ".join(missing))
    service = connect(**{k: Path(values[k]).absolute() for k in _PLACES})
    out = _KINDS[kind](service, given, env, values["at"]).apply(_read(values["envelope"]))
    # The record holds the text of the source. It stays in the private log.
    io.out(pretty({"schema": "dsi.approval-result.v1", "kind": kind, **{k: out.get(k) for k in ("status", "code", "op_key", "assurance")}}))
    return EXIT[_EXIT.get(out["status"], "failed")]
