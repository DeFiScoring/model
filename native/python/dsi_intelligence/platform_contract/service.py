"""One answer for each message of the process protocol."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import Any

from ..assistant.sources import open_sources
from ..core.errors import DsiError
from ..core.state import store_dir
from ..core.times import iso
from .contract import COMMAND, REFUSALS, Json, check_request, refuse_as
from .publish import NotAvailable, publish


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
