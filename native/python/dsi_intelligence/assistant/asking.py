"""What `dsi-intelligence ask` does after its options are read."""

from __future__ import annotations

import os
import platform
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..approvals.worker import Sessions, open_sessions
from ..core.canonical import canonical, pretty
from ..core.errors import EXIT, fail
from ..core.git import git_read, resolve_commit
from ..core.jsre import js
from ..core.state import store_dir
from ..core.times import iso
from ..telemetry.command import switch_file
from .ask import ask, render
from .backend import create_backend
from .evidence import create_git_evidence
from .routed import BUDGET, ask_routed, check_backends, development_router, production_router
from .search import SearchPorts, open_search
from .sources import exclusion_for, open_sources, read_json
from .specialists import SPECIALISTS

_ONLY_ROUTED, _NOT_ROUTED = ("backends", "no-review", "tokens", "seconds", "memory-bytes"), ("backend", "path")
_REVISION, _WHOLE = js(r"^[0-9a-f]{40}$"), js(r"^[1-9]\d{0,14}$")


def _whole(s: str | None, usual: int, times: int = 1) -> int:
    if s is None:
        return usual
    if not _WHOLE.search(s):
        fail("usage", "bad_budget")
    return int(s) * times


def _free_bytes() -> int:
    """Memory that a new process can use without swapping. 0 when the machine does not say, and then no model fits."""
    try:
        for line in Path("/proc/meminfo").read_text("ascii").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError):
        return 0


def _check(v: Mapping[str, Any], questions: Sequence[str], clone: str) -> None:
    if not v.get("revision") or not v.get("release"):
        fail("usage", "revision_and_release_required")
    if len(questions) != 1:
        fail("usage", "one_question_required")
    if not _REVISION.search(v["revision"]) or resolve_commit(clone, v["revision"]) != v["revision"]:
        fail("drift", "unknown_revision")
    # --path is a plain word search over the named paths, without the index. It cannot read research.
    if v.get("path") and (v["release"] != "none" or v.get("knowledge")):
        fail("usage", "path_search_has_no_research")
    if v.get("retrieval") and (v.get("path") or v["release"] == "none"):
        fail("usage", "learned_search_requires_research_release")
    if v.get("proposal") and not v.get("path"):
        fail("usage", "proposal_needs_path")
    if any(v.get(k) for k in (_NOT_ROUTED if v.get("routed") else _ONLY_ROUTED)):
        fail("usage", "options_do_not_fit")
    if v.get("authority") and not v.get("backend") and not v.get("backends"):
        fail("usage", "authority_needs_a_backend")


class _Backends:
    """Opens a named server only when the router has chosen it."""

    def __init__(self, backends: Sequence[dict[str, Any]], env: Mapping[str, str], provider: Any, sessions: Sessions | None) -> None:
        self._config, self._env, self._provider = {b["config"].get("model_id"): b["config"] for b in backends}, env, provider
        self._sessions = sessions
        self._open: dict[str, Any] = {}

    def __call__(self, model_id: str) -> Any:
        if model_id not in self._config:
            return None
        if model_id not in self._open:
            provider = self._provider(model_id) if self._provider else None
            self._open[model_id] = create_backend(
                self._config[model_id], switch_file=switch_file(self._env), state_dir=store_dir("attempts", self._env), provider=provider,
                sessions=self._sessions)
        return self._open[model_id]

    def close(self) -> None:
        for b in self._open.values():
            if b is not None:
                b.close()


def _say_refusals(sessions: Sessions | None, io: Any) -> None:
    """The answer only says that the policy refused. The reason of the authority goes to the operator."""
    for code in dict.fromkeys(sessions.refusals if sessions else ()):
        io.err(f"authority: {code}\n")


def _route_text(r: Mapping[str, Any], tokens: int) -> str:
    steps = []
    for s in r["route"]["steps"]:
        why = f" ({s['reason']})" if s["reason"] and s["status"] != "answered" and s["kind"] != "tool" else ""
        steps.append(f"{s['route']} {s['status']}{why}")
    line = f"route: {' -> '.join(steps) or 'none'}; {r['route']['reason']}; {r['route']['used']['tokens']} of {tokens} tokens\n"
    if r["qualification"] == "model_use_unknown":
        return f"{line}Model dispatch could not be verified.\n"
    if r["qualification"] == "unqualified_development_run":
        review = " Its claims need a person." if r["needs_person"] else ""
        return f"{line}This was an unqualified development run.{review}\n"
    return line


async def _routed(v: Mapping[str, Any], io: Any, ports: Mapping[str, Any], query: dict[str, Any], *, env: Mapping[str, str], now: str, provider: Any) -> int:
    budget = {"tokens": _whole(v.get("tokens"), BUDGET["tokens"]), "wall_ms": _whole(v.get("seconds"), BUDGET["wall_ms"], 1000)}
    backends = check_backends(read_json(v["backends"], "bad_backend_file")) if v.get("backends") else []
    if backends and v["specialist"] not in SPECIALISTS:
        fail("usage", "unknown_specialist")
    sessions = open_sessions(v["authority"]) if v.get("authority") else None
    router = development_router(backends, SPECIALISTS[v["specialist"]]["kind"], now) if backends else production_router()
    opened = _Backends(backends, env, provider, sessions)
    try:
        r = await ask_routed(
            query, **ports, router=router, specialist=v["specialist"], backend_of=opened, budget=budget,
            budget_bytes=_whole(v.get("memory-bytes"), _free_bytes()), needs_review=not v.get("no-review"), classification=v["classification"], at=now)
    finally:
        opened.close()
        _say_refusals(sessions, io)
    io.out(pretty(r) if v.get("json") else render(r["answer"]) + _route_text(r, budget["tokens"]))
    return EXIT["ok"] if r["answer"]["status"] == "answered" else EXIT["abstained"]


async def answer(
    v: Mapping[str, Any], questions: Sequence[str], io: Any, *, env: Mapping[str, str], clock: Callable[[], float], provider: Any,
) -> int:
    """v: the options by name. provider: see run() of command.py."""
    clone = v["website"] if "website" in v else env.get("DSI_WEBSITE_REPO")
    if clone is None:
        fail("usage", "website_clone_required", "pass --website DIR or set DSI_WEBSITE_REPO")
    _check(v, questions, clone)
    now, revision = iso(clock()), v["revision"]
    query = {"question": questions[0], "repo": v["repo"], "revision": revision, "release": v["release"], "as_of": v.get("as-of")}
    if v.get("retrieval"):
        async with open_search(v["retrieval"], query, classification=v["classification"], env=env, clock=clock) as learned:
            try:
                return await _answer_over(v, query, io, clone=clone, env=env, now=now, clock=clock, provider=provider, learned=learned)
            finally:
                io.err(f"retrieval {canonical(learned.receipt())}\n")
    return await _answer_over(v, query, io, clone=clone, env=env, now=now, clock=clock, provider=provider)


async def _answer_over(
    v: Mapping[str, Any], query: dict[str, Any], io: Any, *, clone: str, env: Mapping[str, str], now: str, clock: Callable[[], float],
    provider: Any, learned: SearchPorts | None = None,
) -> int:
    revision = query["revision"]
    if v.get("path"):
        proposals = [{"ref": "proposal", "commit": c} for c in v.get("proposal") or ()]
        source = create_git_evidence(
            clone=clone, repo=v["repo"], scope=v["path"], proposals=proposals, exclusion=exclusion_for(v.get("exclusion"), env), now=now)
        facts = None
    else:
        source = open_sources(
            clone=clone, repo=v["repo"], revision=revision, release=v["release"], exclusion_file=v.get("exclusion"), knowledge_file=v.get("knowledge"), env=env,
            clock=clock, now=now, learned=learned)
        facts = source.facts
    made = int(git_read(clone, ["show", "-s", "--format=%ct", revision])[1]) * 1000
    environment = {"platform": sys.platform, "runtime": f"python {platform.python_version()}", "isolation": "none", "network": "unverified"}
    ctx = {"started_at": now, "clock": lambda: iso(clock()), "revision_time": iso(made), "environment": environment}
    verify = v.get("verify-claims") is True
    if v.get("routed"):
        return await _routed(v, io, {"source": source, "facts": facts, "ctx": ctx, "claim_verification": verify}, query, env=env, now=now, provider=provider)
    config = read_json(v["backend"], "bad_backend_file") if v.get("backend") else None
    if config is not None and not isinstance(config, dict):
        fail("usage", "bad_backend_file")
    sessions = open_sessions(v["authority"]) if v.get("authority") else None
    backend = None if config is None else create_backend(
        config, switch_file=switch_file(env), state_dir=store_dir("attempts", env), provider=provider, sessions=sessions)
    try:
        a = await ask(query, source=source, facts=facts, infer=backend.infer if backend else None, ctx=ctx, claim_verification=verify,
                      prompt_fits=backend.prompt_fits if backend and backend.hard_budget else None)
    finally:
        if backend:
            backend.close()
        _say_refusals(sessions, io)
    io.out(pretty(a) if v.get("json") else render(a))
    return EXIT["ok"] if a["status"] == "answered" else EXIT["abstained"]
