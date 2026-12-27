"""Lets the Rust authority decide what a local model may read, in sessions that the operator opened.

The broker of the inference gateway asks `dsi-authority serve worker` here. Only the exact form of an answer is a yes. A
refusal, a late answer, an odd one and a program that does not start all mean no.
"""

from __future__ import annotations

import asyncio
import os
import stat
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NoReturn

from ..core.canonical import loads
from ..core.contracts import SPECIALIST_ROLES
from ..core.errors import DsiError, fail
from ..core.kit import has_exactly
from ..core.wire import call
from ..inference.grants import OPERATION

Json = dict[str, Any]
Ask = Callable[[str, Json], Any]
_PLACES = ("program", "state", "anchor", "policy", "tools")
_SESSION = ("role", "actor", "purpose", "task_id", "session")
#: Below the limit of the gateway, so its answer names the cause.
_DEADLINE_MS = 4000
_MAX_FILE = 1_048_576


class Sessions:
    """One session for each role. The token never appears in a text form of this object."""

    def __init__(self, ask: Ask, sessions: list[Json]) -> None:
        self._ask, self._of = ask, {s["role"]: s for s in sessions}
        #: Why the authority said no, in order. For the operator, and never part of an answer.
        self.refusals: list[str] = []

    def task_of(self, role: str) -> Json | None:
        """{actor, purpose, task_id} of the session for this role. Rust compares them with the session."""
        s = self._of.get(role)
        return None if s is None else {"actor": {"id": s["actor"], "role": role, "kind": "model"}, "purpose": s["purpose"], "task_id": s["task_id"]}

    async def _say(self, command: str, value: Json, good: Callable[[Any], bool]) -> tuple[Any, str]:
        try:
            out = await asyncio.to_thread(self._ask, command, value)
            code = "allowed" if good(out) else "authority_answer_malformed"
        except DsiError as e:
            out, code = None, e.code
        if code != "allowed":
            self.refusals.append(code)
        return out, code

    def _request(self, permission: Json) -> Json:
        s = self._of.get(permission["actor"]["role"])
        return {"permission": permission, "session": s["session"] if s else "", "lease": None, "approval": None}

    async def authorize(self, permission: Json) -> Json:
        def good(out: Any) -> bool:
            g = out["grant"] if has_exactly(out, ["grant", "decision", "audit_id"]) else None
            return isinstance(g, dict) and isinstance(g.get("grant_id"), str) and g.get("operation") == OPERATION["operation"]

        out, code = await self._say("authorize", {"request": self._request(permission)}, good)
        if code != "allowed":
            return {"decision": "deny", "code": code, "record": None}
        # The gateway compares the record with the permission that it asked for.
        return {"decision": "allow", "code": code, "record": out["decision"], "grant": out["grant"]}

    async def redeem(self, id: str, permission: Json) -> Json:
        value = {"grant_id": id, "request": self._request(permission)}
        _, code = await self._say("redeem", value, lambda o: has_exactly(o, ["operation", "audit_id"]) and o["operation"] == OPERATION["operation"])
        return {"decision": "allow" if code == "allowed" else "deny", "code": code}

    async def check(self, id: str) -> Json:
        _, code = await self._say("check", {"grant_id": id}, lambda o: has_exactly(o, ["active"]) and o["active"] is True)
        return {"ok": code == "allowed", "code": code}

    async def settle(self, id: str, usage: Json) -> Json:
        _, code = await self._say("settle", {"grant_id": id, "usage": usage}, lambda o: has_exactly(o, ["charged", "audit_id"]))
        return {"decision": "allow" if code == "allowed" else "deny", "code": code}


def _bad() -> NoReturn:
    fail("usage", "bad_authority_file", f"{', '.join(_PLACES)}, sessions: [{{{', '.join(_SESSION)}}}]")


def read_private(file: Path) -> bytes:
    """A file that decides what a model may read. Nobody else may read it, because it can hold tokens, or write it."""
    try:
        with file.open("rb") as f:
            s = os.fstat(f.fileno())
            if not stat.S_ISREG(s.st_mode) or s.st_uid != os.geteuid() or s.st_mode & 0o077:
                fail("refused", "authority_file_not_private", "only its owner may read it: chmod 600")
            data = f.read(_MAX_FILE + 1)
    except OSError:
        fail("usage", "input_unreadable")
    return data if len(data) <= _MAX_FILE else fail("usage", "input_too_large")


def open_sessions(file: str | Path) -> Sessions:
    """file: {program, state, anchor, policy, tools, sessions: [{role, actor, purpose, task_id, session}]}, with absolute paths."""
    try:
        given = loads(read_private(Path(file)))
    except (ValueError, RecursionError):
        _bad()
    if not has_exactly(given, [*_PLACES, "sessions"]) or not isinstance(given["sessions"], list) or not given["sessions"]:
        _bad()
    if not all(isinstance(given[k], str) and os.path.isabs(given[k]) for k in _PLACES):
        _bad()
    sessions = given["sessions"]
    if not all(has_exactly(s, _SESSION) and all(isinstance(s[k], str) and s[k] for k in _SESSION) and s["role"] in SPECIALIST_ROLES for s in sessions):
        _bad()
    if len({s["role"] for s in sessions}) != len(sessions):
        _bad()
    argv = [given["program"], "serve", "worker", *(x for k in _PLACES[1:] for x in (f"--{k}", given[k]))]
    return Sessions(lambda command, value: call(argv, env={}, cwd="/", command=command, value=value, deadline_ms=_DEADLINE_MS), sessions)


def pin_of(tool: Mapping[str, str]) -> Json:
    """The entry of a gateway for the tools file of the authority."""
    return {tool["name"]: {"version": tool["version"], "digest": tool["digest"]}}
