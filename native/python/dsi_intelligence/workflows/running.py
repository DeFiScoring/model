"""What `dsi-intelligence workflow` does after its options are read."""

from __future__ import annotations

import asyncio
import os
import platform
import signal
import sys
from collections.abc import Callable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any

from ..approvals.worker import open_sessions
from ..assistant.ask import render
from ..assistant.backend import create_backend
from ..assistant.sources import open_sources, read_json
from ..core.cancel import CancelToken
from ..core.canonical import digest, loads, pretty, sha256
from ..core.errors import EXIT, fail
from ..core.git import commit_time, resolve_commit
from ..core.state import store_dir
from ..core.strict import parse
from ..core.times import iso
from ..domain_tools.client import connect
from ..retrieval.retriever import DEFAULTS as RETRIEVER
from ..telemetry.command import switch_file
from . import bundle
from .calculation import AnomalyReplay
from .candidate import SCHEMA as REGISTERED_BACKEND
from .candidate import open_candidate
from .cohort import HistoricalCohorts
from .domain import REDACTED_REQUEST, DomainPrograms, check_domain_request, run_domain
from .domain import REPORT as DOMAIN_REPORT
from .domain import SCHEMA as DOMAIN
from .flow import REPORT, Parts, Replay, Tape, run_workflow
from .request import MAX_COHORT, check_request

Json = dict[str, Any]
_EXIT = {"answered": "ok", "abstained": "abstained", "refused": "refused", "failed": "unavailable", "cancelled": "failed"}


def _file(name: str, most: int, code: str) -> bytes:
    try:
        with open(name, "rb") as f:
            data = f.read(most + 1)
    except OSError:
        fail("usage", code)
    return data if len(data) <= most else fail("refused", code)


def _checked(r: Any, given: Mapping[str, Any]) -> Json:
    """The request, when the option for its program is there and the other one is not."""
    domain = isinstance(r, dict) and r.get("schema") == DOMAIN
    r = check_domain_request(r) if domain else check_request(r)
    if (given.get("domain-tools") is not None, given.get("calculator") is not None) != (domain, not domain):
        fail("usage", "options_do_not_fit", "--domain-tools for a request of version 2, --calculator for version 1")
    return r


def _calculator(r: Json, given: Mapping[str, Any]) -> Any:
    if r["schema"] == DOMAIN:
        return DomainPrograms(lambda role, ms: connect(given["domain-tools"], role=role, deadline_ms=ms))
    return AnomalyReplay(os.path.abspath(given["calculator"]))


def _parts(r: Json, given: Mapping[str, Any], *, env: Mapping[str, str], clock: Callable[[], float]) -> Parts:
    clone = given.get("website") or env.get("DSI_WEBSITE_REPO")
    if not clone:
        fail("usage", "website_clone_required", "pass --website DIR or set DSI_WEBSITE_REPO")
    if resolve_commit(clone, r["revision"]) != r["revision"]:
        fail("drift", "unknown_revision")

    def source_at(now: str) -> Any:
        return open_sources(
            clone=clone, repo=r["repo"], revision=r["revision"], release=r["release"], exclusion_file=given.get("exclusion"),
            knowledge_file=given.get("knowledge"), env=env, clock=clock, now=now)

    environment = {"platform": sys.platform, "runtime": f"python {platform.python_version()}", "isolation": "none", "network": "unverified"}
    return Parts(source_at, _calculator(r, given), iso(commit_time(clone, r["revision"])), environment, RETRIEVER)


def _show(id: str, files: Mapping[str, bytes], io: Any, *, json: bool) -> int:
    report = loads(files["report.json"])
    if json:
        io.out(pretty({"bundle": id, "report": report}))
    else:
        steps = "".join(f"  {s['step']}: {s['status']}{f' ({s["code"]})' if s['code'] else ''}\n" for s in report["steps"])
        io.out(f"{report['status']}: {report['reason']}\n{steps}")
        if report["answer"]:
            io.out(render(report["answer"]))
        kind = report["qualification"]["data"]
        io.out(f"This is an unqualified development run on {kind} data. It authorizes nothing.\nbundle {id}\n")
    return EXIT[_EXIT[report["status"]]]


async def _run(
    name: str, given: Mapping[str, Any], io: Any, *, env: Mapping[str, str], clock: Callable[[], float],
    provider: Any, historical: HistoricalCohorts | None,
) -> int:
    r = _checked(parse(_file(name, 1024 * 1024, "unreadable_request")), given)
    private = r["schema"] == DOMAIN and r["input"]["data"] == "historical"
    if private and historical is None:
        fail("refused", "cohort_rights_not_checked")
    if private and given.get("backend"):
        fail("refused", "historical_backend_not_supported")
    cohort, root = _file(given["cohort"], MAX_COHORT, "unreadable_cohort"), store_dir("receipts", env) / "workflows"
    if given.get("authority") and not given.get("backend"):
        fail("usage", "authority_needs_a_backend")
    config = read_json(given["backend"], "bad_backend_file") if given.get("backend") else None
    if config is not None and not isinstance(config, dict):
        fail("usage", "bad_backend_file")
    sessions = open_sessions(given["authority"]) if given.get("authority") else None
    parts = _parts(r, given, env=env, clock=clock)
    candidate, backend = None, None
    if config is not None and config.get("schema") == REGISTERED_BACKEND:
        if r["schema"] != DOMAIN or sessions is None or provider is not None:
            fail("refused", "registered_workflow_requires_specialist_and_authority")
        candidate = open_candidate(config, r, given["authority"], sessions, switch=switch_file(env), clock=clock)
    elif config is not None:
        backend = create_backend(config, switch_file=switch_file(env), state_dir=store_dir("attempts", env), provider=provider, sessions=sessions)
    token, loop = CancelToken(), asyncio.get_running_loop()
    try:
        # Signals are only for the main thread. Elsewhere the caller cancels.
        with suppress(RuntimeError, ValueError):
            for s in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(s, token.cancel)
        sender = candidate or backend
        tape = Tape(lambda: iso(clock()), sender.infer if sender else None, candidate=candidate.pin if candidate else None,
                    confirm=candidate.confirm if candidate else None)
        if r["schema"] == DOMAIN:
            files = await run_domain(r, cohort, parts=parts, tape=tape, signal=token, historical=historical)
        else:
            files = await run_workflow(r, cohort, parts=parts, tape=tape, signal=token)
    finally:
        with suppress(RuntimeError, ValueError):
            for s in (signal.SIGINT, signal.SIGTERM):
                loop.remove_signal_handler(s)
        if backend:
            backend.close()
        for code in dict.fromkeys(sessions.refusals if sessions else ()):
            io.err(f"authority: {code}\n")
    return _show(bundle.save(root, files), files, io, json=bool(given.get("json")))


async def _replay(
    id: str, given: Mapping[str, Any], io: Any, *, root: Path, env: Mapping[str, str], clock: Callable[[], float],
    historical: HistoricalCohorts | None,
) -> int:
    snapshot = bundle.read_selected(root, id, {"request.json", "record.json", "report.json", "cohort.json"})
    old = snapshot.files
    request, prior = parse(old["request.json"]), parse(old["report.json"])
    if isinstance(request, dict) and request.get("schema") == REDACTED_REQUEST:
        fail("refused", "run_did_not_finish")
    r = _checked(request, given)
    if not isinstance(prior, dict) or not isinstance(prior.get("status"), str) or prior["status"] not in _EXIT:
        fail("drift", "report_malformed")
    expected_schema = DOMAIN_REPORT if r["schema"] == DOMAIN else REPORT
    if prior.get("schema") != expected_schema or prior.get("request") != digest(r):
        fail("drift", "report_request_changed")
    if prior["status"] in ("cancelled", "failed"):
        fail("refused", "run_did_not_finish")
    private = r["schema"] == DOMAIN and r["input"]["data"] == "historical"
    if private and historical is None:
        fail("refused", "cohort_rights_not_checked")
    admission = prior.get("cohort_admission")
    if private and not isinstance(admission, dict):
        fail("refused", "cohort_admission_not_recorded")
    tape = Replay(parse(old["record.json"]))
    candidate = None
    backend_file, authority_file = given.get("backend"), given.get("authority")
    if tape.candidate is not None:
        bound = prior.get("registered_candidate")
        if not isinstance(bound, dict) or bound.get("requested") != tape.candidate:
            fail("drift", "report_candidate_changed")
        if r["schema"] != DOMAIN or private or not backend_file or not authority_file:
            fail("refused", "candidate_replay_authority_required")
        config = read_json(backend_file, "bad_backend_file")
        candidate = open_candidate(config, r, authority_file, open_sessions(authority_file), switch=switch_file(env), clock=clock)
        record = {"record_digest": snapshot.entries["record.json"]["sha256"], "record_bytes": len(old["record.json"])}
        await candidate.authorize_replay(tape.candidate, **record)
        tape.check_candidate = candidate.check_replay_receipt
    else:
        if "registered_candidate" in prior:
            fail("drift", "report_candidate_changed")
        if backend_file or authority_file:
            fail("usage", "unregistered_replay_has_no_backend")
    parts = _parts(r, given, env=env, clock=clock)
    if r["schema"] == DOMAIN:
        files = await run_domain(r, old["cohort.json"], parts=parts, tape=tape, historical=historical, expected_admission=admission if private else None)
    else:
        files = await run_workflow(r, old["cohort.json"], parts=parts, tape=tape)
    before = {name: entry["sha256"] for name, entry in snapshot.entries.items()}
    after = {name: sha256(value) for name, value in files.items()}
    report, differs = loads(files["report.json"]), sorted(n for n in before.keys() | after.keys() if before.get(n) != after.get(n))
    result = {"bundle": id, "same": not differs, "differs": differs, "status": report["status"], "reason": report["reason"]}
    if candidate is not None:
        await candidate.authorize_replay(tape.candidate, **record)
    if given.get("json"):
        io.out(pretty(result))
    else:
        io.out(f"same report\nbundle {id}\n" if not differs else f"another report: {report['status']}, {report['reason']}\ndiffers: {', '.join(differs)}\n")
    if private and report["cohort_admission"] is None:
        return EXIT[_EXIT[report["status"]]]
    return EXIT["drift" if differs else "ok"]


async def act(
    action: str, name: str, given: Mapping[str, Any], io: Any, *, env: Mapping[str, str], clock: Callable[[], float],
    provider: Any = None, historical: HistoricalCohorts | None = None,
) -> int:
    root = store_dir("receipts", env) / "workflows"
    if action == "run":
        return await _run(name, given, io, env=env, clock=clock, provider=provider, historical=historical)
    if action == "replay":
        return await _replay(name, given, io, root=root, env=env, clock=clock, historical=historical)
    snapshot = bundle.read_selected(root, name, {"report.json"})
    report = loads(snapshot.files["report.json"])
    shown = {"bundle": name, "whole": True, "status": report["status"]}
    io.out(pretty(shown) if given.get("json") else f"whole: {len(snapshot.entries)} files, {report['status']}\n")
    return EXIT["ok"]
