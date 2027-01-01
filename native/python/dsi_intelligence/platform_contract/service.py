"""One answer for each message of the process protocol."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import Any

from ..assistant.sources import open_sources
from ..core.errors import DsiError
from ..core.kit import is_digest
from ..core.state import store_dir
from ..core.times import iso
from .contract import COMMAND, REFUSALS, SPECIALIST_COMMAND, Json, check_request, refuse_as
from .publish import NotAvailable, publish
from .scoped import COMMAND as SCOPED_COMMAND


class Service:
    def __init__(self, given: Mapping[str, Any], *, env: Mapping[str, str], clock: Callable[[], float], log: Callable[[str], object]) -> None:
        self._given, self._env, self._clock, self._log = given, env, clock, log
        self._clone = given.get("website") or env.get("DSI_WEBSITE_REPO")

    def handle(self, message: Json) -> Json:
        """The reader of a refusal learns its code. The operator also learns the reason, and never the content."""
        try:
            return asyncio.run(self._answer(message))
        except NotAvailable as e:
            self._log(f"platform: not_available ({e.why})\n")
            raise refuse_as("not_available") from None
        except DsiError as e:
            if e.code in REFUSALS:
                raise
            self._log(f"platform: source_unreadable ({e.code})\n")
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as e:
            self._log(f"platform: source_unreadable ({type(e).__name__})\n")
        raise refuse_as("source_unreadable")

    async def _answer(self, message: Json) -> Json:
        operator = self._given.get("specialist-operator")
        command = message["command"]
        if "specialist-operator" in self._given and command != SCOPED_COMMAND:
            raise NotAvailable("scope_not_available")
        if command in (SPECIALIST_COMMAND, SCOPED_COMMAND):
            return self._specialist(message, operator)
        if message["command"] != COMMAND:
            raise refuse_as("unknown_command")
        r = check_request(message["input"])
        if message["revision"] not in (None, r["revision"]):
            raise refuse_as("revision_changed")
        now = self._clock()

        async def search(*, repo: str, **query: Any) -> Json:
            if not self._clone:
                raise refuse_as("source_unreadable")
            source = open_sources(
                clone=self._clone, repo=repo, revision=query["revision"], release=query["release"], exclusion_file=self._given.get("exclusion"),
                knowledge_file=self._given.get("knowledge"), env=self._env, clock=lambda: now, now=iso(now))
            return await source.search(**query)

        return await publish(r, root=store_dir("receipts", self._env) / "workflows", search=search, now=now)


    def _specialist(self, message: Json, operator: str | None) -> Json:
        from ..domain_tools.client import connect
        from . import scoped, specialist

        command = message["command"]
        scoped_request = scoped.check_request(message["input"]) if command == SCOPED_COMMAND else None
        r = scoped_request["projection"] if scoped_request is not None else specialist.check_request(message["input"])
        if message["revision"] not in (None, r["revision"]):
            raise refuse_as("revision_changed")
        pin, config = (self._given.get(k) for k in ("synthetic-cohort-digest", "specialist-tools"))
        if not is_digest(pin) or not config or (scoped_request is not None and not operator):
            raise refuse_as("authority_unavailable")

        def clock() -> int:
            return int(self._clock())

        args = {"operator_file": operator, "cohort": pin, "exclusion_file": self._given.get("exclusion"), "env": self._env, "clock": clock}
        scope = scoped.authorize(scoped_request, **args) if scoped_request is not None else None
        root = store_dir("receipts", self._env) / "workflows"
        projected = specialist.project(
            r, specialist.read_bundle(root, r["report"]), clock=clock, synthetic_cohort=pin,
            connect=lambda role: connect(config, role=role, deadline_ms=min(message["deadline_ms"], 5_000)),
            release=scoped_request["release"] if scoped_request is not None else None,
        )
        if scoped_request is None or scope is None:
            return projected
        if scoped.authorize(scoped_request, **args) != scope or clock() >= min(scope.expires_at_ms, projected["expires_at_ms"]):
            raise NotAvailable("scope_changed_during_replay")
        return scope.result(scoped_request, projected)
