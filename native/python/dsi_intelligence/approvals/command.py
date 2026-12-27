"""`dsi-intelligence approvals`: shows what a person has to sign, and carries out one signed decision through the Rust authority."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NoReturn

from ..core.canonical import loads, pretty
from ..core.errors import EXIT, fail, refuse
from ..core.kit import has_exactly
from ..core.options import OptionError, parse
from ..core.state import state_root, store_dir
from ..intake.importer import current_candidate, list_candidates, resolve_citation
from ..intake.store import open_store
from ..knowledge.release.admissions import open_admission_log
from ..knowledge.release.command import exclusion_from_input
from ..knowledge.release.record import record_id
from .adapters import KnowledgeAdmission, Rights
from .service import AuthorityService, Json, connect

NAME = "approvals"
_STORE = "--program FILE --state DIR --anchor DIR --policy FILE --tools FILE"
SUMMARY = (
    "What a person has to sign, and one signed decision carried out: approvals request rights|knowledge INPUT.json --at TIME | "
    f"approvals apply rights|knowledge INPUT.json --envelope FILE --at TIME {_STORE}"
)
_CONTEXT = ("purpose", "actor", "task_id", "issue", "repo", "revision")
_INPUT = {
    "rights": ("grant", "context", "people"),
    "knowledge": ("record_id", "grant", "grant_context", "framing", "exclusion", "context", "people"),
}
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
    people = given["people"]
    named = isinstance(people, dict) and all(isinstance(v, str) for v in people.values())
    if not named or not isinstance(given["grant"], dict) or not all(has_exactly(c, _CONTEXT) for c in contexts):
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


_KINDS: dict[str, Callable[..., Any]] = {"rights": _Rights, "knowledge": _Knowledge}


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
